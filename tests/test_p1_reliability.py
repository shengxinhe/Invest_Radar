# -*- coding: utf-8 -*-
"""
P1 可靠性闭环隔离测试：临时 DB + mock 网络/webhook，离线可重复跑。
用法：python tests/test_p1_reliability.py   （或 pytest tests/test_p1_reliability.py）
绝不触碰真实 data/radar.db、config.local.py 内容、真实 webhook。
"""
import datetime
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TMP = Path(tempfile.mkdtemp(prefix="radar-p1-test-"))

from invest_radar import calendar as radar_calendar  # noqa: E402
from invest_radar import config, klinefetch, notify, sources, store, sync, watcher  # noqa: E402

# ---- 隔离：临时 DB / 队列文件 / 空关注池 ----
config.DATA_DIR = _TMP
config.WATCHLIST = []
config.WECHAT_WEBHOOK = ""
config.FEISHU_WEBHOOK = ""
config.TELEGRAM = ("", "")
store.DB_PATH = _TMP / "test.db"
if getattr(store._local, "conn", None) is not None:
    store._local.conn.close()
    store._local.conn = None
watcher.QUEUE = _TMP / "alerts_queue.json"
watcher.SEEN = _TMP / "watcher_seen.json"
store.init()

PASS = []


def check(name, cond):
    assert cond, f"FAIL: {name}"
    PASS.append(name)
    print(f"  ✓ {name}")


def reset_notifications():
    c = store.conn()
    c.execute("DELETE FROM notification_log")
    c.commit()


# ---------------------------------------------------------------- 通知分级/去重
def test_notify_classify_enqueue():
    print("[notify] 分级/入队/去重")
    reset_notifications()
    check("P1 关键词", notify.classify("公司停产公告", "neutral") == "p1")
    check("P2 关键词", notify.classify("股份回购进展", "neutral") == "p2")
    check("P3 降噪", notify.classify("证券简称变更", "neutral") == "p3")
    check("risk 兜底 p2", notify.classify("普通公告", "risk") == "p2")

    nid = notify.enqueue("p1", "600001", "停产公告", "e1")
    check("p1 入队 queued", nid and notify.pending_by_level("p1"))
    check("72h 去重", notify.enqueue("p1", "600001", "停产公告", "e1") is None)
    check("标点差异仍去重",
          notify.enqueue("p1", "600001", "停产 公告。", "e2") is None)
    notify.enqueue("p3", "600001", "简称变更", "e3")
    check("p3 不进待投递", notify.pending_by_level("p3") == [])
    check("p3 记 skipped", notify.stats()["p3"]["skipped"] == 1)


# ---------------------------------------------------------------- 投递闭环
def test_deliver_loop():
    print("[notify] 投递闭环 P1立即/P2汇总/P3不发/失败/无渠道/配额")
    reset_notifications()
    notify.enqueue("p1", "600001", "立案调查公告", "a1")
    notify.enqueue("p2", "600002", "回购公告一", "a2")
    notify.enqueue("p2", "600003", "回购公告二", "a3")
    notify.enqueue("p3", "600004", "简称变更", "a4")

    # 无渠道：保持 queued 不报错
    r = notify.deliver_pending()
    check("无渠道安全跳过", r["skipped_no_channel"] == 3 and r["sent"] == 0)
    check("无渠道仍 queued", len(notify.pending_by_level("p1")) == 1)

    # mock notifier：P1 一条、P2 一条汇总
    calls = []
    r = notify.deliver_pending(
        notifier=lambda text, level, items: calls.append((level, text, len(items))) or True)
    check("P1+P2 全部发送", r["sent"] == 3 and r["failed"] == 0)
    check("P1 逐条 P2 汇总", calls[0][0] == "p1" and calls[1][0] == "p2"
          and calls[1][2] == 2 and "回购公告一" in calls[1][1])
    check("发送后无 pending", not notify.pending_by_level("p1")
          and not notify.pending_by_level("p2"))
    check("sent 状态落库", notify.stats()["p1"]["sent"] == 1)

    # 失败：mark_failed
    reset_notifications()
    notify.enqueue("p1", "600001", "违约公告", "b1")
    r = notify.deliver_pending(notifier=lambda *a: False)
    check("失败计数", r["failed"] == 1)
    check("失败状态落库", notify.stats()["p1"]["failed"] == 1)

    def boom(*a):
        raise RuntimeError("webhook down")
    reset_notifications()
    notify.enqueue("p1", "600001", "冻结公告", "b2")
    r = notify.deliver_pending(notifier=boom)
    check("异常也标 failed 不崩", r["failed"] == 1)

    # 配额：今日已发送达上限后保持 queued
    reset_notifications()
    for i in range(3):
        nid = notify.enqueue("p1", f"60001{i}", f"停产公告{i}", f"c{i}")
        notify.mark_sent(nid)
    notify.enqueue("p1", "600099", "停产公告超限", "c9")
    r = notify.deliver_pending(notifier=lambda *a: True, limit_p1=3)
    check("配额超限不发送", r["sent"] == 0 and r["quota_blocked"] == 1)
    check("超限保持 queued", len(notify.pending_by_level("p1")) == 1)


def test_webhook_payloads():
    print("[notify] webhook 载荷（mock http_post）")
    sent = []

    class Resp:
        status_code = 200

    def fake_post(url, json=None, timeout=None):
        sent.append((url, json))
        return Resp()

    chans = [{"type": "wechat", "url": "https://example.invalid/wx"},
             {"type": "feishu", "url": "https://example.invalid/fs"},
             {"type": "telegram", "token": "T", "chat_id": "42"}]
    res = notify.send_text("测试", channels=chans, http_post=fake_post)
    check("三渠道都成功", all(r["ok"] for r in res) and len(sent) == 3)
    check("企微载荷", sent[0][1] == {"msgtype": "text", "text": {"content": "测试"}})
    check("飞书载荷", sent[1][1]["msg_type"] == "text")
    check("Telegram 载荷", sent[2][1]["chat_id"] == "42")
    check("无渠道返回空", notify.send_text("x", channels=[]) == [])


# ---------------------------------------------------------------- 交易日历
def test_calendar():
    print("[calendar] 节假日/周末/交易时段")
    check("2026-01-01 元旦休市", not radar_calendar.is_trading_day("2026-01-01"))
    check("2026-02-16 春节休市", not radar_calendar.is_trading_day("2026-02-16"))
    check("2026-10-01 国庆休市", not radar_calendar.is_trading_day("2026-10-01"))
    check("2026-12-21 周一开市", radar_calendar.is_trading_day("2026-12-21"))
    check("2026-12-19 周六休市", not radar_calendar.is_trading_day("2026-12-19"))
    check("盘中", radar_calendar.is_trading_time(
        datetime.datetime(2026, 12, 21, 10, 0)))
    check("午休非交易", not radar_calendar.is_trading_time(
        datetime.datetime(2026, 12, 21, 12, 0)))
    check("节假日盘中也非交易", not radar_calendar.is_trading_time(
        datetime.datetime(2026, 10, 1, 10, 0)))
    st = radar_calendar.market_state(datetime.datetime(2026, 10, 1, 10, 0))
    check("market_state 标注节假日", st["reason"] == "节假日休市")


# ---------------------------------------------------------------- 探针框架
def test_sources_probe():
    print("[sources] 探针框架（mock 源）")
    sources.register("mock_ok", "Mock可用", lambda: [1, 2, 3], "无限制")
    sources.register("mock_empty", "Mock空", lambda: [])
    sources.register("mock_err", "Mock异常",
                     lambda: (_ for _ in ()).throw(RuntimeError("down")))
    r = sources.probe("mock_ok")
    check("可用源 ok+延迟+last_ok", r["ok"] and r["latency_ms"] >= 0
          and r["last_ok_at"] > 0 and r["rate_limit"] == "无限制")
    check("空结果不可用", not sources.probe("mock_empty")["ok"])
    r = sources.probe("mock_err")
    check("异常不可用且记错误", not r["ok"] and "down" in r["error"]
          and r["consecutive_failures"] >= 1)
    sources.record_result("mock_err", True)
    check("record_result 恢复健康",
          sources.health("mock_err")["consecutive_failures"] == 0)
    check("未注册返回 None", sources.probe("nope_xyz") is None)


# ---------------------------------------------------------------- 降级
def test_degradation():
    print("[degrade] mark_failed 保留旧数据/K线回退/空结果不覆盖/行情时间")
    # fetch_log：成功后失败，fetched_at 不变、状态 failed
    store.mark_fetched("notice:600001", source="cninfo_notice")
    ts0 = store.last_fetched("notice:600001")
    assert ts0 > 0
    store.mark_failed("notice:600001", "timeout", source="cninfo_notice")
    check("失败不覆盖 fetched_at", store.last_fetched("notice:600001") == ts0)
    st = store.data_status("notice:600001")
    check("状态标 failed", st["status"] == "failed" and "timeout" in st["error"])

    # sync_news 空结果不 mark_fetched
    store.mark_fetched("news:600001", source="sina_news")
    ts0 = store.last_fetched("news:600001")
    time.sleep(1.05)
    sync.sync_news("600001", [])
    check("空新闻不覆盖 fetched_at", store.last_fetched("news:600001") == ts0)

    # K线：先缓存，再上游异常/空 → 回退旧缓存
    bars = [{"ts": 1700000000000 + i * 86400000, "o": 10, "c": 10.5,
             "h": 11, "l": 9.5, "volume": 100, "amount": 1000}
            for i in range(5)]
    store.save_kline("600001", "day", bars)
    store.mark_fetched("kline:600001:day")
    ts0 = store.last_fetched("kline:600001:day")

    orig = klinefetch._tencent_kline
    try:
        klinefetch._tencent_kline = lambda *a: (_ for _ in ()).throw(
            RuntimeError("upstream down"))
        r = klinefetch.get_kline_bars("600001", "day", force=True)
        check("K线异常回退旧缓存", r["from_cache"] and r["stale"]
              and len(r["bars"]) == 5)
        check("K线失败不覆盖 fetched_at",
              store.last_fetched("kline:600001:day") == ts0)
        check("K线状态 failed",
              store.data_status("kline:600001:day")["status"] == "failed")

        klinefetch._tencent_kline = lambda *a: []
        r = klinefetch.get_kline_bars("600001", "day", force=True)
        check("K线空结果回退旧缓存", r["from_cache"] and len(r["bars"]) == 5)

        klinefetch._tencent_kline = lambda *a: (_ for _ in ()).throw(
            RuntimeError("down"))
        r = klinefetch.get_kline_bars("600999", "day", force=True)
        check("无缓存时明确错误非异常", r["bars"] == [] and r["error"])
    finally:
        klinefetch._tencent_kline = orig

    # quote 用行情时间落库
    qt = (datetime.datetime.now() - datetime.timedelta(minutes=30))
    store.save_quote({"code": "600001", "price": 10.0, "pct": 1.0,
                      "time": qt.strftime("%Y-%m-%d %H:%M:%S")})
    q = store.latest_quote("600001")
    check("quote ts=行情时间", abs(q["ts"] - int(qt.timestamp())) <= 2)
    fr = store.quote_freshness("600001")
    check("新鲜度按行情时间算", fr["status"] in ("delayed", "stale"))


# ---------------------------------------------------------------- 接口
def test_endpoints():
    print("[api] /api/system/probe 与 /api/watcher/queue（mock 源）")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from server.routers import system

    # 只留 mock 源，探针不打真实网络
    saved_reg, saved_state = dict(sources._registry), dict(sources._state)
    sources._registry.clear()
    sources._state.clear()
    sources._defaults_loaded = True
    sources.register("mock_ok", "Mock可用", lambda: [1], "无限制")
    try:
        watcher._save_json(watcher.QUEUE, [{
            "id": "x1", "code": "600001", "name": "测试", "type": "notice",
            "title": "停产公告", "url": "", "level": "risk",
            "priority": "p1", "keywords": [], "published": "",
            "first_seen": int(time.time())}])
        app = FastAPI()
        app.include_router(system.router)
        with TestClient(app) as tc:
            r = tc.get("/api/system/probe").json()
            check("probe 接口 200 ok", r["ok"])
            srcs = r["data"]["sources"]
            check("probe 含源状态", len(srcs) == 1 and srcs[0]["ok"]
                  and "last_ok_at" in srcs[0] and "rate_limit" in srcs[0])
            check("probe 含市场状态", "is_trading_day" in r["data"]["market"])
            q = tc.get("/api/watcher/queue").json()
            check("queue 返回真实队列", q["ok"] and len(q["data"]) == 1
                  and q["data"][0]["id"] == "x1")
    finally:
        sources._registry.clear()
        sources._registry.update(saved_reg)
        sources._state.clear()
        sources._state.update(saved_state)


if __name__ == "__main__":
    test_notify_classify_enqueue()
    test_deliver_loop()
    test_webhook_payloads()
    test_calendar()
    test_sources_probe()
    test_degradation()
    test_endpoints()
    print(f"\nP1 隔离测试全部通过：{len(PASS)} 项")
