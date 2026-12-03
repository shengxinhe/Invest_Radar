# -*- coding: utf-8 -*-
"""
股东跟踪 —— 查询指定自然人在 A 股前十大流通股东中的持仓与变动

用法:
    python scripts/track_holders.py                 # 用 --people 指定的名单
    python scripts/track_holders.py 张三 李四        # 临时指定人名
    python scripts/track_holders.py --focus 600519   # 额外关注某只票的季度价格带

数据源: 东财 datacenter RPT_F10_EH_FREEHOLDERS（前十流通股东，季报口径）
说明: 股东买入价不公开，只能按季度价格区间 + VWAP 估算成本带。

首次使用建议先跑一次确认能取到数据；名单请放在本地配置文件里，
不要写进本文件（避免真实姓名进入版本库）。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
DC = "https://datacenter-web.eastmoney.com/api/data/v1/get"
LOCAL_CFG = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "data", "holders.json")

# 默认留空；实际名单从 data/holders.json 读取，或命令行传入
DEFAULT_PEOPLE = []
FOCUS = {}


def _load_local():
    """从 data/holders.json 读人名与关注标的（该目录已被 gitignore）"""
    global DEFAULT_PEOPLE, FOCUS
    try:
        with open(LOCAL_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
        DEFAULT_PEOPLE = cfg.get("people") or []
        FOCUS = cfg.get("focus") or {}
    except Exception:
        pass


def _get(url, retries=3):
    for i in range(retries):
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", UA)
            req.add_header("Referer", "https://data.eastmoney.com/")
            return json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8"))
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(1.5)


def holdings(name, pages=3):
    """取某人全部披露持仓"""
    f = urllib.parse.quote(f'(HOLDER_NAME="{name}")')
    out = []
    for page in range(1, pages + 1):
        url = (DC + "?reportName=RPT_F10_EH_FREEHOLDERS&columns=ALL&filter=" + f +
               f"&pageNumber={page}&pageSize=50&sortColumns=END_DATE&sortTypes=-1"
               "&source=WEB&client=WEB")
        d = _get(url)
        rows = ((d.get("result") or {}).get("data")) or []
        if not rows:
            break
        out.extend(rows)
    return out


def latest_by_stock(rows):
    """每只票的最新一期披露"""
    best = {}
    for r in rows:
        code = r.get("SECURITY_CODE")
        d = (r.get("END_DATE") or "")[:10]
        if code not in best or d > best[code]["d"]:
            best[code] = {
                "d": d,
                "name": r.get("SECURITY_NAME_ABBR"),
                "num": r.get("HOLD_NUM") or 0,
                "chg": r.get("HOLD_NUM_CHANGE"),
                "ratio": r.get("FREE_HOLDNUM_RATIO"),
            }
    return best


def quarterly_price(code):
    """从本地服务取周线，聚合季度价格区间"""
    try:
        url = f"http://127.0.0.1:8000/api/stock/{code}/kline?period=week&limit=200"
        d = json.loads(urllib.request.urlopen(url, timeout=40).read().decode("utf-8"))["data"]
        bars = d["bars"]
        import datetime
        div = 1000 if bars[-1]["timestamp"] > 1e11 else 1
        q = defaultdict(list)
        for b in bars:
            dt = datetime.datetime.fromtimestamp(b["timestamp"] / div)
            q[f"{dt.year}Q{(dt.month - 1) // 3 + 1}"].append(b)
        out = {}
        for k, rs in q.items():
            out[k] = {
                "lo": min(b["low"] for b in rs),
                "hi": max(b["high"] for b in rs),
                "avg": sum((b["open"] + b["close"]) / 2 for b in rs) / len(rs),
            }
        return out
    except Exception:
        return {}


def report(people):
    for name in people:
        rows = holdings(name)
        if not rows:
            print(f"\n{name}: 无公开披露记录（可能未进过任何前十大）")
            continue
        best = latest_by_stock(rows)
        print(f"\n{'=' * 62}")
        print(f"  {name}  共 {len(rows)} 条披露 / {len(best)} 只标的")
        print(f"{'=' * 62}")
        for code, info in sorted(best.items(), key=lambda x: -x[1]["num"]):
            tag = " ★" if code in FOCUS else ""
            print(f"  {code} {(info['name'] or '')[:8]:<9}{tag} "
                  f"{info['num']:>12,}  变动={info['chg']}  "
                  f"占流通={info['ratio']}  ({info['d']})")
            hist = sorted([r for r in rows if r.get("SECURITY_CODE") == code],
                          key=lambda r: (r.get("END_DATE") or ""), reverse=True)[:3]
            for h in hist:
                print(f"       {(h.get('END_DATE') or '')[:10]}  "
                      f"{h.get('HOLD_NUM') or 0:>12,}  {h.get('HOLD_NUM_CHANGE')}")


def cost_estimate(code, name, quarters=None):
    """按季度价格区间推算可能的成本带"""
    q = quarterly_price(code)
    if not q:
        print(f"\n{name}({code}): 无价格数据")
        return
    print(f"\n{name}（{code}）季度价格区间 —— 用于推算大户成本带")
    print("  季度   |  最低  |  最高  | 均价")
    for k in sorted(q)[-10:]:
        v = q[k]
        print(f"  {k} | {v['lo']:6.2f} | {v['hi']:6.2f} | {v['avg']:6.2f}")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    _load_local()
    people = args or DEFAULT_PEOPLE

    if not people:
        print("未指定跟踪对象。")
        print(f"  方式一：创建 {LOCAL_CFG}，内容如 "
              '{"people": ["某某"], "focus": {"600519": "贵州茅台"}}')
        print("  方式二：命令行传入 python scripts/track_holders.py 某某")
        print("\n该文件位于 data/ 目录，已被 .gitignore 排除，不会进入版本库。")
        return

    print("股东持仓跟踪（东财前十大流通股东披露，季报口径）")
    print(f"时间: {time.strftime('%Y-%m-%d %H:%M')}")
    report(people)

    if FOCUS:
        print(f"\n{'=' * 62}")
        print("  重点标的季度价格区间")
        print(f"{'=' * 62}")
        for code, name in FOCUS.items():
            cost_estimate(code, name)

    print("\n注: 股东买入价不公开。上表为季度成交区间，"
          "可用于界定「他大概在什么价位区间建仓/加仓」。")
    print("免责: 仅供研究参考，不构成投资建议。")


if __name__ == "__main__":
    main()
