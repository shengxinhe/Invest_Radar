# -*- coding: utf-8 -*-
"""
同步层 —— 把 fetcher 抓到的原始数据写进 store。
服务层只调这里，不直接碰 fetcher + store 的组合。

关键：level 判定沿用 analyzer 的规则，保持"标红标绿"行为一致。

并发策略（见 .agents/PLAN.md）：
  - 非东财源（腾讯行情/K线、巨潮公告/互动易、新浪个股资讯）走 ThreadPoolExecutor 并发；
  - 东财源（*.eastmoney.com：研报、F10 个股资讯、市场快讯）严格串行，由 fetcher.em_get()
    的全局 _EM_LOCK 节流（≥1.2s + 抖动）保证；
  - 行情优先走 fetcher.get_quotes_batch(codes) 批量接口。
"""

from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

from . import analyzer, fetcher, sources, store


def _ts(dt_str, fmt="%Y-%m-%d"):
    """字符串日期 → unix 时间戳"""
    try:
        return int(datetime.strptime(str(dt_str)[:len(fmt) + 2], fmt).timestamp())
    except (ValueError, TypeError):
        return store.now()


def _ts_any(s):
    """尽量解析多种时间格式"""
    if not s:
        return store.now()
    s = str(s)
    for fmt, n in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return int(datetime.strptime(s[:n], fmt).timestamp())
        except ValueError:
            continue
    return store.now()


def _upsert_and_mark(fetch_key, items):
    if not items:
        return 0, 0
    res = store.bulk_upsert_entries(items)
    store.mark_fetched(fetch_key)
    return res


# ---------------- 词条入库 ----------------

def sync_notices(code, notices, stock=None):
    """公告入库。level 用 analyzer 的规则判定。"""
    if not notices:
        return 0, 0

    level_map = {"high": "risk", "good": "positive"}
    items = [{
        "code": code,
        "type": "notice",
        "source_id": n.get("url") or n.get("title", ""),
        "title": n.get("title", ""),
        "url": n.get("url", ""),
        "published_at": _ts(n.get("date")),
        "content": " ".join(n.get("risk", []) + n.get("good", [])),
        "level": level_map.get(n["level"], "neutral"),
    } for n in analyzer.score_notices(notices)]
    return _upsert_and_mark(f"notice:{code}", items)


def sync_news(code, news, stock=None, market=None):
    """
    news: 个股新闻（可能为空）
    market: 全市场快讯，作为独立 type='market' 存一份（不带 code 维度）
    返回 (新增数, 总处理数)
    """
    new = total = 0
    if news:
        pw = {
            "code": code,
            "name": (stock or {}).get("name", ""),
            "alias": (stock or {}).get("tags", []) or [],
            "keywords": [],
        }
        tag_map = {"risk": "risk", "good": "positive"}
        items = [{
            "code": code,
            "type": "news",
            "source_id": n.get("url") or n.get("title", ""),
            "title": n.get("title", ""),
            "url": n.get("url", ""),
            "published_at": _ts_any(n.get("time")),
            "content": n.get("summary", ""),
            "level": tag_map.get(n["tag"], "neutral"),
        } for n in analyzer.score_news(news, pw)]
        new, total = store.bulk_upsert_entries(items)
        store.mark_fetched(f"news:{code}", source="sina_news")
    # 空结果不 mark_fetched：保留旧 fetched_at，状态自然 stale，旧数据不被覆盖
    return new, total


def sync_market(market):
    """全市场快讯，存到 code='MARKET' 下，供全局页展示"""
    if not market:
        return 0, 0
    items = [{
        "code": "MARKET",
        "type": "market",
        "source_id": n.get("url") or n.get("title", ""),
        "title": n.get("title", ""),
        "url": n.get("url", ""),
        "published_at": _ts_any(n.get("time")),
        "content": n.get("summary", ""),
        "level": "neutral",
    } for n in market]
    return _upsert_and_mark("market:all", items)


def sync_reports(code, reports):
    if not reports:
        return 0, 0
    items = [{
        "code": code,
        "type": "report",
        "source_id": r.get("info_code") or f"{r.get('org')}|{r.get('title')}",
        "title": f"[{r.get('org', '')}] {r.get('title', '')}",
        "url": f"https://pdf.dfcfw.com/pdf/H3_{r['info_code']}_1.pdf" if r.get("info_code") else "",
        "published_at": _ts(r.get("date")),
        "content": f"评级:{r.get('rating', '')} EPS今年:{r.get('eps_cur')} 明年:{r.get('eps_next')}",
        "level": "neutral",
    } for r in reports]
    return _upsert_and_mark(f"report:{code}", items)


def sync_irm(code, irm):
    if not irm:
        return 0, 0
    items = [{
        "code": code,
        "type": "qa",
        "source_id": f"{q.get('question', '')[:80]}|{q.get('time', '')}",
        "title": (q.get("question", "") or "")[:100],
        "url": "",
        "published_at": _ts_any(q.get("time")),
        "content": f"{q.get('question', '') or ''}\n\n答：{q.get('answer') or '（未回复）'}",
        "level": "neutral",
    } for q in irm]
    return _upsert_and_mark(f"qa:{code}", items)


# ---------------- 全量同步 ----------------

def _fetch_quote(code):
    """优先批量接口，失败回退单只接口。"""
    try:
        batch = fetcher.get_quotes_batch([code])
        if isinstance(batch, dict):
            q = batch.get(code)
            if q:
                return q
        elif isinstance(batch, list) and batch:
            return batch[0]
    except Exception:
        pass
    return fetcher.get_quote(code)


def sync_all(code, stock=None, progress=None):
    """
    抓一只票的全部数据并入库。
    返回 dict：每类数据的新增条数 + 原始数据（给前端即时用）

    并发策略：
      - 非东财源（腾讯行情/K线、巨潮公告/互动易、新浪个股资讯）用 ThreadPoolExecutor 并发；
      - 东财源（研报、F10 个股资讯、市场快讯）保持串行，由 fetcher.em_get() 的全局
        _EM_LOCK 节流（≥1.2s + 抖动），避免封 IP。
    """
    stock = stock or store.get_watch(code) or {"code": code, "name": code}
    # 统一字段名：analyzer 用 tags 当 alias
    stock.setdefault("tags", stock.get("tags") or stock.get("alias") or [])
    stock.setdefault("keywords", [])

    _step_keys = {"新闻": (f"news:{code}", "sina_news"),
                  "研报": (f"report:{code}", "em_report"),
                  "龙虎榜": (f"chip:{code}", "em_news"),
                  "解禁": (f"chip:{code}", "em_news"),
                  "两融": (f"chip:{code}", "em_news"),
                  "股东": (f"chip:{code}", "em_news")}

    def step(name, fn, fmt=None):
        if progress:
            progress(name, "start", "")
        try:
            v = fn()
            if progress:
                progress(name, "ok", fmt(v) if fmt else "")
            return v
        except Exception as e:
            fkey, src = _step_keys.get(name, (f"sync:{code}", ""))
            store.mark_failed(fkey, e, source=src)
            if src:
                sources.record_result(src, False, e)
            if progress:
                progress(name, "fail", str(e)[:80])
            return None

    res = {"code": code, "new": {}, "raw": {}}

    # ---- 阶段一：非东财源并发抓取（腾讯行情/K线、巨潮公告/互动易、新浪个股资讯）----
    # 注意：fetcher.get_news 内部会打东财 F10 + 东财市场快讯，属于东财源，
    # 因此不放进并发池，留到阶段二串行执行。
    non_em_tasks = {
        "quote": ("行情", lambda: _fetch_quote(code)),
        "kline": ("K线", lambda: fetcher.get_kline(code)),
        "notices": ("公告", lambda: fetcher.get_notices(code)),
        "irm": ("互动易", lambda: fetcher.get_irm(code, 15)),
    }

    fetched = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {}
        for key, (name, fn) in non_em_tasks.items():
            if progress:
                progress(name, "start", "")
            futures[pool.submit(fn)] = (key, name)

        for fut in futures:
            key, name = futures[fut]
            try:
                v = fut.result()
                fetched[key] = v
                if progress:
                    if key == "notices":
                        progress(name, "ok", f"{len(v or [])}条")
                    elif key == "irm":
                        progress(name, "ok", f"{len(v or [])}条")
                    else:
                        progress(name, "ok", "")
            except Exception as e:
                fetched[key] = None
                # 降级：标 failed 保留旧 fetched_at 与旧数据
                fkey = {"quote": f"quote:{code}", "kline": f"kline:{code}:day",
                        "notices": f"notice:{code}", "irm": f"qa:{code}"}[key]
                src = {"quote": "tencent_quote", "kline": "tencent_quote",
                       "notices": "cninfo_notice", "irm": "cninfo_irm"}[key]
                store.mark_failed(fkey, e, source=src)
                sources.record_result(src, False, e)
                if progress:
                    progress(name, "fail", str(e)[:80])

    q = fetched.get("quote")
    k = fetched.get("kline")
    m = fetcher.build_metrics(q, k) if q else None
    if m:
        store.save_quote(m)
        store.mark_fetched(f"quote:{code}", source="tencent_quote")
        sources.record_result("tencent_quote", True)
    elif fetched.get("quote") is not None:
        # 空行情（非异常路径）：标 failed，旧行情保留
        store.mark_failed(f"quote:{code}", "empty quote", source="tencent_quote")
        sources.record_result("tencent_quote", False, "empty quote")
    res["raw"]["quote"] = m
    res["raw"]["kline"] = k

    n = fetched.get("notices") or []
    res["new"]["notice"] = sync_notices(code, n, stock)[0]
    res["raw"]["notices"] = n

    n = fetched.get("irm") or []
    res["new"]["qa"] = sync_irm(code, n)[0]
    res["raw"]["irm"] = n

    # ---- 阶段二：东财源串行（em_get 全局锁节流）----
    nr = step("新闻", lambda: fetcher.get_news(code, name=stock.get("name")),
              lambda v: f"{len(v[0])}条个股/{len(v[1])}条快讯")
    if nr:
        stock_news, market_news = nr
        a, _ = sync_news(code, stock_news, stock)
        sync_market(market_news)
        res["new"]["news"] = a
        res["raw"]["news"] = stock_news
        res["raw"]["market_news"] = market_news
    else:
        res["raw"]["news"] = []
        res["raw"]["market_news"] = []

    n = step("研报", lambda: fetcher.get_reports(code),
             lambda v: f"{len(v)}篇") or []
    res["new"]["report"] = sync_reports(code, n)[0]
    res["raw"]["reports"] = n

    res["raw"]["lhb"] = step("龙虎榜", lambda: fetcher.get_lhb(code, 120),
                             lambda v: f"{len(v)}条") or []
    res["raw"]["lockup"] = step("解禁", lambda: fetcher.get_lockup(code),
                                lambda v: f"{len(v)}批") or []
    res["raw"]["margin"] = step("两融", lambda: fetcher.get_margin(code, 5),
                                lambda v: f"{len(v)}条") or []
    res["raw"]["holders"] = step("股东", lambda: fetcher.get_holders(code),
                                 lambda v: f"{len(v)}期") or []

    return res


def sync_light(code, name=""):
    """未关注的票：只抓行情，快速出概览。失败标 failed 并保留旧行情。"""
    try:
        q = _fetch_quote(code)
    except Exception as e:
        store.mark_failed(f"quote:{code}", e, source="tencent_quote")
        sources.record_result("tencent_quote", False, e)
        return {"code": code, "quote": None, "kline": None, "error": str(e)[:200]}
    try:
        k = fetcher.get_kline(code)
    except Exception:
        k = None
    m = fetcher.build_metrics(q, k) if q else None
    if m:
        store.save_quote(m)
        store.mark_fetched(f"quote:{code}", source="tencent_quote")
        sources.record_result("tencent_quote", True)
    else:
        store.mark_failed(f"quote:{code}", "empty quote", source="tencent_quote")
        sources.record_result("tencent_quote", False, "empty quote")
    return {"code": code, "quote": m, "kline": k}
