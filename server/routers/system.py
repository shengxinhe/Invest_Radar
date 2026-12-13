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
