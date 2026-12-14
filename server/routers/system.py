import asyncio
from datetime import datetime

from fastapi import APIRouter

from invest_radar import config, store, watcher, fetcher

router = APIRouter()


def ok(data):
    """与其他 router 保持一致的响应包装（原先指向已删除的 server.utils）。"""
    return {"ok": True, "data": data, "ts": int(datetime.now().timestamp())}


@router.get('/api/system/sources')
async def get_sources():
    result = await asyncio.to_thread(fetcher.probe_sources)
    return ok(result)


@router.get('/api/health')
def health():
    return {"ok": True}


@router.get('/api/notify/stats')
def notify_stats():
    try:
        cnt = store.conn().execute("SELECT COUNT(*) FROM notification_log").fetchone()[0]
    except Exception:
        cnt = 0
    return ok({"total": cnt})


@router.get('/api/watcher/queue')
def watcher_queue():
    try:
        q = watcher.get_queue() if hasattr(watcher, "get_queue") else []
    except Exception:
        q = []
    return ok(q)
