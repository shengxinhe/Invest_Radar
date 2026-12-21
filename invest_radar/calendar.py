# -*- coding: utf-8 -*-
"""
A 股交易日历：周末 + 内置节假日表 + 配置覆盖。

内置表来源：上海证券交易所《关于上海证券交易所2026年部分节假日休市安排的通知》
（上证公告〔2025〕45号，2025-12-22 发布），深交所/北交所同日发布相同安排。
只收录落在周一~周五的休市日（周末本就休市）：
  元旦 1/1；春节 2/16-2/20、2/23；清明 4/6；劳动节 5/1、5/4、5/5；
  端午 6/19；中秋 9/25；国庆 10/1、10/2、10/5、10/6、10/7。

覆盖方式（config / config.local.py 任一）：
  HOLIDAYS = ["2027-01-01", ...]          # 追加休市日
  EXTRA_TRADING_DAYS = ["2026-02-14"]     # 调休上班但交易所开市等特殊日
  HOLIDAY_FILE = "data/holidays.json"     # {"holidays": [...], "extra_trading_days": [...]}
新一年休市表发布后，往 config 里加或更新 HOLIDAY_FILE 即可，不必改代码。
"""
import datetime as _dt
import json
from pathlib import Path

from . import config

# 2026 年 A 股工作日休市（来源见模块 docstring）
_BUILTIN_HOLIDAYS = {
    "2026-01-01",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19",
    "2026-02-20", "2026-02-23",
    "2026-04-06",
    "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19",
    "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
}

_cache = {"sig": None, "holidays": set(), "extra": set()}


def _load_overrides():
    """读 config 覆盖 + HOLIDAY_FILE；文件 mtime 变化时自动重读。"""
    holidays = set(_BUILTIN_HOLIDAYS)
    extra = set()
    for d in getattr(config, "HOLIDAYS", None) or []:
        holidays.add(str(d)[:10])
    for d in getattr(config, "EXTRA_TRADING_DAYS", None) or []:
        extra.add(str(d)[:10])
    f = getattr(config, "HOLIDAY_FILE", "") or ""
    sig = (tuple(sorted(holidays)), tuple(sorted(extra)), str(f))
    if f:
        p = Path(f)
        if not p.is_absolute():
            p = config.ROOT / p
        try:
            sig = sig + (p.stat().st_mtime,)
            data = json.loads(p.read_text(encoding="utf-8"))
            for d in data.get("holidays") or []:
                holidays.add(str(d)[:10])
            for d in data.get("extra_trading_days") or []:
                extra.add(str(d)[:10])
        except Exception:
            pass
    if _cache["sig"] != sig:
        _cache.update(sig=sig, holidays=holidays, extra=extra)
    return _cache["holidays"], _cache["extra"]


def _as_date(d):
    if d is None:
        return _dt.date.today()
    if isinstance(d, _dt.datetime):
        return d.date()
    if isinstance(d, _dt.date):
        return d
    return _dt.date.fromisoformat(str(d)[:10])


def is_trading_day(d=None) -> bool:
    day = _as_date(d)
    holidays, extra = _load_overrides()
    key = day.isoformat()
    if key in extra:
        return True
    if key in holidays:
        return False
    return day.weekday() < 5


def is_trading_time(now=None) -> bool:
    """交易时段：交易日 09:30-11:30、13:00-15:00（含集合竞价缓冲 09:15 起）。"""
    dt = now or _dt.datetime.now()
    if not is_trading_day(dt):
        return False
    hm = dt.hour * 60 + dt.minute
    return (9 * 60 + 15 <= hm <= 11 * 60 + 30) or (13 * 60 <= hm <= 15 * 60 + 5)


def market_state(now=None) -> dict:
    """给 UI/AI 上下文用的市场状态。"""
    dt = now or _dt.datetime.now()
    trading_day = is_trading_day(dt)
    return {
        "date": dt.date().isoformat(),
        "is_trading_day": trading_day,
        "is_trading_time": is_trading_time(dt),
        "reason": "" if trading_day else (
            "周末休市" if dt.weekday() >= 5 else "节假日休市"),
    }
