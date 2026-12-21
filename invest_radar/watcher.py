# -*- coding: utf-8 -*-
"""
M4 · 风险守望者（统一监控版）

两条工作线:
  1) watch_tick()      —— 关注池公告轮询，风险/利好词条写入 data/alerts_queue.json
  2) monitor_stock()   —— 参数化单标的深度监控（价格关口/均线/商品指标/关键词/持仓纪律）
                            规则与状态均落盘在 data/ 下，代码中不含任何具体标的或持仓。

输出: data/alerts_queue.json
  [{"id","code","name","type","title","url","level","priority","keywords","published","first_seen"}]

CLI:
  python -m invest_radar.watcher                 # 公告轮询（原行为）
  python -m invest_radar.watcher --brief         # 晨报数据
  python -m invest_radar.watcher --monitor       # 自选列表全部深度监控
  python -m invest_radar.watcher --code 600xxx   # 指定标的深度监控
  python -m invest_radar.watcher --code A,B --rules my_rules.json --quiet
  python -m invest_radar.watcher --reset [--code A]
"""
import io
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from . import ailayer, config, fetcher, sources, store, sync
from . import notify
from .analyzer import score_notices

QUEUE = config.DATA_DIR / "alerts_queue.json"
SEEN = config.DATA_DIR / "watcher_seen.json"

DEFAULT_RULES = {
    "name": "",
    "price_levels": [],
    "big_drop_pct": -3.0,
    "big_rise_pct": 3.0,
    "near_limit_pct": 9.5,
    "low_1y_alert": True,
    "ma_lines": ["MA5", "MA20"],
    "keywords": [],
    "risk_words": [],
    "entry_types": ["notice", "news", "qa", "report"],
    "news_days": 7,
    "max_news_lines": 15,
    "max_keyword_lines": 8,
    "commodity": None,
    "fulltext": None,
    "position": None,
}

# ---------------------------------------------------------------- json helpers

def _load_json(p, default):
    try:
        data = json.loads(Path(p).read_text(encoding="utf-8"))
        if isinstance(default, dict) and not isinstance(data, dict):
            return dict(default)
        return data
    except Exception:
        return dict(default) if isinstance(default, dict) else default


def _save_json(p, obj, indent=1):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")


# ---------------------------------------------------------------- 规则与状态

def _rules_path(code):
    return config.DATA_DIR / f"monitor_{code}_rules.json"


def _state_path(code):
    return config.DATA_DIR / f"monitor_{code}_state.json"


def default_rules():
    return json.loads(json.dumps(DEFAULT_RULES))


def _merge_rules(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = {**out[k], **v}
        elif v is not None:
            out[k] = v
    return out


def load_rules(code=None, path=None, **overrides):
    """默认规则 → data/monitor_<code>_rules.json → 指定 --rules 文件 → 显式覆盖。"""
    rules = default_rules()
    sources = [s for s in (_rules_path(code) if code else None, Path(path) if path else None) if s and s.exists()]
    for src in sources:
        data = _load_json(src, {})
        if isinstance(data, dict):
            rules = _merge_rules(rules, data)
    rules = _merge_rules(rules, overrides)
    if code and not rules.get("name"):
        rules["name"] = _watch_name(code)
    return rules


def _load_state(path, default=None):
    return _load_json(path, dict(default or {}))


def _save_state(path, st):
    try:
        st["seen_ids"] = (st.get("seen_ids") or [])[-300:]
        _save_json(path, st, indent=None)
    except Exception:
        pass


def reset_state(code=None):
    """清空监控状态；code 为空则清空所有 monitor_*_state.json。返回清空文件数。"""
    if code:
        targets = [_state_path(code)]
    else:
        targets = list(config.DATA_DIR.glob("monitor_*_state.json"))
    n = 0
    for p in targets:
        try:
            if Path(p).exists():
                Path(p).unlink()
                n += 1
        except Exception:
            pass
    return n


def _watch_name(code):
    try:
        for w in store.list_watch():
            if w.get("code") == code:
                return w.get("name") or code
    except Exception:
        pass
    return code


# ---------------------------------------------------------------- 通用监控片段

def _ma_snapshot(code, periods=(5, 10, 20, 60), lookback=250):
    """日线均线与区间高低点；pandas 仅在函数内部延迟导入。"""
    out = {}
    try:
        k = fetcher.get_kline(code)
    except Exception:
        return out
    if not hasattr(k, "iloc") or len(k) < 5:
        return out

    closes = None
    try:
        import pandas as pd  # 延迟导入
        closes = pd.to_numeric(k["close"], errors="coerce").dropna()
    except Exception:
        try:
            closes = k["close"].astype(float).dropna()
        except Exception:
            return out
    if closes is None or not len(closes):
        return out

    for n in periods:
        if len(closes) >= n:
            out[f"MA{n}"] = float(closes.tail(n).mean())
    seg = closes.tail(lookback) if len(closes) >= lookback else closes
    out["low_1y"] = float(seg.min())
    out["high_1y"] = float(seg.max())
    return out


def _price_section(code, rules, st):
    """价格异动：关口穿越、单日异动、涨跌停、均线穿越、创新低、持仓纪律。"""
    out = {"lines": [], "alert": False, "price": None, "pct": None}
    try:
        q = fetcher.get_quote(code) or {}
    except Exception:
        return out
    try:
        price = float(q.get("price") or 0)
    except Exception:
        return out
    if not price:
        return out
    try:
        pct = float(q["pct"]) if q.get("pct") is not None else None
    except Exception:
        pct = None
    out["price"], out["pct"] = price, pct

    mas = _ma_snapshot(code)
    low_1y = mas.get("low_1y")
    high_1y = mas.get("high_1y")
    if low_1y:
        low_1y = min(low_1y, price)
    if high_1y:
        high_1y = max(high_1y, price)

    last_price = st.get("last_price") or st.get("last_stock_price")
    last_low = st.get("last_low_1y")

    # 持仓纪律（可选）
    pos = rules.get("position") or {}
    cost, shares, stop = pos.get("cost"), pos.get("shares"), pos.get("stop")
    if cost and shares:
        try:
            mv = price * float(shares)
            cost_amt = float(cost) * float(shares)
            pnl = mv - cost_amt
            out["lines"].append(
                f"持仓 {shares}股 成本{float(cost):.2f} → 市值{mv:,.0f}元 "
                f"浮动 {pnl:+,.0f}元（{pnl / cost_amt * 100:+.2f}%）")
        except Exception:
            pass
    if stop:
        try:
            stop = float(stop)
            if price <= stop:
                out["lines"].append(f"🚨 已跌破止损 {stop:.2f}（距 {(price / stop - 1) * 100:+.2f}%）")
                out["alert"] = True
            else:
                out["lines"].append(f"止损 {stop:.2f} 安全（距 {(price / stop - 1) * 100:+.2f}%）")
        except Exception:
            pass

    # ① 创一年新低
    if rules.get("low_1y_alert") and low_1y and last_low and price < float(last_low) \
            and price < float(last_price or 1e18):
        out["lines"].append(f"🆘 创一年新低：{price}（前低 {float(last_low):.2f}）")
        out["alert"] = True

    # ② 关键价位（支撑/压力 + 穿越）
    levels = []
    for x in (rules.get("price_levels") or []):
        try:
            levels.append(float(x))
        except Exception:
            pass
    levels = sorted(set(levels))
    if levels:
        below = [x for x in levels if x < price]
        above = [x for x in levels if x > price]
        if below:
            nxt = max(below)
            out["lines"].append(f"下方最近支撑 {nxt:.2f}（{(price / nxt - 1) * 100:+.1f}%）")
        if above:
            nxt = min(above)
            out["lines"].append(f"上方最近压力 {nxt:.2f}（{(price / nxt - 1) * 100:+.1f}%）")
        if last_price:
            for lv in levels:
                if float(last_price) > lv >= price:
                    out["lines"].append(f"⚠️ 跌破关口 {lv:.2f}（现价 {price}）")
                    out["alert"] = True
                elif float(last_price) < lv <= price:
                    out["lines"].append(f"✅ 收复关口 {lv:.2f}（现价 {price}）")
                    out["alert"] = True

    # ③ 单日异动 / 涨跌停
    if pct is not None:
        if pct <= float(rules.get("big_drop_pct", -3.0)):
            out["lines"].append(f"🔴 单日大跌 {pct:+.2f}%（现价 {price}）")
            out["alert"] = True
        elif pct >= float(rules.get("big_rise_pct", 3.0)):
            out["lines"].append(f"🟢 单日大涨 {pct:+.2f}%（现价 {price}）")
            out["alert"] = True
        nl = rules.get("near_limit_pct")
        if nl and abs(pct) >= float(nl):
            out["lines"].append(f"🚨 接近涨跌停 {pct:+.2f}%")
            out["alert"] = True

    # ④ 均线穿越
    for key in (rules.get("ma_lines") or []):
        ma = mas.get(key)
        if not (ma and last_price):
            continue
        if float(last_price) < ma <= price:
            tail = " —— 趋势可能转折" if key in ("MA20", "MA60") else ""
            out["lines"].append(f"📈 站上 {key} {ma:.2f}{tail}")
            out["alert"] = True
        elif float(last_price) > ma >= price:
            out["lines"].append(f"📉 跌破 {key} {ma:.2f}")
            out["alert"] = True

    # 常规状态行
    base = f"现价 {price}"
    if pct is not None:
        base += f"（{pct:+.2f}%）"
    ma_txt = " / ".join(f"{k} {mas[k]:.2f}" for k in ("MA5", "MA10", "MA20", "MA60") if k in mas)
    if ma_txt:
        base += "  " + ma_txt
    if low_1y:
        base += f"  一年低点 {low_1y:.2f}"
    if high_1y:
        base += f"  一年高点 {high_1y:.2f}"
    out["lines"].insert(0, base)
    out["lines"].append("")

    st["last_price"] = price
    st["last_stock_price"] = price
    if low_1y:
        st["last_low_1y"] = min(low_1y, float(last_low)) if last_low else low_1y
    return out


def _commodity_section(rules, st):
    """期货/大宗商品指标监控（由 rules['commodity'] 配置驱动）。"""
    out = {"lines": [], "alert": False}
    cfg = rules.get("commodity")
    if not cfg:
        return out
    fn = getattr(fetcher, str(cfg.get("fn", "")), None)
    if not callable(fn):
        return out
    try:
        data = fn(int(cfg.get("days", 30)))
    except Exception:
        return out
    if not data or data.get("latest") is None:
        return out

    latest = float(data["latest"])
    key = cfg.get("state_key") or "last_commodity"
    label = cfg.get("label") or "商品"
    unit = cfg.get("unit") or ""
    thresh = float(cfg.get("delta_pct", 0.5))
    last = st.get(key)

    d1 = data.get("chg_1d")
    if d1 is not None:
        arrow = "📈" if d1 > 0 else ("📉" if d1 < 0 else "➖")
        out["lines"].append(f"{arrow} {label} {latest:,.2f} {unit}（今日 {float(d1):+.2f}%）")

    if last:
        try:
            delta = (latest / float(last) - 1) * 100
            if abs(delta) >= 0.3:
                out["lines"].append(f"   较上次检查（{float(last):,.2f}）{delta:+.2f}%")
            if abs(delta) >= thresh:
                out["alert"] = True
        except Exception:
            pass

    ma_key = cfg.get("ma_key") or "ma20"
    ma = data.get(ma_key)
    if ma:
        ma = float(ma)
        pos = "站上" if latest > ma else "低于"
        out["lines"].append(f"   {pos} {ma_key.upper()} {ma:,.2f}")
        if latest > ma and last and float(last) <= ma:
            out["alert"] = True
            out["lines"].append(f"   ⚠️ 首次站上 {ma_key.upper()}，趋势可能转折")

    st[key] = latest
    st[key + "_date"] = data.get("date")
    return out


def _entry_section(code, rules, st):
    """全量资讯去重监控：新词条全收，关键词/风险词命中单独高亮。"""
    out = {"lines": [], "hit_lines": [], "items": [], "ids": [],
           "alert": False, "risk": False}
    days = int(rules.get("news_days", 7))
    cutoff = time.time() - days * 86400
    types = tuple(rules.get("entry_types") or ("notice", "news", "qa", "report"))
    tmap = {"notice": "公告", "news": "新闻", "qa": "互动", "report": "研报"}
    try:
        rows = store.conn().execute(
            "SELECT id, type, title, level, published_at, url FROM entry "
            "WHERE code=? AND published_at > ? ORDER BY published_at ASC",
            (code, cutoff)).fetchall()
    except Exception:
        return out

    seen = set(st.get("seen_ids") or [])
    kws = [k for k in (rules.get("keywords") or []) if k]
    risks = [k for k in (rules.get("risk_words") or []) if k]
    max_kw = int(rules.get("max_keyword_lines", 8))

    for r in rows:
        try:
            if r["id"] in seen or r["type"] not in types:
                continue
            title = r["title"] or ""
            try:
                d = datetime.fromtimestamp(float(r["published_at"])).strftime("%m-%d")
            except Exception:
                d = "--"
            hit = [k for k in kws if k in title]
            rk = [k for k in risks if k in title]
            tag = {"risk": "⚠️", "positive": "✅"}.get(r["level"], "·")
            flag = "🚨 " if rk else ("🔑 " if hit else tag + " ")
            out["items"].append({
                "id": r["id"], "type": r["type"], "title": title,
                "level": r["level"], "date": d, "url": r["url"],
            })
            out["lines"].append(
                f"{flag}[{d}] {tmap.get(r['type'], r['type'])}：{title[:60]}")
            out["ids"].append(r["id"])
            if (hit or rk) and len(out["hit_lines"]) < max_kw:
                words = "/".join(rk or hit)
                out["hit_lines"].append(f"{flag.strip()} [{d}] {title[:70]}（{words}）")
                out["alert"] = True
                if rk:
                    out["risk"] = True
        except Exception:
            continue
    return out


def _fulltext_section(rules, st):
    """公告全文关键词检索（行业变量），未配置则跳过。"""
    out = {"lines": [], "alert": False}
    cfg = rules.get("fulltext")
    if not cfg:
        return out
    try:
        from .websearch import cninfo_fulltext_search  # 延迟导入
    except Exception:
        return out

    seen = set(st.get("seen_ids") or [])
    days = int(cfg.get("days", 14))
    limit = int(cfg.get("limit", 3))
    max_lines = int(cfg.get("max_lines", 3))

    for kw in (cfg.get("keywords") or []):
        try:
            rows = cninfo_fulltext_search(kw, days=days, limit=limit) or []
        except Exception:
            continue
        for r in rows:
            title = (r.get("title") or "").strip()
            if not title:
                continue
            key = f"kw:{title[:40]}"
            if key in seen:
                continue
            if len(out["lines"]) < max_lines:
                out["lines"].append(
                    f"🔧 [{r.get('date', '')}] {title[:60]}（{r.get('sec_name', '')}）")
                out["alert"] = True
            seen.add(key)
            st.setdefault("seen_ids", []).append(key)
    return out


# ---------------------------------------------------------------- 单标的深度监控

def monitor_stock(code, rules=None, update_state=True, quiet=True):
    """
    单个标的的参数化监控。返回
    {code, name, has_update, price_alert, commodity_alert, keyword_alert,
     risk_alert, price, pct, lines, items, at, ts}
    """
    store.init()
    rules = rules if rules is not None else load_rules(code)
    path = _state_path(code)
    st = _load_state(path, {})

    px = _price_section(code, rules, st)
    cm = _commodity_section(rules, st)
    ent = _entry_section(code, rules, st)
    ft = _fulltext_section(rules, st)

    lines = []
    lines.extend(px.get("lines") or [])
    if cm.get("lines"):
        lines.extend(cm["lines"])
        lines.append("")
    if ent.get("hit_lines"):
        lines.append("【关键词命中】")
        lines.extend(ent["hit_lines"])
        lines.append("")
    if ent.get("lines"):
        lines.append("【新消息】")
        cap = int(rules.get("max_news_lines", 15))
        lines.extend(ent["lines"][:cap])
        if len(ent["lines"]) > cap:
            lines.append(f"…另有 {len(ent['lines']) - cap} 条")
    if ft.get("lines"):
        lines.append("")
        lines.append("【行业/全文检索】")
        lines.extend(ft["lines"])

    has_update = bool(ent.get("items") or ft.get("lines")
                      or cm.get("alert") or px.get("alert"))

    st["seen_ids"] = (st.get("seen_ids") or []) + list(ent.get("ids") or [])
    st["last_run"] = int(time.time())
    if update_state:
        _save_state(path, st)

    return {
        "code": code,
        "name": rules.get("name") or _watch_name(code),
        "has_update": has_update,
        "price_alert": bool(px.get("alert")),
        "commodity_alert": bool(cm.get("alert")),
        "keyword_alert": bool(ent.get("alert")),
        "risk_alert": bool(ent.get("risk")),
        "price": px.get("price"),
        "pct": px.get("pct"),
        "lines": lines,
        "items": ent.get("items") or [],
        "at": datetime.now().strftime("%H:%M"),
        "ts": int(time.time()),
    }


def check(code, rules=None, update_state=True):
    """monitor_*.py 时代 check() 的入口别名。"""
    return monitor_stock(code, rules=rules, update_state=update_state, quiet=True)


def _print_report(r):
    tag = "有更新" if r.get("has_update") else "无更新"
    print(f"[{r.get('at', '')}] {r.get('name', '')} {r.get('code', '')} 监控：{tag}")
    if r.get("risk_alert"):
        print("  🚨 风险关键词命中！")
    elif r.get("keyword_alert"):
        print("  🔑 关键词命中")
    if r.get("price_alert"):
        print("  价格预警！")
    if r.get("commodity_alert"):
        print("  商品指标异动！")
    for line in r.get("lines") or []:
        print("  " + line)


def monitor_tick(codes=None, rules=None, rules_path=None, quiet=False):
    """批量执行深度监控；codes 为空时取 store.list_watch() 自选列表。"""
    store.init()
    if not codes:
        try:
            codes = [w["code"] for w in store.list_watch()]
        except Exception:
            codes = []
    reports, updated = [], []
    for code in codes:
        try:
            merged = load_rules(code, path=rules_path, **(rules or {}))
            r = monitor_stock(code, rules=merged)
        except Exception as e:
            r = {"code": code, "name": code, "has_update": False,
                 "lines": [f"! {str(e)[:80]}"],
                 "at": datetime.now().strftime("%H:%M")}
        reports.append(r)
        if r.get("has_update"):
            updated.append(code)
        if not quiet:
            _print_report(r)
    return {"ts": int(time.time()), "codes": codes, "updated": updated, "reports": reports}


# ---------------------------------------------------------------- 公告轮询（原接口）

def watch_tick(quiet=False, full_sync=False):
    """
    一轮检查。返回 dict 摘要。
    full_sync=True 时同时拉新闻/研报/互动（慢）；默认只查公告（快）。
    """
    store.init()
    now = int(datetime.now().timestamp())
    seen = _load_json(SEEN, {})          # {entry_id: first_seen_ts}
    queue = _load_json(QUEUE, [])

    queued_ids = {a["id"] for a in queue}
    report = {"checked": 0, "new": 0, "alerts": [], "errors": [], "ts": now}
    watch_list = store.list_watch()
    seen_changed = False

    for w in watch_list:
        code = w["code"]
        try:
            notices = fetcher.get_notices(code)
        except Exception as e:
            report["errors"].append(f"{code}: {str(e)[:60]}")
            # 降级：保留旧公告数据，只标 failed，不覆盖 fetched_at
            store.mark_failed(f"notice:{code}", e, source="cninfo_notice")
            sources.record_result("cninfo_notice", False, e)
            continue
        report["checked"] += len(notices)
        scored = score_notices(notices)

        for n in scored:
            eid = store.make_entry_id(code, "notice", n.get("url") or n["title"])
            was_seen = eid in seen          # 关键：入队判断必须用"本轮之前"的 seen
            if not was_seen:
                seen[eid] = now
                seen_changed = True
            # 风险/利好 且 从未见过的才入队（seen/queue 双重防重）
            if n["level"] in ("high", "good") and not was_seen and eid not in queued_ids:
                prio = notify.classify(n["title"], n["level"])
                if notify.enqueue(prio, code, n["title"], eid) is None:
                    continue  # 72h 内已通知过，去重
                queue.append({
                    "id": eid,
                    "code": code,
                    "name": w["name"],
                    "type": "notice",
                    "title": n["title"],
                    "url": n.get("url", ""),
                    "level": "risk" if n["level"] == "high" else "positive",
                    "priority": prio,          # p1/p2/p3
                    "keywords": n.get("risk") or n.get("good") or [],
                    "published": n.get("date", ""),
                    "first_seen": now,
                })
                queued_ids.add(eid)
                if prio in ("p1", "p2"):
                    report["new"] += 1
                    tag = "🚨" if prio == "p1" else "📌"
                    report["alerts"].append(
                        f"{tag}[{prio.upper()}] [{w['name']}] {n['title'][:40]}")

        # 入库（去重靠 entry 表主键）
        sync.sync_notices(code, notices, w)

    # 只保留 7 天内的已见记录，防膨胀
    cutoff = now - 7 * 86400
    seen = {k: v for k, v in seen.items() if v > cutoff}
    # 队列保留 3 天
    queue = [a for a in queue if a.get("first_seen", 0) > now - 3 * 86400]

    if seen_changed:
        _save_json(SEEN, seen)
    _save_json(QUEUE, queue)

    # 投递闭环：P1 立即 / P2 汇总；无渠道配置时保持 queued 不报错
    try:
        report["delivery"] = notify.deliver_pending()
    except Exception as e:
        report["delivery"] = {"sent": 0, "failed": 0, "error": str(e)[:120]}

    if not quiet:
        print(f"检查 {len(watch_list)} 只 | 公告 {report['checked']} 条 | "
              f"新告警 {report['new']} 条")
        for a in report["alerts"]:
            print("  " + a)
        for e in report["errors"]:
            print("  ! " + e)
    return report


def make_daily_brief():
    """晨报数据：关注池快照 + 最近24h词条统计"""
    store.init()
    items = store.list_watch()
    out = {"ts": int(datetime.now().timestamp()), "stocks": []}
    now = int(datetime.now().timestamp())

    for w in items:
        q = store.latest_quote(w["code"])
        s = {"code": w["code"], "name": w["name"], "thesis": w["thesis"],
             "price": q["price"] if q else None,
             "pct": q["pct"] if q else None,
             "pe": q["pe"] if q else None, "pb": q["pb"] if q else None}
        # 24h 内词条（第四阶段：附 thesis 评分，按 |score| 降序，晨报优先看强信号）
        for t, label in (("notice", "公告"), ("news", "新闻"),
                         ("qa", "互动"), ("report", "研报"), ("event", "事件")):
            rows = store.list_entries(w["code"], t, days=1, limit=50)
            items = []
            for r in rows:
                ts = ailayer.thesis_score(r, w)
                items.append({"title": r["title"], "level": r["level"],
                              "id": r["id"], "thesis_score": ts})
            items.sort(key=lambda x: -abs((x.get("thesis_score") or {})
                                          .get("score") or 0))
            s[label] = items
        out["stocks"].append(s)
    # 市场上下文（扩源第一批）：失败隔离，缺失明确标注 stale_fields
    try:
        from . import sync as _sync
        out["market"] = _sync.sync_market_context()
    except Exception as e:
        out["market"] = {"stale_fields": ["all"], "error": str(e)[:120]}
    return out


# ---------------------------------------------------------------- 队列与调度

def get_queue(limit=100):
    """真实告警队列（/api/watcher/queue 用）：文件队列 + 待投递通知状态。"""
    queue = _load_json(QUEUE, [])
    if not isinstance(queue, list):
        queue = []
    queue = sorted(queue, key=lambda a: a.get("first_seen", 0), reverse=True)
    return queue[:limit]


def queue_status():
    return {"queue": get_queue(), "notify": notify.stats(),
            "channels": [c["type"] for c in notify.channels_from_config()]}


async def scheduler_loop(interval=None):
    """
    常驻调度（FastAPI lifespan 后台任务）：周期 watch_tick（含投递）。
    间隔默认 config.WATCHER_INTERVAL_SEC（900s 保守值）；单轮失败不退出。
    """
    import asyncio
    interval = int(interval or getattr(config, "WATCHER_INTERVAL_SEC", 900) or 900)
    interval = max(60, interval)
    while True:
        try:
            await asyncio.to_thread(watch_tick, quiet=True)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(interval)


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    import argparse

    if sys.platform == "win32":
        try:
            sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="风险守望者 · 公告轮询 + 参数化标的监控")
    parser.add_argument("--brief", action="store_true", help="生成晨报数据")
    parser.add_argument("--monitor", action="store_true",
                        help="对标的执行深度监控（价格/商品/关键词）")
    parser.add_argument("--code", action="append", default=[],
                        help="标的代码，可重复或逗号分隔；默认取自选列表")
    parser.add_argument("--rules", default=None,
                        help="规则 JSON 文件路径（默认 data/monitor_<code>_rules.json）")
    parser.add_argument("--reset", action="store_true", help="清空监控状态")
    parser.add_argument("--quiet", action="store_true", help="静默模式")
    parser.add_argument("--full-sync", action="store_true",
                        help="公告轮询时同时同步新闻/研报/互动（慢）")
    args = parser.parse_args()

    codes = []
    for item in args.code or []:
        for x in str(item).replace("，", ",").split(","):
            x = x.strip()
            if x:
                codes.append(x)

    if args.brief:
        print(json.dumps(make_daily_brief(), ensure_ascii=False, indent=1)[:2000])
    elif args.reset:
        n = reset_state(codes[0] if codes else None)
        print(f"已清空 {n} 个监控状态文件")
    elif args.monitor or codes:
        monitor_tick(codes or None, rules_path=args.rules, quiet=args.quiet)
    else:
        watch_tick(quiet=args.quiet, full_sync=args.full_sync)