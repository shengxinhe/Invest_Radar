# -*- coding: utf-8 -*-
"""系统级路由：健康检查、库统计、风险轮询、通知标记"""
import asyncio
import json

from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from invest_radar import config, store, watcher

router = APIRouter()

DATA_ACTION_TIMEOUT = 180


def ok(data):
    return {"ok": True, "data": data, "ts": int(datetime.now().timestamp())}


def fail(msg, code=400):
    raise HTTPException(status_code=code, detail=msg)


@router.get("/api/health")
def health():
    """公开：仅存活状态（M1 脱敏，不再暴露库统计）"""
    return {"ok": True, "ts": int(datetime.now().timestamp()), "service": "radar", "version": "2.0.0"}


@router.get("/api/stats")
def api_stats():
    """需登录：库统计"""
    return ok(store.stats())


@router.post("/api/watcher/tick")
async def api_watcher_tick():
    """跑一轮风险轮询。schedule 定时唤醒时调用。"""
    try:
        r = await asyncio.wait_for(asyncio.to_thread(watcher.watch_tick, True),
                                   timeout=DATA_ACTION_TIMEOUT)
    except asyncio.TimeoutError:
        fail("轮询超时", 504)
    return ok(r)


@router.get("/api/watcher/queue")
def api_watcher_queue():
    q = config.DATA_DIR / "alerts_queue.json"
    try:
        return ok(json.loads(q.read_text(encoding="utf-8")))
    except Exception:
        return ok([])


@router.get("/api/notify/stats")
def api_notify_stats():
    from invest_radar import notify
    return ok({"by_level": notify.stats(),
               "pending_p1": len(notify.pending_by_level("p1")),
               "pending_p2": len(notify.pending_by_level("p2")),
               "quota": notify.daily_quota_ok()[1] or "ok"})


class NotifyMarkIn(BaseModel):
    id: int
    status: str = "sent"


@router.post("/api/notify/mark")
def api_notify_mark(body: NotifyMarkIn):
    from invest_radar import notify
    if body.status == "sent":
        notify.mark_sent(body.id)
    elif body.status == "failed":
        notify.mark_failed(body.id)
    else:
        fail("status 只能是 sent/failed", 400)
    return ok({"id": body.id, "status": body.status})