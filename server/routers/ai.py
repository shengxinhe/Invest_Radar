# -*- coding: utf-8 -*-
"""AI 相关路由：AI 解读 / 追问 / 批量点评 / 晨报 / 研究建议 / 全局助手 / 辩论 / 报告 / Key 管理 / 全局对话。"""
import asyncio
import json
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from invest_radar import ailayer, config, fetcher, store, watcher
from invest_radar.websearch import web_search
from server import sse, usersecret
from server.llm import client as llm
from server.llm import prompts

router = APIRouter()


# ---------------- 工具 ----------------

def ok(data):
    return {"ok": True, "data": data, "ts": int(datetime.now().timestamp())}


def fail(msg, code=400):
    raise HTTPException(status_code=code, detail=msg)


def _model(kind="cheap"):
    """M8: 模型按用户设置取；用户没设就用默认。"""
    try:
        cheap, strong = usersecret.models(1)
    except Exception:
        cheap, strong = llm.MODEL_CHEAP, llm.MODEL_STRONG
    return strong if kind == "strong" else cheap


def _entry_for_ai(eid):
    """取词条 + 观察池上下文 + 行情（完整交易字段）"""
    e = store.get_entry(eid)
    if not e:
        return None, None
    stock = store.get_watch(e["code"]) or store.get_stock(e["code"]) or {"code": e["code"]}
    if "tags" not in stock:
        stock["tags"] = []
    quote = None
    q = store.latest_quote(e["code"])
    if q:
        quote = dict(q)   # 全量字段：开高低/成交额/换手/振幅/量比都进 AI
        # 补趋势指标（MA/分位）——轻量，日K已缓存
        try:
            k = fetcher.get_kline(e["code"])
            m = fetcher.build_metrics({"code": e["code"], "price": q["price"],
                                       "pct": q["pct"], "pe_ttm": q["pe"],
                                       "pb": q["pb"], "mcap_yi": q["mcap"]}, k)
            if m:
                quote.update({key: m.get(key) for key in
                              ("high_1y", "low_1y", "position", "ma20", "ma60")})
        except Exception:
            pass
    return e, {"stock": stock, "quote": quote,
               "freshness": store.quote_freshness(e["code"])}


# 代码级噪音标题（AI 调用前过滤，省 token；命中的解读直接给固定结论）
_NOISE_TITLES = (
    "证券简称变更", "简称变更", "启用新", "LOGO", "办公地址", "迁址",
    "聘任", "辞职", "离任", "投资者关系活动记录表",
)

# 例外白名单：命中噪音词但这些情形必须走 AI
_NOISE_EXCEPTIONS = (
    "变更会计师事务所", "更换会计师事务所",     # 审计变更 = 治理风险信号
    "发行股份购买资产", "重大资产重组",         # 重组相关
    "立案", "处罚", "问询函", "关注函",
)


def _is_noise_title(title: str) -> bool:
    t = title or ""
    if any(k in t for k in _NOISE_EXCEPTIONS):
        return False        # 白名单优先
    return any(k in t for k in _NOISE_TITLES)


# ---------------- M3 · AI 解读 ----------------

@router.post("/api/entry/{eid}/ai")
async def api_entry_ai(eid: str, force: bool = False):
    """
    M2 AI 解读：异步流式 + 七段结构 + 版本化缓存。
    缓存键 = entry_id + model + prompt_version + thesis_hash
    thesis 或提示词变化后自动失效；旧版本留存 ai_analysis_version。
    """
    e, ctx = _entry_for_ai(eid)
    if not e:
        fail("词条不存在", 404)
    stock = ctx["stock"]
    quote = ctx["quote"]
    freshness = ctx["freshness"]
    th_hash = store.thesis_hash(stock.get("thesis"))
    thesis_ver = store.thesis_version(e["code"])

    cached = store.get_entry_ai(eid, model=_model("cheap"),
                                prompt_version=llm.PROMPT_VERSION,
                                th_hash=th_hash)
    if cached and not force:
        def cached_gen():
            yield sse.ev_start(cached=True, model=cached.get("model"))
            for key, label, text in (
                ("conclusion", "核心结论", cached.get("summary")),
                ("impact", "潜在影响", cached.get("why_matters")),
                ("thesis_impact", "对 thesis 的影响", cached.get("thesis_impact")),
                ("todo", "待核查事项", cached.get("read_hint")),
            ):
                if text:
                    yield sse.ev_segment(key, label, text)
            yield sse.ev_done(cached=True, tokens=cached.get("tokens", 0))
        return StreamingResponse(cached_gen(), media_type="text/event-stream",
                                 headers=sse.SSE_HEADERS)

    if _is_noise_title(e.get("title")):
        noise = {
            "conclusion": "程序规则判定为低信息量条目（例行/名称类），尚未经人工核实。",
            "impact": "规则仅做优先级降级处理，不代表对基本面没有影响。",
            "thesis_impact": "暂时无法判断。需人工确认是否涉及业务实质变化。",
            "todo": "如需确认，请点开原文核对是否涉及经营、资产或股权变动。",
        }
        store.save_entry_ai(eid, "rule-based", noise["conclusion"],
                            noise["impact"], noise["thesis_impact"],
                            noise["todo"], 0, "rule", th_hash)

        def noise_gen():
            yield sse.ev_start(model="rule-based")
            yield sse.ev_warning("该条目命中降噪规则，未调用 AI")
            for k, label in (("conclusion", "核心结论"), ("impact", "潜在影响"),
                             ("thesis_impact", "对 thesis 的影响"),
                             ("todo", "待核查事项")):
                yield sse.ev_segment(k, label, noise[k])
            yield sse.ev_done(tokens=0)
        return StreamingResponse(noise_gen(), media_type="text/event-stream",
                                 headers=sse.SSE_HEADERS)

    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)

    async def gen():
        messages = prompts.entry_messages(stock, e, e.get("content"),
                                          quote=quote, freshness=freshness,
                                          thesis_ver=thesis_ver)
        yield sse.ev_start(model=_model("cheap"),
                           prompt_version=llm.PROMPT_VERSION)
        buf = []
        usage = {}
        try:
            async for piece in llm.chat_stream(messages, model=_model("cheap"),
                                               max_tokens=1200, usage_out=usage):
                buf.append(piece)
                yield sse.ev_chunk(piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return
        except Exception as ex:
            yield sse.ev_error(str(ex)[:200], kind="internal")
            return

        full = "".join(buf)
        segs = sse.split_segments(full, prompts.ENTRY_SEGMENTS)
        d = {k: t for k, _l, t in segs}
        for key, label, text in segs:
            yield sse.ev_segment(key, label, text)

        store.save_entry_ai(
            eid, _model("cheap"),
            d.get("conclusion", ""), d.get("impact", ""),
            d.get("thesis_impact", ""), d.get("todo", ""),
            usage.get("tokens", 0), llm.PROMPT_VERSION, th_hash)
        yield sse.ev_done(tokens=usage.get("tokens", 0), segments=len(segs))

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


class ChatIn(BaseModel):
    question: str
    model: str | None = None   # 默认 strong（追问用深度模型）


@router.post("/api/entry/{eid}/chat")
async def api_entry_chat(eid: str, body: ChatIn):
    """M2 追问：异步流式 + 统一 SSE"""
    e, ctx = _entry_for_ai(eid)
    if not e:
        fail("词条不存在", 404)
    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)

    scope = f"entry:{eid}"
    store.add_chat(scope, "user", body.question)
    history = store.list_chat(scope)

    async def gen():
        messages = prompts.followup_messages(
            ctx["stock"], e, e.get("content"), history[:-1], body.question,
            quote=ctx["quote"], freshness=ctx["freshness"],
            thesis_ver=store.thesis_version(e["code"]))
        yield sse.ev_start()
        buf = []
        try:
            async for piece in llm.chat_stream(
                    messages, model=body.model or _model("strong"),
                    max_tokens=1000):
                buf.append(piece)
                yield sse.ev_chunk(piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return
        except Exception as ex:
            yield sse.ev_error(str(ex)[:200], kind="internal")
            return
        store.add_chat(scope, "assistant", "".join(buf))
        yield sse.ev_done()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


class BatchIn(BaseModel):
    entry_ids: list[str]


@router.post("/api/ai/batch")
async def api_ai_batch(body: BatchIn):
    """M2 批量点评：异步流式"""
    if not body.entry_ids:
        fail("entry_ids 为空")
    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)

    entries = []
    code = None
    for eid in body.entry_ids[:20]:
        e = store.get_entry(eid)
        if not e:
            continue
        entries.append(e)
        code = e["code"]
    if not entries:
        fail("词条全部无效")
    stock = store.get_watch(code) or store.get_stock(code) or {"code": code}

    async def gen():
        messages = prompts.batch_messages(stock, entries)
        yield sse.ev_start(count=len(entries))
        buf = []
        try:
            async for piece in llm.chat_stream(messages, model=_model("cheap"),
                                               max_tokens=900):
                buf.append(piece)
                yield sse.ev_chunk(piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return
        except Exception as ex:
            yield sse.ev_error(str(ex)[:200], kind="internal")
            return
        yield sse.ev_done()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


# ---------------- M5 · 晨报 ----------------

@router.get("/api/daily")
async def api_daily():
    """晨报数据"""
    try:
        b = await asyncio.wait_for(asyncio.to_thread(watcher.make_daily_brief),
                                   timeout=180)
    except asyncio.TimeoutError:
        fail("生成超时", 504)
    return ok(b)


@router.post("/api/ai/daily-brief")
async def api_ai_daily_brief():
    """M2 AI 晨报：异步流式 + 存档"""
    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)
    b = await asyncio.to_thread(watcher.make_daily_brief)

    lines_in = []
    mk = b.get("market") or {}
    if mk:
        ov = "；".join(f"{x.get('name')} {x.get('price')}（{x.get('pct')}%）"
                       for x in (mk.get("overseas") or []) if x.get("price"))
        if ov:
            lines_in.append(f"海外隔夜：{ov}")
        nb = mk.get("northbound") or {}
        nb_txt = "；".join(
            f"{k}成交{(v[0].get('deal_amt_yi') if v else None)}亿"
            f" 领涨{(v[0].get('lead_stock') if v else '')}"
            for k, v in nb.items() if v)
        if nb_txt:
            lines_in.append(f"北向资金（净买入已停披露，看成交额）：{nb_txt}")
        cm = mk.get("commodities") or {}
        cm_txt = "；".join(f"{v.get('name')} {v.get('latest')}（1日{v.get('chg_1d')}%）"
                           for v in cm.values())
        if cm_txt:
            lines_in.append(f"商品期货：{cm_txt}")
        ml = mk.get("macro_latest") or {}
        ml_txt = "；".join(f"{v.get('label')} {v.get('value')}{v.get('unit', '')}"
                           f"（{v.get('period')}）" for v in ml.values())
        if ml_txt:
            lines_in.append(f"宏观最新：{ml_txt}")
        ev = mk.get("macro_events") or []
        if ev:
            lines_in.append("未来两周宏观公布：" + "；".join(
                f"{e.get('date')} {e.get('name')}"
                f"{'（预估）' if e.get('estimated') else ''}" for e in ev[:6]))
        lp = mk.get("limit_pools") or {}
        if lp:
            ladder = "、".join(f"{k}连板{v}只" for k, v in
                               (lp.get("ladder") or {}).items())
            top = "、".join(f"{x.get('name')}{x.get('lbc')}连板"
                            for x in (lp.get("top_ladder") or [])[:5])
            lines_in.append(
                f"短线情绪（{lp.get('date')}）：涨停{lp.get('zt_count')}只、"
                f"炸板{lp.get('zb_count')}只（炸板率{lp.get('zb_rate')}%）、"
                f"跌停{lp.get('dt_count')}只、最高{lp.get('max_lbc')}连板"
                + (f"；梯队：{ladder}" if ladder else "")
                + (f"；龙头：{top}" if top else ""))
        xq = mk.get("xueqiu_hot") or []
        if xq:
            lines_in.append("雪球热议：" + "；".join(
                f"{x.get('title', '')[:40]}（评{x.get('reply_count')}）"
                for x in xq[:5]))
        pol = mk.get("policy") or []
        if pol:
            lines_in.append("最新政策/监管动态：" + "；".join(
                f"[{x.get('source')}] {x.get('title', '')[:50]}"
                for x in pol[:6]))
        if mk.get("stale_fields"):
            lines_in.append(f"（市场数据缺失/过期字段：{mk['stale_fields']}，勿编造）")
    for s in b["stocks"]:
        q = s.get("price")
        lines_in.append(f"{s['name']}（{s['code']}）现价{q}，"
                        f"PE={s.get('pe')} PB={s.get('pb')}，thesis：{s['thesis']}")
        for label in ("公告", "新闻", "互动", "研报", "事件"):
            for it in s.get(label) or []:
                mark = "⚠" if it["level"] == "risk" else ("✓" if it["level"] == "positive" else "")
                ts = it.get("thesis_score") or {}
                score_txt = (f" [thesis{ts['score']:+.0f}]"
                             if ts.get("score") is not None else "")
                lines_in.append(f"  {label}{mark}: {it['title'][:60]}{score_txt}")
    today = datetime.now().strftime("%Y-%m-%d %A")
    prompt = (
        f"今天是 {today}。以下是我关注池的最新快照。请输出一份 ≤500 字的晨报，"
        f"开头写『晨报（{datetime.now().strftime('%Y-%m-%d')}）』，按每股一节：\n"
        "1. 一句话现状（价格+估值水平，数据缺失就写缺失）\n"
        "2. 近24h值得注意的信息（引用具体标题，标风险/利好）\n"
        "3. 结合 thesis 给今日观察点（条件化表述，不给无依据的价位）\n"
        "最后一段：今日整体风险提示 ≤2 行。\n"
        "资料不足的地方直接说'无新信息'，不要编。\n\n" + "\n".join(lines_in)
    )

    async def gen():
        yield sse.ev_start()
        buf = []
        try:
            async for piece in llm.chat_stream(
                    [{"role": "user", "content": prompt}],
                    model=_model("cheap"), max_tokens=1000):
                buf.append(piece)
                yield sse.ev_chunk(piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return
        except Exception as ex:
            yield sse.ev_error(str(ex)[:200], kind="internal")
            return
        content = "".join(buf)
        try:
            ts = datetime.now().strftime("%Y%m%d")
            (config.OUT_DIR / f"daily_{ts}.md").write_text(content, encoding="utf-8")
        except Exception:
            pass
        try:
            store.save_report(kind="daily_brief", code="",
                              title=f"晨报 {datetime.now().strftime('%Y-%m-%d')}",
                              content=content,
                              meta=json.dumps({"model": _model("cheap")},
                                              ensure_ascii=False))
        except Exception:
            pass
        yield sse.ev_done()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


# ---------------- M3 · AI 今日研究建议 ----------------

@router.post("/api/ai/today-focus")
async def api_ai_today_focus():
    """
    今日最值得研究的三件事。
    依据：近 24h 词条（风险优先）+ 关注池行情。无数据时明确拒绝生成。
    """
    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)

    c = store.conn()
    # 窗口：优先近 24h；不足 2 条时自动放宽到 7 天（避免收盘后永远无内容）
    window_h = 24
    rows = []
    for win in (24, 72, 168):
        cutoff = store.now() - win * 3600
        rows = c.execute("""
            SELECT e.*, COALESCE(NULLIF(s.name,''), e.code) AS nm
            FROM entry e LEFT JOIN stock s ON s.code=e.code
            WHERE e.code!='MARKET' AND e.published_at > ?
            ORDER BY CASE e.level WHEN 'risk' THEN 0 WHEN 'positive' THEN 1 ELSE 2 END,
                     e.published_at DESC LIMIT 20
        """, (cutoff,)).fetchall()
        if len(rows) >= 2:
            window_h = win
            break

    if len(rows) < 2:
        return ok({"available": False,
                   "msg": "近 7 天可分析信息不足（少于 2 条），暂不生成研究建议。"})

    items = []
    for r in rows[:12]:
        d = datetime.fromtimestamp(r["published_at"]).strftime("%m-%d")
        items.append(f"[{d}][{r['level']}][{r['type']}] {r['nm']}: {r['title'][:60]}")

    watch_lines = []
    for w in store.list_watch():
        q = store.latest_quote(w["code"])
        if q and q.get("price"):
            watch_lines.append(f"{w['name']}({w['code']}) {q['price']} "
                               f"{q['pct']:+.2f}%，thesis：{(w['thesis'] or '未设定')[:60]}")

    prompt = (
        f"以下是我关注池近 {window_h} 小时的信息和行情。"
        "请挑出**今天最值得我研究的三件事**。\n\n"
        f"【行情】\n" + "\n".join(watch_lines) + "\n\n"
        f"【信息】\n" + "\n".join(items) + "\n\n"
        "输出格式（每件事 ≤3 行）：\n"
        "1. 什么事（引用具体标题和日期）\n"
        "2. 为什么今天值得研究（对 thesis 的影响路径）\n"
        "3. 具体查什么（可执行的核查动作）\n\n"
        "要求：\n"
        "- 只从上面资料里挑，不许引入资料外的信息\n"
        "- 若信息量不足以支撑三件事，就只给能支撑的条数，并说明原因\n"
        "- 若全部是低信息量噪音，直接说'今日无值得优先研究的事项'\n"
        "- 不给买卖建议"
    )

    async def gen():
        yield sse.ev_start()
        buf = []
        try:
            async for piece in llm.chat_stream(
                    [{"role": "user", "content": prompt}],
                    model=_model("cheap"), max_tokens=900):
                buf.append(piece)
                yield sse.ev_chunk(piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return
        except Exception as ex:
            yield sse.ev_error(str(ex)[:200], kind="internal")
            return
        yield sse.ev_done()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


# ---------------- M5 · 全局助手 ----------------

class GlobalChatIn(BaseModel):
    question: str
    web: bool = True     # 默认联网检索


@router.post("/api/ai/global")
async def api_ai_global(body: GlobalChatIn):
    """
    全局 AI 助手：RAG + 可选联网检索（巨潮公告库 + 东财快讯）。
    多轮对话存 chat 表（scope=global）。
    """
    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)
    q = (body.question or "").strip()
    if not q:
        fail("问题不能为空")

    ctx = await asyncio.to_thread(store.rag_context, q)

    # 联网检索（后台线程，10s 超时保护）
    web_lines = []
    if body.web:
        try:
            web_results = await asyncio.wait_for(
                asyncio.to_thread(web_search, q), timeout=12)
            if web_results:
                web_lines = ["【外部检索结果】"]
                for w in web_results[:8]:
                    web_lines.append(f"- [外部][{w['source']}][{w['date']}] {w['title']}")
        except Exception:
            pass

    scope = "global"
    store.add_chat(scope, "user", q)
    history = store.list_chat(scope, limit=8)

    # 组装本地上下文（行情块用完整交易字段）
    lines = ["【我的关注池（含实时行情）】"]
    for w in ctx["watch"]:
        qq = ctx["quotes"].get(w["code"])
        if qq and qq.get("price"):
            qb = prompts.quote_block(qq)
            lines.append(f"- {w['name']}（{w['code']}）{qb}")
        else:
            lines.append(f"- {w['name']}（{w['code']}）无行情，thesis：{w['thesis'] or '未设定'}")
        if w.get("thesis"):
            lines.append(f"  └ thesis：{w['thesis']}")
    if ctx["hits"]:
        lines.append("\n【相关词条（本地检索命中）】")
        import datetime as _dt
        for h in ctx["hits"][:12]:
            d = _dt.datetime.fromtimestamp(h["published_at"]).strftime("%m-%d") if h.get("published_at") else ""
            lv = {"risk": "⚠风险", "positive": "✓利好"}.get(h["level"], "")
            lines.append(f"- [{d}][{h['type']}] {h['title']} {lv}")
    lines.append(f"\n（库内共 {ctx['total_entries']} 条词条）")

    system = prompts.global_system(
        "\n".join(lines) + ("\n\n" + "\n".join(web_lines) if web_lines else "")
    )

    async def gen():
        yield sse.ev_start(web_hits=len(web_lines) - 1 if web_lines else 0)
        msgs = [{"role": "system", "content": system}]
        for h in history[:-1]:
            msgs.append({"role": h["role"], "content": h["content"]})
        msgs.append({"role": "user", "content": q})
        buf = []
        try:
            async for piece in llm.chat_stream(msgs, model=_model("cheap"),
                                               max_tokens=900):
                buf.append(piece)
                yield sse.ev_chunk(piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return
        except Exception as ex:
            yield sse.ev_error(str(ex)[:200], kind="internal")
            return
        store.add_chat(scope, "assistant", "".join(buf))
        yield sse.ev_done()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


# ---------------- 多空辩论 ----------------

@router.post("/api/stock/{code}/debate")
async def api_stock_debate(code: str):
    """
    深度论证：看多研究员 → 看空研究员 → 交易员裁决。
    三阶段 SSE，全部引用已抓数据（公告/研报/互动/行情），可选外部检索补充。
    """
    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)
    stock = store.get_watch(code) or store.get_stock(code) or {"code": code, "name": code}
    if "tags" not in stock:
        stock["tags"] = []

    # 行情（全量交易字段 + 趋势指标）
    quote_obj = None
    q0 = store.latest_quote(code)
    if q0:
        quote_obj = dict(q0)
        try:
            k = fetcher.get_kline(code)
            m = fetcher.build_metrics({"code": code, "price": q0["price"], "pct": q0["pct"],
                                       "pe_ttm": q0["pe"], "pb": q0["pb"], "mcap_yi": q0["mcap"]}, k)
            if m:
                quote_obj.update({key: m.get(key) for key in
                                  ("high_1y", "low_1y", "position", "ma20", "ma60")})
        except Exception:
            pass

    # 收集本地资料（M7 修复：正文不再截断到 120 字，财报/重组等重要内容要完整进上下文）
    c = store.conn()
    import datetime as _dt
    qb = prompts.quote_block(quote_obj)
    mat_lines = [f"行情：{qb}"]

    # M7: 有色/铜相关股自动带铜价（主变量）
    ind = (stock.get("industry") or "") + " " + (stock.get("name") or "")
    wants_copper = any(k in ind for k in
                       ("铜", "有色", "金属", "岭南", "锌", "铅"))
    try:
        # 行业字段为空时，用公司名兜底判断不了的，也查一次铜（成本低）
        cu = fetcher.get_copper_futures(30) if wants_copper or not stock.get("industry") else None
        if cu:
            mat_lines.append(
                f"沪铜主连（{cu['date']}）：{cu['latest']:,.0f}，"
                f"日{cu['chg_1d']:+.2f}% 5日{cu['chg_5d']:+.2f}% "
                f"20日{cu['chg_20d']:+.2f}%，MA20 {cu['ma20']:,.0f} "
                f"MA60 {cu['ma60']:,.0f}，距年内高 "
                f"{(cu['latest']/cu['high_1y']-1)*100:.1f}%")
    except Exception:
        pass

    BUDGET = 14000          # 总字符预算，防超长
    used = len(qb)
    for t in ("notice", "report", "qa"):
        rows = store.list_entries(code, t, days=90, limit=10)
        for r in rows:
            d = _dt.datetime.fromtimestamp(r["published_at"]).strftime("%m-%d") if r.get("published_at") else ""
            body = (r.get("content") or "").strip()
            # 财报/季报/年报给足篇幅，其他词条 300 字
            is_fin = any(k in (r["title"] or "") for k in
                         ("季度报告", "年度报告", "半年度报告", "业绩", "重组"))
            cap = 6000 if is_fin else 300
            body = body[:cap]
            if used + len(body) > BUDGET:
                body = body[:max(0, BUDGET - used)] + "…"
            if not body:
                continue
            used += len(body)
            mat_lines.append(f"[{d}][{t}] {r['title']}\n{body}")
            if used >= BUDGET:
                break
        if used >= BUDGET:
            break
    # 外部补充
    try:
        web = await asyncio.wait_for(asyncio.to_thread(web_search, stock.get("name") or code), timeout=12)
        for w in web[:6]:
            mat_lines.append(f"[外部][{w['source']}][{w['date']}] {w['title']}")
    except Exception:
        pass
    material = "\n".join(mat_lines)

    async def gen():
        name = stock.get("name") or code
        thesis = stock.get("thesis") or "（未设定）"
        stage1, stage2, _ = prompts.debate_messages(stock, material)
        bull_text, bear_text = "", ""

        # 阶段一：看多
        yield sse.ev_progress("bull", detail="看多研究员")
        try:
            async for piece in llm.chat_stream(stage1, model=_model("cheap"),
                                               max_tokens=500):
                bull_text += piece
                yield sse._pack("bull", text=piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return

        # 阶段二：看空
        yield sse.ev_progress("bear", detail="看空研究员")
        try:
            async for piece in llm.chat_stream(stage2, model=_model("cheap"),
                                               max_tokens=500):
                bear_text += piece
                yield sse._pack("bear", text=piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return

        # 阶段三：裁决
        yield sse.ev_progress("judge", detail="交易员裁决")
        jmsgs = prompts.judge_messages(name, code, thesis, bull_text, bear_text,
                                       quote=quote_obj)
        judge = []
        try:
            async for piece in llm.chat_stream(jmsgs, model=_model("cheap"),
                                               max_tokens=700):
                judge.append(piece)
                yield sse._pack("judge", text=piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return

        scope = f"debate:{code}:{_dt.datetime.now().strftime('%Y%m%d')}"
        store.add_chat(scope, "bull", bull_text)
        store.add_chat(scope, "bear", bear_text)
        store.add_chat(scope, "judge", "".join(judge))
        # M6: 辩论归档
        try:
            store.save_report(
                kind="debate", code=code,
                title=f"{name} 多空辩论 {datetime.now().strftime('%m-%d')}",
                content=f"【看多】\n{bull_text}\n\n【看空】\n{bear_text}\n\n【裁决】\n{''.join(judge)}",
                meta=json.dumps({"model": _model("cheap")}, ensure_ascii=False))
        except Exception:
            pass
        yield sse.ev_done()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


# ---------------- M6 · 研究笔记与报告 ----------------

@router.get("/api/reports")
def api_list_reports(kind: str = "", code: str = "", period: str = "",
                     limit: int = 30, offset: int = 0):
    return ok(store.list_reports(kind, code, period, min(limit, 100), offset))


@router.get("/api/reports/{rid}")
def api_get_report(rid: int):
    r = store.get_report(rid)
    if not r:
        fail("报告不存在", 404)
    return ok(r)


@router.delete("/api/reports/{rid}")
def api_del_report(rid: int):
    c = store.conn()
    c.execute("DELETE FROM research_report WHERE id=?", (rid,))
    c.commit()
    return ok({"deleted": rid})


@router.get("/api/reports/{rid}/export")
def api_export_report(rid: int):
    """导出 Markdown"""
    r = store.get_report(rid)
    if not r:
        fail("报告不存在", 404)
    md = f"# {r['title']}\n\n"
    md += f"> 类型：{r['kind']} ｜ 期间：{r['period'] or '—'} ｜ "
    md += f"生成：{datetime.fromtimestamp(r['created_at']).strftime('%Y-%m-%d %H:%M')}\n\n"
    md += r["content"] + "\n"
    return Response(content=md, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition":
                             f"attachment; filename=report_{rid}.md"})


# ---------------- M6 · 月度研究复盘 ----------------

@router.get("/api/ai/review-stats")
def api_review_stats(code: str = "", period: str = "", horizons: str = "5,20"):
    """复盘统计（第四阶段）：当时判断 vs 后续走势，纯本地计算不调 LLM。
    code 为空统计全部标的；period='YYYY-MM' 只取该月判断；
    horizons 为逗号分隔的交易日数。样本不足在 note 里明确标注。"""
    try:
        hs = tuple(int(x) for x in horizons.split(",") if x.strip())
    except ValueError:
        fail("horizons 格式错误，应为逗号分隔整数如 5,20", 400)
    hs = tuple(h for h in hs if 1 <= h <= 250) or (5, 20)
    return ok(ailayer.review_stats(store, code=code, period=period,
                                   horizons=hs))


@router.post("/api/ai/monthly-review")
async def api_monthly_review(body: dict):
    """
    按公司生成月度复盘。严格按时间顺序引用资料（不事后伪装）。
    body: {code: "000001", period: "2026-11"}
    """
    if not llm.available():
        fail("LLM 未配置：请在「我的设置」填写 DeepSeek Key，或在 .env 设置 DEEPSEEK_API_KEY 后重启服务", 503)
    code = body.get("code", "")
    period = body.get("period") or datetime.now().strftime("%Y-%m")
    if not code:
        fail("缺少 code", 400)
    stock = store.get_watch(code) or store.get_stock(code) or {"code": code, "name": code}

    start_ts, end_ts = store.monthly_window(period)
    rows = store.conn().execute("""
        SELECT e.*, COALESCE(NULLIF(s.name,''), e.code) AS nm
        FROM entry e LEFT JOIN stock s ON s.code=e.code
        WHERE e.code=? AND e.published_at>=? AND e.published_at<?
        ORDER BY e.published_at ASC
    """, (code, start_ts, end_ts)).fetchall()

    if not rows:
        return ok({"available": False,
                   "msg": f"{period} 期间 {stock.get('name') or code} 无任何资料，无法复盘。"})

    # 按时间正序列出（复盘必须按历史时间顺序）
    items = []
    for r in rows:
        d = datetime.fromtimestamp(r["published_at"]).strftime("%m-%d")
        items.append(f"[{d}][{r['type']}][{r['level']}] {r['title'][:60]}")

    # 该月 thesis 变更史
    th_changes = [h for h in store.list_thesis_history(code, 50)
                  if start_ts <= (h["changed_at"] or 0) < end_ts]
    th_lines = []
    for h in th_changes:
        d = datetime.fromtimestamp(h["changed_at"]).strftime("%m-%d")
        th_lines.append(f"[{d}] 修改为：{h['thesis_new'][:60]}"
                        + (f"（原因：{h['reason']}）" if h["reason"] else ""))

    # 该月已有的研究报告（晨报等）
    reports = store.list_reports(code=code, limit=20)
    rep_lines = [f"- {r['title']}" for r in reports
                 if start_ts <= (r["created_at"] or 0) < end_ts]

    prompt = (
        f"公司：{stock.get('name') or code}（{code}）\n"
        f"复盘期间：{period}（{len(rows)} 条资料，按时间正序）\n\n"
        f"【当月资料时间线】\n" + "\n".join(items) + "\n\n"
    )
    if th_lines:
        prompt += f"【当月 thesis 变更】\n" + "\n".join(th_lines) + "\n\n"
    if rep_lines:
        prompt += f"【当月已生成的研究记录】\n" + "\n".join(rep_lines[:8]) + "\n\n"

    # 第四阶段复盘闭环：当时判断 vs 后续走势的量化统计（本地计算）
    try:
        stats = ailayer.review_stats(store, code=code, period=period)
        stat_lines = [f"判断样本 {stats['samples']} 条"
                      f"（有方向 {stats['directional']} 条，"
                      f"来源 {stats['by_source']}）"]
        for h, v in stats["horizons"].items():
            if v["n"]:
                stat_lines.append(
                    f"后续 {h} 个交易日：样本 {v['n']}，命中 {v['hits']}，"
                    f"命中率 {v['hit_rate']}%，方向对齐平均收益 "
                    f"{v['avg_aligned_ret']}%")
        if stats["note"]:
            stat_lines.append(stats["note"])
        prompt += "【判断复盘统计（本地量化，勿改数字）】\n" + \
            "\n".join(stat_lines) + "\n\n"
    except Exception:
        pass

    prompt += (
        "请输出月度复盘（≤600 字，严格依据上面时间线，不引入资料外信息）：\n"
        "1. 本月重要变化（按时间顺序列举 2-4 条，引用具体日期和标题）\n"
        "2. 当前 thesis 得到哪些支持 / 被哪些信息削弱（分别列点）\n"
        "3. 哪些风险得到确认 / 哪些问题仍未解决\n"
        "4. 下月研究重点（2-3 条可执行动作）\n\n"
        "资料不足以判断的部分明确写'资料未覆盖'。不给买卖建议。\n"
    )

    async def gen():
        yield sse.ev_start(period=period, code=code, entries=len(rows))
        buf = []
        try:
            async for piece in llm.chat_stream(
                    [{"role": "user", "content": prompt}],
                    model=_model("cheap"), max_tokens=1200):
                buf.append(piece)
                yield sse.ev_chunk(piece)
        except llm.LLMError as ex:
            yield sse.ev_error(str(ex), kind=ex.kind)
            return
        except Exception as ex:
            yield sse.ev_error(str(ex)[:200], kind="internal")
            return
        content = "".join(buf)
        rid = store.save_report(
            kind="monthly_review", code=code,
            title=f"{stock.get('name') or code} · {period} 月度复盘",
            content=content, period=period,
            meta=json.dumps({"entries": len(rows), "model": _model("cheap")},
                            ensure_ascii=False))
        yield sse.ev_done(report_id=rid)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers=sse.SSE_HEADERS)


# ---------------- M8 · AI 状态 / 用量 ----------------

@router.get("/api/ai/status")
def api_ai_status():
    """1.0 兼容端点：该用户是否已配 Key"""
    return ok({"available": llm.available(), "key_source": llm.key_source(),
               "prompt_version": llm.PROMPT_VERSION})


@router.get("/api/ai/usage")
def api_ai_usage():
    """成本面板：单用户，统计 uid=1 的用量"""
    uid = 1
    c = store.conn()
    n_cache = c.execute("SELECT COUNT(*) n FROM entry_ai WHERE user_id=?",
                        (uid,)).fetchone()["n"]
    n_chat = c.execute(
        "SELECT COUNT(*) n FROM chat WHERE user_id=? AND role='user'",
        (uid,)).fetchone()["n"]
    n_chat_msg = c.execute("SELECT COUNT(*) n FROM chat WHERE user_id=?",
                           (uid,)).fetchone()["n"]
    models = c.execute(
        "SELECT model, COUNT(*) n FROM entry_ai WHERE user_id=? GROUP BY model",
        (uid,)).fetchall()
    # 估算（deepseek-chat 输入1元/1M 输出2元/1M；解读约 in 900 + out 500 tok）
    est_calls = n_cache + n_chat
    est_tokens = est_calls * 1400
    est_cost = est_tokens / 1e6 * 1.5   # 混合均价近似
    return ok({
        "cached_interpretations": n_cache,
        "chat_rounds": n_chat,
        "chat_messages": n_chat_msg,
        "by_model": [{"model": r["model"], "count": r["n"]} for r in models],
        "est_total_calls": est_calls,
        "est_tokens": est_tokens,
        "est_cost_cny": round(est_cost, 2),
        "note": "估算值：按每条解读/追问约1400 tokens、混合单价1.5元/1M tokens 计",
    })


# ---------------- M8 · 每个人的 DeepSeek Key ----------------

class KeyIn(BaseModel):
    api_key: str


class AiSettingsIn(BaseModel):
    model_cheap: str | None = None
    model_strong: str | None = None
    ai_enabled: bool | None = None


@router.get("/api/me/key")
def api_get_key():
    """只返回是否已配 + 脱敏提示，绝不返回明文"""
    return ok(usersecret.get_public(1))


@router.put("/api/me/key")
def api_put_key(body: KeyIn):
    try:
        return ok(usersecret.save_key(1, body.api_key))
    except ValueError as e:
        fail(str(e), 400)


@router.delete("/api/me/key")
def api_del_key():
    return ok(usersecret.delete_key(1))


@router.post("/api/me/key/test")
async def api_test_key():
    """用配置的 Key 发一次最小请求，验证连通性"""
    uid = 1
    if not llm.available(uid):
        fail("还没配置 Key", 400)
    try:
        r = await llm.chat(
            [{"role": "user", "content": "回复两个字：可用"}],
            model=_model("cheap"), max_tokens=16, timeout=30, uid=uid)
        usersecret.mark_tested(uid, True)
        return ok({"ok": True, "reply": (r.get("text") or "")[:40],
                   "tokens": r.get("tokens", 0)})
    except llm.LLMError as e:
        usersecret.mark_tested(uid, False)
        return {"ok": False, "msg": f"{e.kind}: {e}"}


@router.put("/api/me/ai-settings")
def api_put_ai_settings(body: AiSettingsIn):
    return ok(usersecret.save_settings(
        1, body.model_cheap, body.model_strong, body.ai_enabled))


@router.get("/api/chat/global")
def api_chat_global(limit: int = 30):
    return ok(store.list_chat("global", limit))


@router.delete("/api/chat/global")
def api_chat_global_clear():
    store.clear_chat("global")
    return ok({"cleared": True})