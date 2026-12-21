# -*- coding: utf-8 -*-
"""
扩源第一批隔离测试：临时 DB + mock 网络，离线可重复跑。
用法：python tests/test_sources_batch1.py（或 pytest）
绝不触碰真实 data/radar.db、config.local.py 内容、真实外部接口。
"""
import datetime
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = Path(tempfile.mkdtemp(prefix="radar-batch1-test-"))

from invest_radar import config, fetcher, macro, sources, store, sync  # noqa: E402

config.DATA_DIR = _TMP
config.WATCHLIST = []
config.WECHAT_WEBHOOK = ""
config.FEISHU_WEBHOOK = ""
config.TELEGRAM = ("", "")
config.MACRO_EVENTS = []
config.MACRO_CALENDAR_FILE = ""
store.DB_PATH = _TMP / "test.db"
if getattr(store._local, "conn", None) is not None:
    store._local.conn.close()
    store._local.conn = None
store.init()

PASS = []


def check(name, cond):
    assert cond, f"FAIL: {name}"
    PASS.append(name)
    print(f"  ✓ {name}")


# ---------------------------------------------------------------- SSE e互动解析
SSE_HTML = """
<div class="m_feed_txt">:中国平安(601318) 请问社区金融进展如何？</div>
<div class="m_feed_from">2026年11月23日 12:08 来自 Android</div>
<div class="m_feed_txt">尊敬的投资者，您好！社区金融稳步推进。</div>
<div class="m_feed_from">2026年12月16日 14:10 来自 网站</div>
<div class="m_feed_txt">:中国平安(601318) 互换便利参与情况？</div>
<div class="m_feed_from">2026年11月16日 15:20 来自 网站</div>
<div class="m_feed_txt">尊敬的投资者，您好！已做研究。</div>
<div class="m_feed_from">2026年12月16日 13:59 来自 网站</div>
"""


def test_sse_parse_and_dispatch():
    print("[sse] e互动解析与分流")
    fetcher._SSE_UID_CACHE["601318"] = "1318"
    rows = fetcher.parse_sse_feeds(SSE_HTML, "601318")
    check("问答配对 2 条", len(rows) == 2)
    check("问题去前缀", rows[0]["question"].startswith("请问") or
          rows[1]["question"].startswith("请问"))
    check("回答时间解析", any(r["time"] == "2026-12-16 14:10" for r in rows))
    check("source 标注", all(r["source"] == "上交所e互动" for r in rows))
    check("空 HTML 返回空", fetcher.parse_sse_feeds("", "601318") == [])
    check("暂无回复页返回空",
          fetcher.parse_sse_feeds("<div class='center'>近1个月暂无回复</div>") == [])
    # 分流：沪市走 SSE、深市走巨潮（mock 两边）
    calls = []
    orig_sse, orig_cn = fetcher.get_sse_interactive, fetcher._get_cninfo_interactive
    fetcher.get_sse_interactive = lambda c, page_size=20: calls.append(("sse", c)) or []
    fetcher._get_cninfo_interactive = lambda c, page_size=20: calls.append(("cn", c)) or []
    try:
        fetcher.get_interactive("601318")
        fetcher.get_interactive("000001")
    finally:
        fetcher.get_sse_interactive, fetcher._get_cninfo_interactive = orig_sse, orig_cn
    check("沪市分流 e互动/深市分流巨潮", calls == [("sse", "601318"), ("cn", "000001")])
    check("巨潮路径沪市短路", orig_cn("601318") == [])


# ---------------------------------------------------------------- 东财字段映射
EM_FIXTURES = {
    "RPT_DATA_BLOCKTRADE": [{"TRADE_DATE": "2026-12-11 00:00:00", "DEAL_PRICE": 1542,
                             "PREMIUM_RATIO": -0.02, "DEAL_VOLUME": 6800,
                             "DEAL_AMT": 10485600, "BUYER_NAME": "机构专用",
                             "SELLER_NAME": "某营业部", "CLOSE_PRICE": 1573}],
    "RPT_ORG_SURVEY": [{"NOTICE_DATE": "2026-12-15 00:00:00",
                        "RECEIVE_START_DATE": "2026-12-11 00:00:00",
                        "RECEIVE_END_DATE": "2026-12-14 00:00:00",
                        "RECEIVE_OBJECT": "东方财富", "RECEIVE_WAY_EXPLAIN": "现场调研",
                        "RECEIVE_PLACE": "深圳", "NUM": 12, "CONTENT": "<p>产能情况</p>"}],
    "RPT_SHARE_HOLDER_INCREASE": [{"NOTICE_DATE": "2026-12-30 00:00:00",
                                   "END_DATE": "2026-12-26 00:00:00",
                                   "HOLDER_NAME": "控股股东", "DIRECTION": "减持",
                                   "CHANGE_NUM": 100.5, "CHANGE_RATE": -0.01,
                                   "HOLD_RATIO": 50.0, "TRADE_AVERAGE_PRICE": 10.0,
                                   "START_DATE": "2026-12-01 00:00:00"}],
    "RPT_PUBLIC_OP_NEWPREDICT": [{"NOTICE_DATE": "2026-01-03 00:00:00",
                                  "REPORT_DATE": "2025-12-31 00:00:00",
                                  "PREDICT_FINANCE": "净利润", "PREDICT_FINANCE_CODE": "004",
                                  "PREDICT_TYPE": "预增", "PREDICT_CONTENT": "预计增长50%",
                                  "ADD_AMP_LOWER": 40, "ADD_AMP_UPPER": 60}],
    "RPT_FCI_PERFORMANCEE": [{"NOTICE_DATE": "2026-02-01 00:00:00",
                              "UPDATE_DATE": "2026-02-01 00:00:00",
                              "REPORT_DATE": "2025-12-31 00:00:00",
                              "TOTAL_OPERATE_INCOME": 1e10, "YSTZ": 12.3,
                              "PARENT_NETPROFIT": 1e9, "JLRTBZCL": 20.0,
                              "BASIC_EPS": 1.2, "WEIGHTAVG_ROE": 15.0}],
    "RPT_SHAREBONUS_DET": [{"PLAN_NOTICE_DATE": "2026-11-28 00:00:00",
                            "REPORT_DATE": "2026-09-30 00:00:00",
                            "IMPL_PLAN_PROFILE": "10派256.00元", "ASSIGN_PROGRESS": "实施分配",
                            "PRETAX_BONUS_RMB": 256, "EQUITY_RECORD_DATE": "2026-12-17 00:00:00",
                            "EX_DIVIDEND_DATE": "2026-12-18 00:00:00"}],
    "RPT_MUTUAL_DEAL_HISTORY": [{"TRADE_DATE": "2026-12-21 00:00:00",
                                 "DEAL_AMT": 80210.4, "NET_DEAL_AMT": None,
                                 "QUOTA_BALANCE_TEXT": "额度充足",
                                 "LEAD_STOCKS_NAME": "大众交通", "LS_CHANGE_RATE": 10,
                                 "INDEX_CLOSE_PRICE": 3624.26, "INDEX_CHANGE_RATE": 0.12}],
    "RPT_ECONOMY_CPI": [{"REPORT_DATE": "2026-11-01 00:00:00", "TIME": "2026年11月份",
                         "NATIONAL_SAME": 0.6},
                        {"REPORT_DATE": "2026-10-01 00:00:00", "TIME": "2026年10月份",
                         "NATIONAL_SAME": 0.2}],
    "RPT_ECONOMY_PPI": [{"REPORT_DATE": "2026-11-01 00:00:00", "TIME": "2026年11月份",
                         "BASE_SAME": 5.3}],
    "RPT_ECONOMY_PMI": [{"REPORT_DATE": "2026-11-01 00:00:00", "TIME": "2026年11月份",
                         "MAKE_INDEX": 49.4, "NMAKE_INDEX": 49.7}],
    "RPT_ECONOMY_CURRENCY_SUPPLY": [{"REPORT_DATE": "2026-11-01 00:00:00",
                                     "TIME": "2026年11月份",
                                     "BASIC_CURRENCY_SAME": 7.1, "CURRENCY_SAME": 4.2}],
    "RPT_ECONOMY_RMB_LOAN": [{"REPORT_DATE": "2026-11-01 00:00:00",
                              "TIME": "2026年11月份", "RMB_LOAN": 713}],
}


def _mock_em(report_name, columns="ALL", filter_str="", page_size=50,
             sort_columns="", sort_types="-1"):
    return [dict(r) for r in EM_FIXTURES.get(report_name, [])]


def test_em_mapping():
    print("[em] datacenter 扩展字段映射")
    orig = fetcher.em_datacenter
    fetcher.em_datacenter = _mock_em
    try:
        bt = fetcher.get_block_trade("600519")
        check("大宗交易映射", bt[0]["kind"] == "block_trade" and bt[0]["amount"] == 10485600
              and bt[0]["fingerprint"].startswith("block|2026-12-11"))
        sv = fetcher.get_org_survey("002594")
        check("机构调研映射+去HTML", sv[0]["org"] == "东方财富" and "产能" in sv[0]["content"])
        hc = fetcher.get_holder_change("600519")
        check("增减持映射", hc[0]["direction"] == "减持" and hc[0]["change_wan"] == 100.5)
        ef = fetcher.get_earnings_forecast("600519")
        check("预告+快报合并", {x["kind"] for x in ef} == {"forecast", "express"})
        dv = fetcher.get_dividend("600519")
        check("分红映射", dv[0]["bonus_rmb_10"] == 256 and dv[0]["ex_date"] == "2026-12-18")
        nb = fetcher.get_northbound(3)
        check("北向成交额口径/净额None",
              nb["沪股通"][0]["deal_amt_yi"] == 80210.4
              and nb["沪股通"][0]["net_amt_yi"] is None)
        ml = fetcher.get_macro_latest()
        check("宏观实际值", ml["cpi"]["value"] == 0.6 and ml["cpi"]["prev"] == 0.2
              and ml["pmi"]["value"] == 49.4 and ml["m2"]["value"] == 7.1
              and ml["loan"]["value"] == 713)
    finally:
        fetcher.em_datacenter = orig


def test_hot_rank():
    print("[em] 人气榜")
    class _R:
        def json(self):
            return {"data": [{"sc": "SH601360", "rk": 1, "hisRc": 199},
                             {"sc": "SZ000066", "rk": 2, "hisRc": 131}]}
    orig = fetcher.em_post
    fetcher.em_post = lambda *a, **k: _R()
    try:
        rows = fetcher.get_hot_rank(10)
        check("人气榜映射", rows[0] == {"code": "601360", "market": "SH",
                                        "rank": 1, "his_rank": 199})
        check("个股人气位置", fetcher.get_hot_rank_of("000066")["rank"] == 2)
        check("不在榜返回None", fetcher.get_hot_rank_of("600519") is None)
    finally:
        fetcher.em_post = orig
    fetcher.em_post = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        check("人气榜失败降级空", fetcher.get_hot_rank(10) == [])
    finally:
        fetcher.em_post = orig


# ---------------------------------------------------------------- 海外/商品解析
def test_overseas_parse():
    print("[overseas] 腾讯海外解析")
    us = "~".join(["200", "道琼斯", "DJI", "49574.63"] + ["0"] * 26
                  + ["2026-12-18 16:40:41", "600", "1.23"] + ["0"] * 40)
    fx = "310~美元人民币~USDCNY~6.7050~0~20261221210718~6.7030~6.7050~6.7101~6.7030~6.7050~6.7064~0.0020~0.03"
    rows = fetcher.parse_tencent_overseas(f'v_usDJI="{us}";v_fxUSDCNY="{fx}";')
    check("美股长格式", rows[0]["price"] == 49574.63 and rows[0]["pct"] == 1.23)
    check("汇率短格式", rows[1]["price"] == 6.7050 and rows[1]["pct"] == 0.03)
    check("空返回空", fetcher.parse_tencent_overseas("") == [])


def test_futures_parse():
    print("[futures] 新浪期货解析")
    rows = [{"d": f"2026-12-{i + 1:02d}", "c": str(100 + i)} for i in range(25)]
    res = fetcher.parse_sina_futures(rows)
    check("期货汇总", res["latest"] == 124 and res["bars"] == 25 and res["chg_1d"] > 0)
    check("数据不足返回None", fetcher.parse_sina_futures(rows[:5]) is None)


# ---------------------------------------------------------------- 宏观日历
def test_macro_calendar():
    print("[macro] 公布日历")
    ev = macro.upcoming_events(40, today=datetime.date(2026, 12, 21))
    names = {e["name"] for e in ev}
    check("含PMI/CPI/LPR", {"制造业PMI", "CPI/PPI", "LPR报价"} <= names)
    check("规律推算标注estimated", all(e["estimated"] for e in ev))
    check("按日期排序", [e["date"] for e in ev] == sorted(e["date"] for e in ev))
    config.MACRO_EVENTS = [{"date": "2027-01-09", "name": "CPI/PPI", "note": "精确"}]
    try:
        ev2 = macro.upcoming_events(40, today=datetime.date(2026, 12, 21))
        cpi = [e for e in ev2 if e["name"] == "CPI/PPI" and e["date"].startswith("2027-01")]
        check("配置精确日期覆盖规律", len(cpi) == 1 and cpi[0]["date"] == "2027-01-09"
              and not cpi[0]["estimated"])
    finally:
        config.MACRO_EVENTS = []


# ---------------------------------------------------------------- 事件入库/去重/分级
def test_sync_events():
    print("[sync] 事件入库去重与分级")
    orig = fetcher.em_datacenter
    fetcher.em_datacenter = _mock_em
    try:
        events = (fetcher.get_block_trade("600519") + fetcher.get_holder_change("600519")
                  + fetcher.get_earnings_forecast("600519")
                  + fetcher.get_dividend("600519"))
    finally:
        fetcher.em_datacenter = orig
    new1, _ = sync.sync_events("600519", events)
    new2, _ = sync.sync_events("600519", events)
    check("首次入库", new1 == len(events) == 5)
    check("指纹去重", new2 == 0)
    rows = store.list_entries("600519", "event", days=3650, limit=50)
    levels = {r["title"][:4]: r["level"] for r in rows}
    check("减持标risk", any(r["level"] == "risk" for r in rows))
    check("预增标positive", any(r["level"] == "positive" for r in rows))
    check("空事件不入库", sync.sync_events("600519", []) == (0, 0))


# ---------------------------------------------------------------- 市场上下文降级
def test_market_context_degrade():
    print("[sync] 市场上下文缓存与降级")
    orig = (fetcher.get_northbound, fetcher.get_overseas,
            fetcher.get_commodities, fetcher.get_macro_latest,
            fetcher.get_limit_pools, fetcher.get_xueqiu_hot,
            fetcher.get_flash_backup, fetcher.get_policy_news)
    fetcher.get_northbound = lambda days=5: {"沪股通": [{"date": "2026-12-21",
                                                         "deal_amt_yi": 80000}]}
    fetcher.get_overseas = lambda: [{"symbol": "usDJI", "name": "道琼斯",
                                     "price": 1, "pct": 1.0}]
    fetcher.get_commodities = lambda: {"AU0": {"name": "沪金", "latest": 790}}
    fetcher.get_macro_latest = lambda: {"cpi": {"label": "CPI", "value": 0.6}}
    # 扩源第二批新源一并 mock，测试不打真实接口
    fetcher.get_limit_pools = lambda: {"zt_count": 80, "zb_count": 30,
                                       "dt_count": 10, "zb_rate": 27.3}
    fetcher.get_xueqiu_hot = lambda size=10: [{"title": "热帖", "reply_count": 9}]
    fetcher.get_flash_backup = lambda: ([{"title": "备份快讯", "time": "",
                                          "source": "金十数据"}], {})
    fetcher.get_policy_news = lambda: ([{"title": "政策标题", "time": "",
                                         "source": "国务院",
                                         "fingerprint": "x"}], {})
    try:
        ctx = sync.sync_market_context(force=True)
        check("上下文抓取", ctx["northbound"] and ctx["overseas"]
              and ctx["macro_events"] and ctx["stale_fields"] == [])
        # 全部失败 → 回退旧缓存标 stale，不丢数据
        fetcher.get_northbound = lambda days=5: {}
        fetcher.get_overseas = lambda: []
        fetcher.get_commodities = lambda: {}
        fetcher.get_macro_latest = lambda: {}
        fetcher.get_limit_pools = lambda: {}
        fetcher.get_xueqiu_hot = lambda size=10: []
        fetcher.get_flash_backup = lambda: ([], {"wscn_flash": "empty",
                                                 "jin10_flash": "empty"})
        fetcher.get_policy_news = lambda: ([], {"policy_gov": "empty"})
        ctx2 = sync.sync_market_context(force=True)
        check("全失败回退旧缓存", ctx2["northbound"] and len(ctx2["stale_fields"]) >= 6)
        check("失败状态落库", store.data_status("market:context")["status"] == "failed")
        # 单源失败 → 其余更新、该字段保留旧值
        fetcher.get_overseas = lambda: [{"symbol": "usIXIC", "name": "纳斯达克",
                                         "price": 2, "pct": 2.0}]
        ctx3 = sync.sync_market_context(force=True)
        check("单源失败隔离", ctx3["overseas"][0]["symbol"] == "usIXIC"
              and ctx3["northbound"] and "northbound" in ctx3["stale_fields"])
    finally:
        (fetcher.get_northbound, fetcher.get_overseas,
         fetcher.get_commodities, fetcher.get_macro_latest,
         fetcher.get_limit_pools, fetcher.get_xueqiu_hot,
         fetcher.get_flash_backup, fetcher.get_policy_news) = orig


# ---------------------------------------------------------------- 探针注册
def test_probe_registration():
    print("[sources] 新源探针注册")
    names = sources.registered()
    for n in ("sse_irm", "em_blocktrade", "em_survey", "em_holder_change",
              "em_forecast", "em_dividend", "em_northbound", "em_hot_rank",
              "em_macro", "tencent_overseas", "sina_futures"):
        check(f"探针已注册 {n}", n in names)
    # mock 探针验证健康回写（不打真实接口）
    sources.register("em_blocktrade", "东财大宗交易", lambda: [{"x": 1}], "mock")
    r = sources.probe("em_blocktrade")
    check("探针可用", r["ok"] and r["consecutive_failures"] == 0)
    sources.register("em_blocktrade", "东财大宗交易", lambda: [], "mock")
    r = sources.probe("em_blocktrade")
    check("探针空结果判失败", not r["ok"] and r["consecutive_failures"] == 1)
    sources.record_result("em_blocktrade", True)
    check("正式抓取回写健康", sources.health("em_blocktrade")["consecutive_failures"] == 0)


if __name__ == "__main__":
    test_sse_parse_and_dispatch()
    test_em_mapping()
    test_hot_rank()
    test_overseas_parse()
    test_futures_parse()
    test_macro_calendar()
    test_sync_events()
    test_market_context_degrade()
    test_probe_registration()
    print(f"\n扩源第一批隔离测试全部通过：{len(PASS)} 项")
