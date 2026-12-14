# -*- coding: utf-8 -*-
"""关注池 / 资讯状态 / 研究笔记 路由（从 server/main.py 拆分）"""
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from invest_radar import store

router = APIRouter()


# ---------------- 工具 ----------------

def ok(data):
    return {"ok": True, "data": data, "ts": int(datetime.now().timestamp())}


def fail(msg, code=400):
    raise HTTPException(status_code=code, detail=msg)


# ---------------- 关注池 ----------------

@router.get("/api/watch")
def api_watch():
    items = store.list_watch()
    # 补最新行情（批量查询，避免 N+1）
    quotes = store.latest_quotes_map([it["code"] for it in items])
    for it in items:
        q = quotes.get(it["code"])
        if q:
            it["price"] = q["price"]
            it["pct"] = q["pct"]
            it["pe"] = q["pe"]
            it["pb"] = q["pb"]
            it["mcap"] = q["mcap"]
            it["quote_ts"] = q["ts"]
    return ok(items)


class WatchIn(BaseModel):
    code: str
    thesis: str | None = None
    keywords: list[str] | None = None
    role: str | None = None
    tags: list[str] | None = None
    sort: int | None = None
    reason: str | None = None      # M4: thesis 修改原因


@router.post("/api/watch")
def api_watch_add(w: WatchIn):
    code = (w.code or "").strip()
    if not code.isdigit() or len(code) != 6:
        fail("股票代码必须是 6 位数字")
    store.init()
    store.upsert_watch(code=code, role=w.role, thesis=w.thesis,
                       keywords=w.keywords, tags=w.tags, sort=w.sort)
    return ok(store.get_watch(code))


@router.delete("/api/watch/{code}")
def api_watch_del(code: str):
    store.del_watch(code)
    return ok({"code": code, "deleted": True})


class ReorderIn(BaseModel):
    codes: list[str]


@router.put("/api/watch/reorder")
def api_watch_reorder(body: ReorderIn):
    """拖拽排序：按传入顺序写 sort（只影响自己）"""
    store.reorder_watch(body.codes[:200])
    return ok({"updated": len(body.codes[:200])})


class ThesisIn(BaseModel):
    """M8: code 由路径给，body 只需 thesis（兼容旧前端多传 code 也不报错）"""
    thesis: str | None = None
    keywords: list[str] | None = None
    role: str | None = None
    tags: list[str] | None = None
    reason: str | None = None
    code: str | None = None


@router.put("/api/watch/{code}/thesis")
def api_update_thesis(code: str, w: ThesisIn):
    """M4: 在线编辑 thesis，旧值写入 thesis_history（AI 缓存随之失效）"""
    exist = store.get_watch(code)
    if not exist:
        fail("该票不在关注池", 404)
    old = exist.get("thesis") or ""
    new = w.thesis if w.thesis is not None else old
    store.upsert_watch(code=code, thesis=w.thesis, keywords=w.keywords,
                       role=w.role, tags=w.tags)
    if (new or "").strip() != (old or "").strip():
        store.save_thesis_change(code, old, new, w.reason or "")
    return ok({**(store.get_watch(code) or {}),
               "thesis_version": store.thesis_version(code)})


@router.get("/api/watch/{code}/thesis/history")
def api_thesis_history(code: str):
    return ok(store.list_thesis_history(code, 30))


# ---------------- M4 · 资讯处理状态 ----------------

class EntryStateIn(BaseModel):
    status: str | None = None
    is_read: bool | None = None
    note: str | None = None


class BulkStateIn(BaseModel):
    entry_ids: list[str]
    status: str | None = None
    is_read: bool | None = None


@router.post("/api/entry/{eid}/state")
def api_set_entry_state(eid: str, body: EntryStateIn):
    if body.status and body.status not in store.STATUS_LABEL:
        fail(f"未知状态 {body.status}", 400)
    return ok(store.set_entry_state(eid, body.status, body.is_read, body.note))


@router.post("/api/entries/state")
def api_bulk_state(body: BulkStateIn):
    if body.status and body.status not in store.STATUS_LABEL:
        fail(f"未知状态 {body.status}", 400)
    n = store.bulk_set_state(body.entry_ids[:200], body.status, body.is_read)
    return ok({"updated": n})


@router.get("/api/entries/states")
def api_state_counts():
    return ok(store.state_counts())


# ---------------- M6 · 研究笔记与报告 ----------------

class ResearchIn(BaseModel):
    code: str
    title: str
    content: str = ""
    tags: str = ""
    entry_ids: str = ""


class ResearchUpdIn(BaseModel):
    title: str | None = None
    content: str | None = None
    tags: str | None = None
    entry_ids: str | None = None


@router.post("/api/research")
def api_add_research(body: ResearchIn):
    if not body.title.strip():
        fail("标题不能为空", 400)
    rid = store.add_research(body.code, body.title.strip(), body.content,
                             body.tags, body.entry_ids)
    return ok(store.get_research(rid))


@router.put("/api/research/{rid}")
def api_upd_research(rid: int, body: ResearchUpdIn):
    if not store.get_research(rid):
        fail("笔记不存在", 404)
    store.update_research(rid, body.title, body.content, body.tags, body.entry_ids)
    return ok(store.get_research(rid))


@router.delete("/api/research/{rid}")
def api_del_research(rid: int):
    store.delete_research(rid)
    return ok({"deleted": rid})


@router.get("/api/research")
def api_list_research(code: str = "", q: str = "", limit: int = 50, offset: int = 0):
    return ok(store.list_research(code, q, min(limit, 100), offset))


@router.get("/api/research/{rid}")
def api_get_research(rid: int):
    r = store.get_research(rid)
    if not r:
        fail("笔记不存在", 404)
    return ok(r)
