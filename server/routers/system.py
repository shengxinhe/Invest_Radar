import asyncio

from fastapi import APIRouter

from invest_radar import config, store, watcher, fetcher

from ..utils import ok

router = APIRouter()


@router.get('/api/system/sources')
async def get_sources():
    result = await asyncio.to_thread(fetcher.probe_sources)
    return ok(result)
