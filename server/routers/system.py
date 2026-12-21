import asyncio
from datetime import datetime

from fastapi import APIRouter

from invest_radar import calendar as radar_calendar
from invest_radar import config, notify, sources, store, watcher, fetcher

router = APIRouter()


def ok(data):
    """与其他 router 保持一致的响应包装。"""
    return {"ok": True, "data": data, "ts": int(datetime.now().timestamp())}


@router.get('/api/system/sources')
async def get_sources():
    result = await asyncio.to_thread(fetcher.probe_sources)
    return ok(result)


@router.get('/api/system/probe')
async def system_probe():
    """
    自检：各数据源探针（可用性/延迟/最近成功/限流）+ 市场状态 + 通知队列概况。
    探针真实请求上游（只读，东财仍走串行限流）。
    """
    results = await asyncio.to_thread(sources.probe_all)
    return ok({
        "sources": results,
        "market": radar_calendar.market_state(),
        "watcher": {
            "enabled": bool(getattr(config, "WATCHER_ENABLED", True)),
            "interval_sec": int(getattr(config, "WATCHER_INTERVAL_SEC", 900) or 900),
            "queue_len": len(watcher.get_queue()),
            "channels": [c["type"] for c in notify.channels_from_config()],
        },
        "notify": notify.stats(),
    })


@router.get('/api/health')
def health():
    return {"ok": True}


@router.get('/api/notify/stats')
def notify_stats():
    return ok(notify.stats())


@router.get('/api/watcher/queue')
def watcher_queue():
    """真实队列：文件告警队列（此前 watcher.get_queue 不存在恒返回空）。"""
    return ok(watcher.get_queue())


@router.post('/api/watcher/tick')
async def watcher_tick():
    """手动触发一轮公告轮询 + 通知投递。"""
    report = await asyncio.to_thread(watcher.watch_tick, quiet=True)
    return ok(report)
