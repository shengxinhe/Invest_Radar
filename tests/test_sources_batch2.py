# -*- coding: utf-8 -*-
"""
扩源第二批隔离测试：临时 DB + mock 网络，离线可重复跑。
用法：python tests/test_sources_batch2.py（或 pytest）
绝不触碰真实 data/radar.db、config.local.py 内容、真实外部接口。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = Path(tempfile.mkdtemp(prefix="radar-batch2-test-"))

from invest_radar import config, fetcher, sources, store, sync  # noqa: E402

config.DATA_DIR = _TMP
config.WATCHLIST = []
config.WECHAT_WEBHOOK = ""
config.FEISHU_WEBHOOK = ""
config.TELEGRAM = ("", "")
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


# ---------------------------------------------------------------- 快讯解析/去重
def test_flash_parse_dedupe():
    print("[flash] 华尔街见闻/金十解析与跨源去重")
    wscn = fetcher.parse_wscn_lives({"data": {"items": [
        {"id": 1, "display_time": 1797858968, "title": "",
         "content_text": "国家能源局就电力法修订草案征求意见。",
         "uri": "https://wallstreetcn.com/livenews/1"},
        {"id": 2, "display_time": 1797858900, "title": "某公司发布业绩预告",
         "content_text": "某公司发布业绩预告，净利润同比增长。",
         "uri": "https://wallstreetcn.com/livenews/2"},
        {"id": 3, "display_time": 0, "title": "", "content_text": ""},
    ]}})
    check("wscn 解析 2 条（空条目过滤）", len(wscn) == 2)
    check("wscn 无标题用正文", wscn[0]["title"].startswith("国家能源局"))
    check("wscn 来源标注", all(x["source"] == "华尔街见闻" for x in wscn))

    jin10 = fetcher.parse_jin10_flash({"data": [
        {"id": "a1", "time": "2026-12-21 21:15:36", "important": 1,
         "data": {"content": "国家能源局就电力法修订草案征求意见"}},
        {"id": "a2", "time": "2026-12-21 21:15:06", "important": 0,
         "data": {"content": "", "lock": True, "vip_title": "PLUS专享"}},
        {"id": "a3", "time": "2026-12-21 21:14:00", "important": 0,
         "data": {"content": "金十独家快讯一条"}},
    ]})
    check("jin10 锁定条目过滤", len(jin10) == 2)
    check("jin10 来源标注", all(x["source"] == "金十数据" for x in jin10))

    merged = fetcher.dedupe_flash(wscn + jin10)
    check("跨源同题去重", len(merged) == 3)
    dup = [x for x in merged if x["title"].startswith("国家能源局")][0]
    check("去重合并来源标注",
          set(dup["sources"]) == {"华尔街见闻", "金十数据"})
    check("指纹忽略标点差异",
          fetcher.title_fingerprint("【快讯】某公司发布业绩预告。")
          == fetcher.title_fingerprint("某公司发布业绩预告"))


def test_flash_backup_isolation_and_feed():
    print("[flash] 冗余源隔离 + 入 Feed 去重")
    orig = fetcher.get_wscn_flash, fetcher.get_jin10_flash
    fetcher.get_wscn_flash = lambda limit=30: [
        {"title": "备份快讯甲", "time": "2026-12-21 21:00:00",
         "summary": "", "source": "华尔街见闻", "url": "https://x/1",
         "fingerprint": fetcher.title_fingerprint("备份快讯甲")}]
    fetcher.get_jin10_flash = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        items, errors = fetcher.get_flash_backup()
        check("单源失败隔离", len(items) == 1 and "jin10_flash" in errors)
        new = sync.sync_flash_backup()
        check("备份快讯入 Feed", new == 1)
        rows = store.list_entries("MARKET", "market", days=3650, limit=50)
        check("Feed 标题标注来源",
              any(r["title"].startswith("[华尔街见闻]") for r in rows))
        new2, _ = sync.sync_market([{
            "title": "备份快讯甲", "time": "2026-12-21 21:01:00",
            "summary": "", "source": "东财快讯", "url": "https://y/1"}])
        check("与东财同题跨源去重", new2 == 0)
        check("健康回写（失败源）",
              sources.health("jin10_flash")["consecutive_failures"] >= 1)
        check("健康回写（成功源）",
              sources.health("wscn_flash")["consecutive_failures"] == 0)
    finally:
        fetcher.get_wscn_flash, fetcher.get_jin10_flash = orig


# ---------------------------------------------------------------- 涨停梯队
def test_limit_pools():
    print("[pool] 涨停/炸板/跌停池解析与梯队统计")
    payload = {"data": {"tc": 3, "qdate": 20261221, "pool": [
        {"c": "002045", "n": "国光电器", "zdp": 10.0, "lbc": 4, "zbc": 0,
         "amount": 1e8, "fund": 2e7, "hybk": "消费电子", "fbt": 92500},
        {"c": "000573", "n": "粤宏远Ａ", "zdp": 10.1, "lbc": 3, "zbc": 1,
         "amount": 5e7, "fund": 1e8, "hybk": "房地产", "fbt": 92500},
        {"c": "600001", "n": "首板股", "zdp": 10.0, "lbc": 1, "zbc": 0,
         "amount": 3e7, "fund": 5e6, "hybk": "银行", "fbt": 93000},
    ]}}
    parsed = fetcher.parse_em_pool(payload)
    check("股池解析", parsed["tc"] == 3 and len(parsed["pool"]) == 3
          and parsed["pool"][0]["lbc"] == 4)

    orig = fetcher.em_get

    class _R:
        def __init__(self, tc, pool):
            self._j = {"data": {"tc": tc, "qdate": 20261221, "pool": pool}}

        def json(self):
            return self._j

    def fake_em_get(url, **kw):
        assert kw["params"]["date"] == "20261221"
        if "ZTPool" in url:
            return _R(86, payload["data"]["pool"])
        if "ZBPool" in url:
            return _R(31, [])
        return _R(10, [])

    fetcher.em_get = fake_em_get
    try:
        lp = fetcher.get_limit_pools(date="2026-12-21")
    finally:
        fetcher.em_get = orig
    check("涨停/炸板/跌停计数",
          (lp["zt_count"], lp["zb_count"], lp["dt_count"]) == (86, 31, 10))
    check("炸板率计算", lp["zb_rate"] == round(31 / 117 * 100, 1))
    check("最高连板与梯队", lp["max_lbc"] == 4
          and lp["ladder"] == {"4": 1, "3": 1})
    check("龙头列表", lp["top_ladder"][0]["name"] == "国光电器")


# ---------------------------------------------------------------- 讨论热度
def test_sentiment_parse():
    print("[sentiment] 雪球热帖/股吧热帖解析")
    xq = fetcher.parse_xueqiu_hot({"items": [
        {"original_status": {"id": 11, "user_id": 22, "title": "",
                             "text": "聊聊明年行情 <b>怎么看</b>",
                             "created_at": 1797823706000,
                             "reply_count": 11, "like_count": 5,
                             "retweet_count": 1}},
        {"original_status": {"id": 12, "user_id": 23, "title": "有标题的帖子",
                             "text": "正文", "created_at": 1797823706000,
                             "reply_count": 3, "like_count": 1,
                             "retweet_count": 0}},
        {"original_status": None},
    ]})
    check("雪球解析 2 条", len(xq) == 2)
    check("雪球只取标题与热度", xq[0]["reply_count"] == 11
          and "怎么看" in xq[0]["title"] and "<b>" not in xq[0]["title"])

    guba_html = ("<html><body><script>var article_list=" + json.dumps({"re": [
        {"post_id": 1, "post_title": "热帖一", "stockbar_code": "600519",
         "post_click_count": 100, "post_comment_count": 50,
         "post_publish_time": "2026-12-21 19:12:00"},
        {"post_id": 2, "post_title": "热帖二", "stockbar_code": "600519",
         "post_click_count": 5000, "post_comment_count": 1,
         "post_publish_time": "2026-12-21 18:00:00"},
        {"post_id": 3, "post_title": "", "stockbar_code": "600519",
         "post_click_count": 9, "post_comment_count": 9,
         "post_publish_time": "2026-12-21 17:00:00"},
    ]}, ensure_ascii=False) + ";</script></body></html>")
    gb = fetcher.parse_guba_list(guba_html)
    check("股吧解析 2 条（空标题过滤）", len(gb) == 2)
    check("股吧按热度排序", gb[0]["title"] == "热帖二"
          and gb[0]["click_count"] == 5000)
    check("股吧无数据返回空", fetcher.parse_guba_list("<html></html>") == [])


# ---------------------------------------------------------------- 政策源
CSRC_HTML = """
<li class="li-height"><a href="/csrc/c100028/c7678684/content.shtml" target="_blank">中国证监会召开专家企业家座谈会</a>
<span class="time">12-18</span></li>
<li class="li-height"><a href="/csrc/c100028/c7678684/content.shtml" target="_blank">中国证监会召开专家企业家座谈会</a>
<span class="time">12-18</span></li>
<li class="li-height"><a href="/csrc/c100028/c7678394/content.shtml" target="_blank">证监会严肃查处重大违法案件</a>
<span class="time">12-17</span></li>
"""
SSE_HTML = """
<dd><span>2026-12-16</span>
<a href="/aboutus/mediacenter/hotandd/c/c_20261216_10841002.shtml" title="上交所传达学习中央经济工作会议精神" target="_blank">上交所传达学习中央经济工作会议精神</a></dd>
"""
SZSE_HTML = """
<script>var curHref = './t20261221_624485.html'; var curTitle ='深交所上市公司全球行走进人工智能产业链';</script>
<div class="title"><a href="' + curHref + '">x</a></div><span class="time">2026-12-21</span>
"""


def test_policy_parse_and_match():
    print("[policy] 四政策源解析 + 关键词命中入 Feed")
    gov = fetcher.parse_gov_policy([
        {"TITLE": "国务院关于某规划的批复", "URL": "https://www.gov.cn/x",
         "DOCRELPUBTIME": "2026-12-15"},
        {"TITLE": "", "URL": "", "DOCRELPUBTIME": ""}])
    check("国务院解析", len(gov) == 1 and gov[0]["source"] == "国务院")
    csrc = fetcher.parse_csrc_news(CSRC_HTML)
    check("证监会解析去重", len(csrc) == 2
          and csrc[0]["url"].startswith("http://www.csrc.gov.cn/csrc/"))
    sse = fetcher.parse_sse_news(SSE_HTML)
    check("上交所解析", len(sse) == 1 and sse[0]["time"].startswith("2026-12-16"))
    szse = fetcher.parse_szse_news(SZSE_HTML)
    check("深交所解析", len(szse) == 1 and "人工智能" in szse[0]["title"])

    store.upsert_stock("600519", "贵州茅台", industry="白酒")
    store.upsert_watch("600519", keywords=["白酒", "消费税"])
    items = [
        {"title": "白酒消费税政策调整征求意见", "time": "2026-12-21 09:00:00",
         "url": "https://www.gov.cn/a", "source": "国务院",
         "fingerprint": fetcher.title_fingerprint("白酒消费税政策调整征求意见")},
        {"title": "与关注池无关的政策", "time": "2026-12-21 09:00:00",
         "url": "https://www.gov.cn/b", "source": "国务院",
         "fingerprint": fetcher.title_fingerprint("与关注池无关的政策")},
    ]
    _items, matched = sync.sync_policy(items)
    check("政策命中入 Feed 1 条", matched == 1)
    rows = store.list_entries("600519", "event", days=3650, limit=50)
    hit = [r for r in rows if r["title"].startswith("[政策·国务院]")]
    check("政策条目标注来源与关键词", len(hit) == 1
          and "白酒" in hit[0]["content"])
    _items, matched2 = sync.sync_policy(items)
    check("政策重复同步去重", matched2 == 0)


def test_policy_isolation():
    print("[policy] 逐源隔离")
    orig = fetcher._POLICY_SOURCES
    fetcher._POLICY_SOURCES = (
        ("policy_gov", lambda limit=15: [{"title": "政策甲", "time": "",
                                          "url": "", "source": "国务院",
                                          "fingerprint": "fp1"}]),
        ("policy_csrc", lambda limit=15: (_ for _ in ()).throw(
            RuntimeError("timeout"))),
    )
    try:
        items, errors = fetcher.get_policy_news()
    finally:
        fetcher._POLICY_SOURCES = orig
    check("单源失败不影响其余", len(items) == 1
          and "policy_csrc" in errors)


# ---------------------------------------------------------------- 市场上下文降级
def test_context_batch2_degrade():
    print("[sync] 市场上下文含梯队/热度，失败保留旧值")
    orig = (fetcher.get_northbound, fetcher.get_overseas,
            fetcher.get_commodities, fetcher.get_macro_latest,
            fetcher.get_limit_pools, fetcher.get_xueqiu_hot,
            fetcher.get_flash_backup, fetcher.get_policy_news)
    fetcher.get_northbound = lambda days=5: {"沪股通": [{"deal_amt_yi": 1}]}
    fetcher.get_overseas = lambda: [{"symbol": "usDJI", "price": 1}]
    fetcher.get_commodities = lambda: {"AU0": {"name": "沪金", "latest": 1}}
    fetcher.get_macro_latest = lambda: {"cpi": {"label": "CPI", "value": 0.6}}
    fetcher.get_limit_pools = lambda: {"zt_count": 86, "zb_rate": 26.5,
                                       "max_lbc": 4}
    fetcher.get_xueqiu_hot = lambda size=10: [{"title": "热帖",
                                               "reply_count": 9}]
    fetcher.get_flash_backup = lambda: ([{"title": "备份快讯二", "time": "",
                                          "source": "金十数据"}], {})
    fetcher.get_policy_news = lambda: ([{"title": "政策乙", "time": "",
                                         "source": "证监会",
                                         "fingerprint": "fp2"}], {})
    try:
        ctx = sync.sync_market_context(force=True)
        check("上下文含涨停梯队", ctx["limit_pools"]["zt_count"] == 86)
        check("上下文含雪球热度", ctx["xueqiu_hot"][0]["title"] == "热帖")
        check("上下文含政策列表", ctx["policy"][0]["source"] == "证监会")
        check("无 stale 字段", ctx["stale_fields"] == [])
        fetcher.get_limit_pools = lambda: {}
        fetcher.get_xueqiu_hot = lambda size=10: (_ for _ in ()).throw(
            RuntimeError("xq down"))
        ctx2 = sync.sync_market_context(force=True)
        check("失败保留旧梯队值", ctx2["limit_pools"]["zt_count"] == 86
              and "limit_pools" in ctx2["stale_fields"])
        check("失败保留旧热度值", ctx2["xueqiu_hot"]
              and "xueqiu_hot" in ctx2["stale_fields"])
    finally:
        (fetcher.get_northbound, fetcher.get_overseas,
         fetcher.get_commodities, fetcher.get_macro_latest,
         fetcher.get_limit_pools, fetcher.get_xueqiu_hot,
         fetcher.get_flash_backup, fetcher.get_policy_news) = orig


# ---------------------------------------------------------------- 探针注册
def test_probe_registration():
    print("[sources] 第二批探针注册")
    names = sources.registered()
    for n in ("wscn_flash", "jin10_flash", "em_limit_pool", "xueqiu_hot",
              "em_guba", "policy_gov", "policy_csrc", "policy_sse",
              "policy_szse"):
        check(f"探针已注册 {n}", n in names)
    sources.register("wscn_flash", "华尔街见闻快讯", lambda: [{"x": 1}], "mock")
    r = sources.probe("wscn_flash")
    check("探针可用", r["ok"] and r["consecutive_failures"] == 0)
    sources.register("wscn_flash", "华尔街见闻快讯", lambda: [], "mock")
    r = sources.probe("wscn_flash")
    check("探针空结果判失败", not r["ok"] and r["consecutive_failures"] == 1)


if __name__ == "__main__":
    test_flash_parse_dedupe()
    test_flash_backup_isolation_and_feed()
    test_limit_pools()
    test_sentiment_parse()
    test_policy_parse_and_match()
    test_policy_isolation()
    test_context_batch2_degrade()
    test_probe_registration()
    print(f"\n扩源第二批隔离测试全部通过：{len(PASS)} 项")
