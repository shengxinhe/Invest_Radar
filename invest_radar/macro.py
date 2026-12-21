# -*- coding: utf-8 -*-
"""
宏观公布日历（扩源第一批）。

实测结论（2026-12-21）：东财 datacenter 有 CPI/PPI/PMI/货币供应/新增贷款的
最新实际值（fetcher.get_macro_latest），但没有免费的「未来公布日历」结构化接口；
央行公开市场操作亦无免费结构化接口。故日历采用「内置公布规律表 + 配置文件覆盖」：

  - 内置规律（国家统计局/央行历年公布惯例，节假日顺延仅作提示不保证）：
    PMI：每月最后一天（统计局）/ 次月首个工作日（财新，暂未接入）
    CPI/PPI：次月 9~10 日
    社融/新增贷款/M2：次月 10~15 日（央行，窗口期）
    LPR：每月 20 日（遇节假日顺延）
    GDP：季后 15~18 日（1/4/7/10 月）
  - 精确日期覆盖：config.MACRO_CALENDAR_FILE 指向 JSON：
    [{"date": "2027-01-09", "name": "CPI/PPI", "note": "..."}]
    或 config.MACRO_EVENTS 同格式列表。覆盖项优先于规律推算（同名同月去重）。
  - 央行公开市场操作：无结构化源，晨报只提示「关注央行公开市场操作公告」，
    不编造操作量。实际值以中国人民银行官网公告为准。

更新方式：每年底按统计局《主要统计信息发布日程表》把精确日期写进配置文件；
不写也能用规律推算，事件标注 estimated=True。
"""
import datetime
import json
from pathlib import Path

from . import config

# (名称, 规则) 规则: ("month_end",) / ("next_month_day", 日) /
# ("next_month_window", 起, 止) / ("monthly_day", 日) / ("quarter_month_day", 日)
_RULES = [
    ("制造业PMI", ("month_end",)),
    ("CPI/PPI", ("next_month_day", 10)),
    ("社融/新增贷款/M2", ("next_month_window", 10, 15)),
    ("LPR报价", ("monthly_day", 20)),
    ("GDP", ("quarter_month_day", 17)),
]


def _month_add(y, m, delta):
    m2 = m + delta
    return y + (m2 - 1) // 12, (m2 - 1) % 12 + 1


def _month_end(y, m):
    ny, nm = _month_add(y, m, 1)
    return datetime.date(ny, nm, 1) - datetime.timedelta(days=1)


def _rule_dates(name, rule, start, end):
    """生成 [start, end] 内该规则的事件日期（规律推算，estimated）。"""
    out = []
    y, m = start.year, start.month
    # 向前多看一个月（next_month 规则的事件可能落在窗口内）
    y, m = _month_add(y, m, -1)
    for _ in range(16):
        kind = rule[0]
        dates = []
        if kind == "month_end":
            dates = [_month_end(y, m)]
        elif kind == "monthly_day":
            dates = [datetime.date(y, m, min(rule[1], _month_end(y, m).day))]
        elif kind == "next_month_day":
            ny, nm = _month_add(y, m, 1)
            dates = [datetime.date(ny, nm, min(rule[1], _month_end(ny, nm).day))]
        elif kind == "next_month_window":
            ny, nm = _month_add(y, m, 1)
            dates = [datetime.date(ny, nm, rule[1])]
        elif kind == "quarter_month_day":
            if m in (1, 4, 7, 10):
                dates = [datetime.date(y, m, min(rule[1], _month_end(y, m).day))]
        for d in dates:
            if start <= d <= end:
                note = ""
                if kind == "next_month_window":
                    note = f"公布窗口 {rule[1]}~{rule[2]} 日"
                out.append({"date": d.isoformat(), "name": name,
                            "note": note, "estimated": True})
        y, m = _month_add(y, m, 1)
        if datetime.date(y, m, 1) > end + datetime.timedelta(days=40):
            break
    return out


def _config_events():
    events = list(getattr(config, "MACRO_EVENTS", None) or [])
    path = getattr(config, "MACRO_CALENDAR_FILE", "") or ""
    if path:
        try:
            p = Path(path)
            if not p.is_absolute():
                p = config.ROOT / path
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list):
                events.extend(data)
        except Exception:
            pass  # 配置坏了不拖垮晨报，规律推算兜底
    out = []
    for e in events:
        if isinstance(e, dict) and e.get("date") and e.get("name"):
            out.append({"date": str(e["date"])[:10], "name": str(e["name"]),
                        "note": str(e.get("note") or ""), "estimated": False})
    return out


def upcoming_events(days=14, today=None):
    """未来 N 天宏观公布事件（配置精确日期优先，规律推算补齐）。"""
    today = today or datetime.date.today()
    end = today + datetime.timedelta(days=int(days or 14))
    exact = [e for e in _config_events()
             if today.isoformat() <= e["date"] <= end.isoformat()]
    exact_keys = {(e["name"], e["date"][:7]) for e in exact}
    out = list(exact)
    for name, rule in _RULES:
        for e in _rule_dates(name, rule, today, end):
            if (e["name"], e["date"][:7]) in exact_keys:
                continue
            out.append(e)
    out.sort(key=lambda x: (x["date"], x["name"]))
    return out
