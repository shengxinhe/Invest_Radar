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

from . import analyzer, fetcher, macro, sources, store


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
    """全市场快讯，存到 code='MARKET' 下，供全局页展示。
    source_id 用标题指纹：东财/华尔街见闻/金十同题快讯跨源只存一条，
    标题前缀标注来源（多源合并时列全部来源）。"""
    if not market:
        return 0, 0
    items = []
    for n in fetcher.dedupe_flash(market):
        srcs = n.get("sources") or ([n["source"]] if n.get("source") else [])
        label = "/".join(srcs)
        items.append({
            "code": "MARKET",
            "type": "market",
            "source_id": n.get("fingerprint") or n.get("url") or n.get("title", ""),
            "title": f"[{label}] {n.get('title', '')}" if label else n.get("title", ""),
            "url": n.get("url", ""),
            "published_at": _ts_any(n.get("time")),
            "content": n.get("summary", ""),
            "level": "neutral",
        })
    return _upsert_and_mark("market:all", items)


def sync_flash_backup():
    """快讯冗余源（华尔街见闻+金十）入 Feed，与东财快讯指纹去重。
    逐源回写健康；全失败标 failed 保留旧数据。返回新增数。"""
    items, errors = fetcher.get_flash_backup()
    for name in ("wscn_flash", "jin10_flash"):
        if name in errors:
            sources.record_result(name, False, errors[name])
        else:
            sources.record_result(name, True)
    if not items:
        store.mark_failed("market:backup", "; ".join(
            f"{k}:{v}" for k, v in errors.items()) or "empty",
            source="wscn_flash")
        return 0
    new, _ = sync_market(items)
    store.mark_fetched("market:backup", source="wscn_flash")
    return new


def _policy_match_keywords(watch):
    kws = [watch.get("name") or "", watch.get("industry") or ""]
    kws += list(watch.get("keywords") or []) + list(watch.get("tags") or [])
    return [k for k in dict.fromkeys(kws) if k and len(k) >= 2]


def sync_policy(policy_items=None):
    """政策源：关键词命中关注池（名称/行业/keywords/tags）的入个股 Feed
    （type='event'，标题标注[政策·来源]）；返回 (policy_items, matched_new)。
    policy_items 为 None 时自行抓取并回写健康。"""
    if policy_items is None:
        policy_items, errors = fetcher.get_policy_news()
        for name in ("policy_gov", "policy_csrc", "policy_sse", "policy_szse"):
            if name in errors:
                sources.record_result(name, False, errors[name])
            else:
                sources.record_result(name, True)
        if not policy_items:
            store.mark_failed("policy:all", "; ".join(
                f"{k}:{v}" for k, v in errors.items()) or "empty",
                source="policy_gov")
            return [], 0
        store.mark_fetched("policy:all", source="policy_gov")
    matched_new = 0
    try:
        watch_list = store.list_watch()
    except Exception:
        watch_list = []
    for w in watch_list:
        kws = _policy_match_keywords(w)
        if not kws:
            continue
        hits = []
        for it in policy_items:
            hit = [k for k in kws if k in (it.get("title") or "")]
            if hit:
                hits.append({
                    "code": w["code"], "type": "event",
                    "source_id": f"policy:{it.get('fingerprint')}",
                    "title": f"[政策·{it.get('source', '')}] {it.get('title', '')}",
                    "url": it.get("url", ""),
                    "published_at": _ts_any(it.get("time")),
                    "content": f"命中关键词：{'、'.join(hit)}",
                    "level": "neutral",
                })
        if hits:
            matched_new += store.bulk_upsert_entries(hits)[0]
    return policy_items, matched_new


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



# ---------------- 事件类（扩源第一批：大宗/调研/增减持/业绩/分红） ----------------

_EVENT_LEVEL = {
    # kind -> level 判定函数（item -> risk/positive/neutral）
    "holder_change": lambda it: ("risk" if it.get("direction") == "减持"
                                 else "positive" if it.get("direction") == "增持"
                                 else "neutral"),
    "forecast": lambda it: ("positive" if any(k in (it.get("type") or "")
                                              for k in ("预增", "略增", "扭亏", "续盈"))
                            else "risk" if any(k in (it.get("type") or "")
                                               for k in ("预减", "略减", "首亏", "续亏", "预亏"))
                            else "neutral"),
}


def _event_title(it):
    k = it.get("kind")
    if k == "block_trade":
        prem = it.get("premium_ratio")
        prem_txt = f"{prem * 100:+.1f}%" if isinstance(prem, (int, float)) else ""
        amt = it.get("amount")
        amt_txt = f"{amt / 1e4:.0f}万元" if isinstance(amt, (int, float)) else ""
        return f"大宗交易 {amt_txt} 折溢价{prem_txt} 买方:{it.get('buyer', '')[:18]}"
    if k == "org_survey":
        return f"机构调研：{it.get('org', '')}（{it.get('way', '')}）"
    if k == "holder_change":
        return (f"{it.get('holder', '')}{it.get('direction', '')} "
                f"{abs(it.get('change_wan') or 0):.1f}万股")
    if k == "forecast":
        return f"业绩预告[{it.get('type', '')}] {it.get('finance', '')}：{it.get('content', '')[:60]}"
    if k == "express":
        return (f"业绩快报 营收同比{it.get('revenue_yoy')}% "
                f"净利同比{it.get('net_profit_yoy')}%")
    if k == "dividend":
        return f"分红送转：{it.get('plan', '')}（{it.get('progress', '')}）"
    return str(it.get("kind") or "事件")


def sync_events(code, events):
    """事件类词条入库（type='event'，去重靠 fingerprint 作 source_id）。"""
    if not events:
        return 0, 0
    items = []
    for it in events:
        level_fn = _EVENT_LEVEL.get(it.get("kind"))
        items.append({
            "code": code, "type": "event",
            "source_id": it.get("fingerprint") or _event_title(it),
            "title": _event_title(it), "url": "",
            "published_at": _ts(it.get("date")),
            "content": " ".join(f"{k}={v}" for k, v in it.items()
                                if k not in ("kind", "fingerprint") and v not in (None, "")),
            "level": level_fn(it) if level_fn else "neutral",
        })
    return _upsert_and_mark(f"event:{code}", items)


# ---------------- 市场上下文（北向/海外/商品/宏观，晨报用） ----------------

_MARKET_CTX_KEY = "market:context"
_MARKET_CTX_META = "market_context_json"


def _load_market_ctx_cache():
    import json as _json
    row = store.conn().execute(
        "SELECT v FROM meta WHERE k=?", (_MARKET_CTX_META,)).fetchone()
    if row:
        try:
            return _json.loads(row["v"])
        except Exception:
            return None
    return None


def sync_market_context(force=False):
    """抓北向/海外/商品/宏观实际值+日历，缓存到 meta；单源失败保留旧值标 stale。
    返回 dict（晨报/市场概览直接用）。TTL 走 store.need_refresh('marketctx')。"""
    import json as _json
    cached = _load_market_ctx_cache()
    if cached and not force and not store.need_refresh(_MARKET_CTX_KEY):
        return cached
    ctx = dict(cached or {})
    stale = []
    jobs = [
        ("northbound", "em_northbound", lambda: fetcher.get_northbound(5)),
        ("overseas", "tencent_overseas", lambda: fetcher.get_overseas()),
        ("commodities", "sina_futures", lambda: fetcher.get_commodities()),
        ("macro_latest", "em_macro", lambda: fetcher.get_macro_latest()),
        # 扩源第二批：短线情绪（涨停梯队/炸板率）+ 讨论热度
        ("limit_pools", "em_limit_pool", lambda: fetcher.get_limit_pools()),
        ("xueqiu_hot", "xueqiu_hot", lambda: fetcher.get_xueqiu_hot(10)),
    ]
    for field, src, fn in jobs:
        try:
            v = fn()
            if v:
                ctx[field] = v
                sources.record_result(src, True)
            else:
                stale.append(field)
                sources.record_result(src, False, "empty")
        except Exception as e:
            stale.append(field)
            sources.record_result(src, False, e)
    ctx["macro_events"] = macro.upcoming_events(14)
    # 扩源第二批副作用：快讯冗余入 Feed + 政策源（命中关注池入个股 Feed，
    # 全量政策列表进上下文供晨报）；各自隔离，失败只标 stale 不拖垮上下文
    try:
        sync_flash_backup()
    except Exception as e:
        stale.append("flash_backup")
        _ = e
    try:
        policy_items, _matched = sync_policy()
        if policy_items:
            ctx["policy"] = policy_items[:15]
        else:
            stale.append("policy")
    except Exception:
        stale.append("policy")
    ctx["stale_fields"] = stale
    ctx["ts"] = store.now()
    job_stale = [f for f in stale if f in {j[0] for j in jobs}]
    if job_stale and len(job_stale) == len(jobs):
        store.mark_failed(_MARKET_CTX_KEY, "all market context sources empty",
                          source="em_northbound")
        if cached:
            cached["stale_fields"] = stale
            return cached
    else:
        store.mark_fetched(_MARKET_CTX_KEY, source="em_northbound")
    c = store.conn()
    c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)",
              (_MARKET_CTX_META, _json.dumps(ctx, ensure_ascii=False)))
    c.commit()
    return ctx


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
                  "股东": (f"chip:{code}", "em_news"),
                  "大宗交易": (f"event:{code}", "em_blocktrade"),
                  "机构调研": (f"event:{code}", "em_survey"),
                  "增减持": (f"event:{code}", "em_holder_change"),
                  "业绩": (f"event:{code}", "em_forecast"),
                  "分红": (f"event:{code}", "em_dividend")}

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
                       "notices": "cninfo_notice",
                       "irm": "sse_irm" if str(code).startswith(("6", "9"))
                       else "cninfo_irm"}[key]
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

    # 事件类（扩源第一批）：东财串行，逐源失败不影响其余
    events = []
    for name, fn in (("大宗交易", fetcher.get_block_trade),
                     ("机构调研", fetcher.get_org_survey),
                     ("增减持", fetcher.get_holder_change),
                     ("业绩", fetcher.get_earnings_forecast),
                     ("分红", fetcher.get_dividend)):
        rows = step(name, lambda fn=fn: fn(code), lambda v: f"{len(v)}条") or []
        events.extend(rows)
        res["raw"][name] = rows
    res["new"]["event"] = sync_events(code, events)[0]
    res["raw"]["events"] = events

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
