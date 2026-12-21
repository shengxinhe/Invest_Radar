# -*- coding: utf-8 -*-
"""市场与个股数据 API 路由（从 server/main.py 拆分，路径与响应结构保持不变）"""
import asyncio
import json
import time

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from invest_radar import ailayer, analyzer, config, fetcher, sources, store, sync
from invest_radar.websearch import web_search
from server import quotes, sse

router = APIRouter()

DATA_ACTION_TIMEOUT = 180


# ---------------- 工具 ----------------

def ok(data):
    return {"ok": True, "data": data, "ts": int(datetime.now().timestamp())}


def fail(msg, code=400):
    raise HTTPException(status_code=code, detail=msg)


def _fmt_entry(e):
    return {
        "id": e["id"],
        "code": e["code"],
        "type": e["type"],
        "title": e["title"],
        "url": e["url"],
        "level": e["level"],
        "published_at": e["published_at"],
        "date": datetime.fromtimestamp(e["published_at"]).strftime("%Y-%m-%d")
        if e.get("published_at") else "",
    }


def _annotate_ai(entries):
    """第四阶段 AI 层附加字段（向后兼容，只加不改）：
    每条词条附加 cluster（事件聚类）与 thesis_score（支持/反驳强度，
    无 thesis 为 None）。评分优先读缓存（thesis 变化自动失效），
    未命中现场规则打分并落库。entries 需含 id/code/type/title/content/
    level/published_at。"""
    if not entries:
        return entries
    annotated = ailayer.annotate_clusters(entries)
    watch_map = {w["code"]: w for w in store.list_watch()}
    th_hash = {code: store.thesis_hash(w.get("thesis"))
               for code, w in watch_map.items()}
    ids = [e["id"] for e in annotated]
    cached = store.thesis_score_map(ids, th_hash_by_code=th_hash)
    # 已有 AI 解读的 thesis_impact（融合打分用）
    ai_impact = {}
    try:
        qs = ",".join("?" * len(ids))
        for r in store.conn().execute(
                f"SELECT entry_id, thesis_impact FROM entry_ai "
                f"WHERE user_id=1 AND entry_id IN ({qs})", ids).fetchall():
            ai_impact[r["entry_id"]] = r["thesis_impact"] or ""
    except Exception:
        ai_impact = {}
    for e in annotated:
        watch = watch_map.get(e.get("code"))
        if not watch or not (watch.get("thesis") or "").strip():
            e["thesis_score"] = None
            continue
        row = cached.get(e["id"])
        if row:
            e["thesis_score"] = {
                "score": row["score"], "label": row["label"],
                "relevance": row["relevance"], "explain": row["explain"],
                "cached": True,
            }
        else:
            result = ailayer.thesis_score(
                e, watch, ai_impact=ai_impact.get(e["id"], ""))
            e["thesis_score"] = result
            try:
                store.save_thesis_score(e["id"], e["code"], result,
                                        th_hash=th_hash.get(e["code"], ""))
            except Exception:
                pass
    return annotated


def _kline_payload(kline, limit=120):
    if kline is None or not len(kline):
        return []
    out = []
    for _, r in kline.tail(limit).iterrows():
        out.append({
            "d": r["date"].strftime("%m-%d"),
            "o": round(float(r["open"]), 2),
            "c": round(float(r["close"]), 2),
            "h": round(float(r["high"]), 2),
            "l": round(float(r["low"]), 2),
            "v": float(r["volume"]),
        })
    return out


def _cursor_encode(level_rank, type_rank, published_at, eid):
    """复合游标：与展示序完全同源的定位键"""
    return f"{level_rank}:{type_rank}:{published_at}:{eid}"


def _cursor_decode(cur):
    """解析游标，非法返回 None"""
    if not cur:
        return None
    parts = str(cur).split(":")
    if len(parts) != 4:
        return None
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]), parts[3])
    except (ValueError, TypeError):
        return None


def _compute_ma(bars, n):
    closes = [b["c"] for b in bars]
    out = []
    for i in range(len(closes)):
        if i < n - 1:
            out.append(None)
        else:
            out.append(round(sum(closes[i - n + 1:i + 1]) / n, 3))
    return out


# ---------------- 搜索 ----------------

@router.get("/api/search")
def api_search(q: str = Query("", min_length=0), limit: int = 20):
    if not q.strip():
        return ok([])
    return ok(store.search_stock(q.strip(), limit))


# ---------------- 个股 ----------------

@router.get("/api/stock/{code}")
def api_stock(code: str, refresh: bool = False):
    """概览。未关注的票首次访问自动懒抓取（只抓行情，~2s）。"""
    store.init()

    # 任意 6 位代码都接受；名字优先取主数据
    stock = store.get_stock(code) or {}
    watch = store.get_watch(code)
    name = (watch or {}).get("name") or stock.get("name") or code

    need = refresh or store.need_refresh(f"quote:{code}")
    if need:
        sync.sync_light(code, name)

    q = store.latest_quote(code)
    quote = None
    if q:
        quote = {
            "code": code, "price": q["price"], "pct": q["pct"],
            "vol_ratio": q["vol_ratio"], "pe_ttm": q["pe"], "pb": q["pb"],
            "mcap_yi": q["mcap"],
        }
        k = fetcher.get_kline(code)
        m = fetcher.build_metrics({"code": code,
                                   "price": q["price"], "pct": q["pct"],
                                   "vol_ratio": q["vol_ratio"],
                                   "pe_ttm": q["pe"], "pb": q["pb"],
                                   "mcap_yi": q["mcap"]}, k)
        if m:
            for key in ("high_1y", "low_1y", "position", "ma20", "ma60",
                        "above_ma20", "above_ma60"):
                quote[key] = m.get(key)

    return ok({
        "code": code,
        "name": name,
        "industry": stock.get("industry", ""),
        "in_watch": bool(watch),
        "watch": watch,
        "quote": quote,
        "freshness": store.quote_freshness(code),
        "sources": {
            "quote": store.data_status(f"quote:{code}")["status"],
            "notice": store.data_status(f"notice:{code}")["status"],
            "news": store.data_status(f"news:{code}")["status"],
            "kline": store.data_status(f"kline:{code}:day")["status"],
        },
        "trend": analyzer.trend_read(quote) if quote else None,
        "valuation": analyzer.valuation(quote) if quote else [],
        "entries_count": {t: len(store.list_entries(code, t, 3650, None, 500))
                          for t in ("notice", "news", "qa", "report", "event")},
    })


@router.get("/api/stock/{code}/chart")
def api_chart(code: str, days: int = 120):
    k = fetcher.get_kline(code)
    return ok(_kline_payload(k, days))


@router.get("/api/stock/{code}/entries")
def api_entries(code: str, type: str | None = None,
                days: int = 30, level: str | None = None, limit: int = 200,
                status: str | None = None, cluster: bool = False,
                sort: str = ""):
    rows = store.list_entries(code, type, days, level, limit)
    states = store.state_map([e["id"] for e in rows])
    annotated = {e["id"]: e for e in _annotate_ai(rows)}
    out = []
    for e in rows:
        item = _fmt_entry(e)
        st = states.get(e["id"])
        item["status"] = (st or {}).get("status", "unread")
        item["is_read"] = (st or {}).get("is_read", 0)
        item["note"] = (st or {}).get("note", "")
        ann = annotated.get(e["id"]) or {}
        item["cluster"] = ann.get("cluster")
        item["thesis_score"] = ann.get("thesis_score")
        out.append(item)
    if status:
        out = [x for x in out if x["status"] == status]
    if cluster:
        out = [x for x in out
               if not x.get("cluster") or x["cluster"]["is_representative"]]
    if sort == "thesis":
        out.sort(key=lambda x: -abs((x.get("thesis_score") or {}).get("score") or 0))
    return ok(out)


@router.get("/api/stock/{code}/extras")
def api_extras(code: str):
    """筹码类：股东/两融/解禁/龙虎榜（这些不进 entry 表，实时抓 + 短缓存）"""
    key = f"chip:{code}"
    cached = store.last_fetched(key)
    fresh = not store.need_refresh(key)

    if fresh and cached:
        raw = store.conn().execute(
            "SELECT v FROM meta WHERE k=?", (f"chip_json:{code}",)).fetchone()
        if raw:
            try:
                return ok(json.loads(raw["v"]))
            except json.JSONDecodeError:
                pass

    # 逐源隔离：单源失败返回空列表，不拖垮其余（扩源第一批事件类一并返回）
    def _safe(fn):
        try:
            return fn() or []
        except Exception:
            return []
    data = {
        "holders": _safe(lambda: fetcher.get_holders(code)),
        "margin": _safe(lambda: fetcher.get_margin(code, 10)),
        "lockup": _safe(lambda: fetcher.get_lockup(code)),
        "lhb": _safe(lambda: fetcher.get_lhb(code, 120)),
        "block_trade": _safe(lambda: fetcher.get_block_trade(code)),
        "org_survey": _safe(lambda: fetcher.get_org_survey(code)),
        "holder_change": _safe(lambda: fetcher.get_holder_change(code)),
        "earnings": _safe(lambda: fetcher.get_earnings_forecast(code)),
        "dividend": _safe(lambda: fetcher.get_dividend(code)),
        "hot_rank": _safe(lambda: [fetcher.get_hot_rank_of(code)]),
        "guba_hot": _safe(lambda: fetcher.get_guba_hot(code, limit=10)),
    }
    data["hot_rank"] = [x for x in data["hot_rank"] if x]
    sources.record_result("em_guba", bool(data["guba_hot"]),
                          "" if data["guba_hot"] else "empty")
    err = "empty extras"
    if not data or not any(data.values()):
        # 降级：上游失败/全空 → 回退旧缓存并标 failed，不覆盖 fetched_at
        err = locals().get("err", "empty extras")
        store.mark_failed(key, err, source="em_news")
        sources.record_result("em_news", False, err)
        raw = store.conn().execute(
            "SELECT v FROM meta WHERE k=?", (f"chip_json:{code}",)).fetchone()
        if raw:
            try:
                cached = json.loads(raw["v"])
                cached["stale"] = True
                return ok(cached)
            except json.JSONDecodeError:
                pass
        return ok({"holders": [], "margin": [], "lockup": [], "lhb": [],
                   "block_trade": [], "org_survey": [], "holder_change": [],
                   "earnings": [], "dividend": [], "hot_rank": [],
                   "guba_hot": [],
                   "stale": True, "error": str(err)[:200]})
    store.mark_fetched(key, source="em_news")
    sources.record_result("em_news", True)
    c = store.conn()
    c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)",
              (f"chip_json:{code}", json.dumps(data, ensure_ascii=False)))
    c.commit()
    return ok(data)


@router.get("/api/stock/{code}/reports")
def api_reports(code: str):
    rows = store.list_entries(code, "report", days=3650, limit=50)
    return ok([_fmt_entry(e) for e in rows])


@router.get("/api/market")
def api_market(days: int = 2, limit: int = 60, cluster: bool = False):
    """全市场快讯（大盘背景）；cluster=1 时同事件多源只留代表条目。"""
    rows = store.list_entries("MARKET", "market", days, None, limit)
    annotated = {e["id"]: e for e in _annotate_ai(rows)}
    out = []
    for e in rows:
        item = _fmt_entry(e)
        ann = annotated.get(e["id"]) or {}
        item["cluster"] = ann.get("cluster")
        item["thesis_score"] = ann.get("thesis_score")
        out.append(item)
    if cluster:
        out = [x for x in out
               if not x.get("cluster") or x["cluster"]["is_representative"]]
    return ok(out)


@router.get("/api/market/context")
def api_market_context(refresh: bool = False):
    """市场上下文：北向/海外隔夜/商品/宏观实际值与公布日历（晨报同源）。"""
    return ok(sync.sync_market_context(force=refresh))


# ---------------- 词条 ----------------

@router.get("/api/entry/{eid}")
def api_entry(eid: str):
    e = store.get_entry(eid)
    if not e:
        fail("词条不存在", 404)
    ai = store.get_entry_ai(eid)
    ann = _annotate_ai([e])[0]
    return ok({
        "id": e["id"], "code": e["code"], "type": e["type"],
        "title": e["title"], "url": e["url"], "content": e["content"],
        "level": e["level"],
        "cluster": ann.get("cluster"),
        "thesis_score": ann.get("thesis_score"),
        "published_at": e["published_at"],
        "date": datetime.fromtimestamp(e["published_at"]).strftime("%Y-%m-%d %H:%M")
        if e.get("published_at") else "",
        "siblings": [{
            "id": s["id"], "title": s["title"], "level": s["level"],
            "date": datetime.fromtimestamp(s["published_at"]).strftime("%Y-%m-%d")
            if s.get("published_at") else "",
        } for s in e["siblings"]],
        "ai": ai,
        "watch": store.get_watch(e["code"]),
    })


# ---------------- SSE 行情（共享轮询 + 广播） ----------------

@router.get("/api/stream/quotes")
async def stream_quotes(codes: str = ""):
    """
    共享轮询模式：所有连接订阅同一个中心任务，不再各自抓上游。
    首帧发缓存快照（避免白屏），之后仅推送有变化的票 + 25s 心跳。
    """
    code_list = [c.strip() for c in codes.split(",") if c.strip()]
    if not code_list:
        # 未指定代码时取关注池（单用户，store 层用默认 uid）
        code_list = [w["code"] for w in store.list_watch()]

    sid, queue = quotes.subscribe(code_list)

    async def gen():
        try:
            for item in quotes.snapshot(code_list):
                yield sse._pack("quote", cached=True, **item)
            yield sse.ev_start(source="shared-poller",
                               interval=quotes._interval(),
                               trading=store._is_trading_time())
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=25)
                    yield sse._pack("quote", **item)
                except asyncio.TimeoutError:
                    yield sse._pack("heartbeat",
                                    ts=int(datetime.now().timestamp()))
        except asyncio.CancelledError:
            pass
        finally:
            quotes.unsubscribe(sid)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


@router.get("/api/quotes/poller")
def api_poller_stats():
    """共享轮询器状态（诊断用）"""
    return ok(quotes.stats())


# ---------------- 手动刷新 ----------------

@router.post("/api/stock/{code}/sync")
async def api_sync(code: str):
    """全量抓取并入库（后台跑，可能十几秒）"""
    watch = store.get_watch(code) or {"code": code, "name": code}
    try:
        r = await asyncio.wait_for(
            asyncio.to_thread(sync.sync_all, code, watch),
            timeout=DATA_ACTION_TIMEOUT)
    except asyncio.TimeoutError:
        fail("抓取超时，稍后重试", 504)
    return ok({"code": code, "new": r["new"], "stats": store.stats()})


# ---------------- 资讯流 ----------------

@router.get("/api/feed")
async def api_feed(cursor: str = "", limit: int = 25, filter: str | None = None,
                   cluster: bool = False, sort: str = ""):
    """
    全来源混合资讯流。
    展示序 = (level_rank ASC, type_rank ASC, published_at DESC, id DESC)
    SQL 端完成排序与复合 keyset 分页，与游标同源 → 不重复、不遗漏、同时间戳可正确切页。
    第四阶段附加字段：cluster（事件聚类）/ thesis_score（支持反驳强度）。
    cluster=1 时本页内同事件只留代表条目；sort=thesis 时本页按
    |thesis_score| 降序（分页游标仍按展示序推进，页内重排不影响翻页完整性）。
    """
    c = store.conn()
    limit = max(1, min(limit, 60))

    level_expr = "CASE e.level WHEN 'risk' THEN 0 WHEN 'positive' THEN 1 ELSE 2 END"
    type_expr = ("CASE e.type WHEN 'notice' THEN 0 WHEN 'qa' THEN 1 "
                 "WHEN 'news' THEN 2 WHEN 'report' THEN 3 WHEN 'event' THEN 4 "
                 "ELSE 9 END")

    where = ["e.code != 'MARKET'"]
    args = []
    if filter in ("risk", "positive"):
        where.append("e.level = ?")
        args.append(filter)

    cur = _cursor_decode(cursor)
    if cur:
        cl, ct, cp, cid = cur
        where.append(f"""(
            ({level_expr}) > ?
            OR (({level_expr}) = ? AND ({type_expr}) > ?)
            OR (({level_expr}) = ? AND ({type_expr}) = ? AND e.published_at < ?)
            OR (({level_expr}) = ? AND ({type_expr}) = ? AND e.published_at = ? AND e.id < ?)
        )""")
        args.extend([cl, cl, ct, cl, ct, cp, cl, ct, cp, cid])

    sql = f"""
        SELECT e.*, COALESCE(NULLIF(s.name,''), e.code) AS stock_name,
               ({level_expr}) AS lv_rank, ({type_expr}) AS tp_rank
        FROM entry e
        LEFT JOIN stock s ON s.code = e.code
        WHERE {' AND '.join(where)}
        ORDER BY lv_rank ASC, tp_rank ASC, e.published_at DESC, e.id DESC
        LIMIT ?
    """
    args.append(limit + 1)

    rows = c.execute(sql, args).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]

    raw_entries = [{
        "id": r["id"], "code": r["code"], "type": r["type"],
        "title": r["title"], "url": r["url"], "content": r["content"],
        "level": r["level"], "published_at": r["published_at"],
        "name": r["stock_name"],
    } for r in rows]
    annotated = {e["id"]: e for e in _annotate_ai(raw_entries)}

    items = []
    for r in rows:
        ts = r["published_at"]
        ann = annotated.get(r["id"]) or {}
        items.append({
            "id": r["id"], "code": r["code"], "name": r["stock_name"],
            "type": r["type"], "title": r["title"], "url": r["url"],
            "level": r["level"], "published_at": ts,
            "date": datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") if ts else "",
            "cluster": ann.get("cluster"),
            "thesis_score": ann.get("thesis_score"),
        })
    if cluster:
        items = [x for x in items
                 if not x.get("cluster") or x["cluster"]["is_representative"]]
    if sort == "thesis":
        items.sort(key=lambda x: -abs((x.get("thesis_score") or {}).get("score") or 0))

    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = _cursor_encode(last["lv_rank"], last["tp_rank"],
                                     last["published_at"], last["id"])

    return ok({"items": items, "next_cursor": next_cursor})


@router.get("/api/pulse")
def api_pulse():
    """今日脉搏：关注池风险/利好计数（顶栏呼吸点数据源）"""
    c = store.conn()
    day_ago = store.now() - 86400
    risk = c.execute(
        "SELECT COUNT(*) n FROM entry WHERE level='risk' AND published_at > ?",
        (day_ago,)).fetchone()["n"]
    positive = c.execute(
        "SELECT COUNT(*) n FROM entry WHERE level='positive' AND published_at > ?",
        (day_ago,)).fetchone()["n"]
    q = config.DATA_DIR / "alerts_queue.json"
    queued = 0
    try:
        queued = len(json.loads(q.read_text(encoding="utf-8")))
    except Exception:
        pass
    return ok({"risk": risk, "positive": positive, "queued": queued})


# ---------------- 市场概览（真实指数） ----------------

_INDEX_CODES = [("sh000001", "上证指数"), ("sz399001", "深证成指"),
                ("sz399006", "创业板指")]
_index_cache = {"ts": 0, "data": None}
_INDEX_TTL = 60


@router.get("/api/market/overview")
def api_market_overview():
    """
    大盘概览：三大指数 + 关注池涨跌 + 全市场涨跌家数。
    真实腾讯接口；失败 available=False（前端显示"暂无数据"，不编造）。
    """
    now_ts = time.time()
    if _index_cache["data"] and now_ts - _index_cache["ts"] < _INDEX_TTL:
        payload = dict(_index_cache["data"])
        payload["cached"] = True
        return ok(payload)

    indices = []
    err = ""
    for code, name in _INDEX_CODES:
        try:
            r = fetcher.sess_get(f"https://qt.gtimg.cn/q={code}",
                                 headers={"Referer": "https://gu.qq.com/"})
            r.encoding = "gbk"
            parts = r.text.split("~")
            if len(parts) > 32:
                indices.append({
                    "code": code[-6:], "name": name,
                    "price": float(parts[3]) if parts[3] else None,
                    "pct": float(parts[32]) if parts[32] else None,
                    "change": float(parts[31]) if parts[31] else None,
                })
        except Exception as e:
            err = str(e)[:80]

    # 关注池涨跌（批量取最新行情，消除逐只查询）
    watch_list = store.list_watch()
    quotes_map = store.latest_quotes_map([w["code"] for w in watch_list])
    up = down = flat = 0
    for w in watch_list:
        q = quotes_map.get(w["code"])
        if not q or q.get("pct") is None:
            continue
        if q["pct"] > 0:
            up += 1
        elif q["pct"] < 0:
            down += 1
        else:
            flat += 1

    data = {
        "available": bool(indices),
        "indices": indices,
        "watch_stat": {"up": up, "down": down, "flat": flat},
        "at": datetime.now().strftime("%H:%M:%S"),
        "error": err,
    }
    if indices:
        _index_cache.update({"ts": now_ts, "data": data})
    return ok(data)


# ---------------- 外部检索 ----------------

@router.get("/api/websearch")
async def api_websearch(q: str, limit: int = 10):
    """纯搜索接口（给前端"外部资料"页签用）"""
    if not q.strip():
        return ok([])
    r = await asyncio.wait_for(asyncio.to_thread(web_search, q.strip()), timeout=15)
    return ok(r[:limit])


# ---------------- K线 / 分时 ----------------

@router.get("/api/stock/{code}/kline")
def api_kline(code: str, period: str = "day", limit: int = 250):
    """
    K线。period: day/week/month/5m/15m/30m/60m（OHLC）
    返回 klinecharts 兼容 bars + 后端算好的 MA。
    """
    from invest_radar import klinefetch
    if period not in ("day", "week", "month", "5m", "15m", "30m", "60m"):
        fail(f"不支持的周期 {period}", 400)
    r = klinefetch.get_kline_bars(code, period)
    bars = r["bars"][-limit:]
    out = [{
        "timestamp": b["ts"],
        "open": b["o"], "high": b["h"], "low": b["l"], "close": b["c"],
        "volume": b.get("volume"), "turnover": b.get("amount"),
    } for b in bars]
    return ok({
        "period": period, "adjust": "qfq", "bars": out,
        "ma": {"MA5": _compute_ma(bars, 5), "MA10": _compute_ma(bars, 10),
               "MA20": _compute_ma(bars, 20), "MA60": _compute_ma(bars, 60)},
    })


@router.get("/api/stock/{code}/timeline")
def api_timeline(code: str, days: int = 1):
    """
    分时。days=1 当日（带均价+昨收基准），days=5 五日。
    横轴按交易日分钟序号（中午压缩由前端处理）。
    """
    from invest_radar import klinefetch
    period = "minute" if days == 1 else "5day"
    r = klinefetch.get_kline_bars(code, period)
    pts = r["bars"]
    bars = [{
        "timestamp": p["ts"], "price": p["price"],
        "avg_price": p.get("avg"), "volume": p.get("volume"),
    } for p in pts]
    # 昨收：用日K最后一根的昨收（前一交易日收盘）
    pre_close = r.get("pre_close")
    if not pre_close:
        k = klinefetch.get_kline_bars(code, "day")
        closes = [b["c"] for b in k["bars"]]
        pre_close = closes[-2] if len(closes) >= 2 else (closes[-1] if closes else None)
    return ok({"period": period, "bars": bars, "pre_close": pre_close})
