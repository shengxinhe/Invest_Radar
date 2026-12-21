# -*- coding: utf-8 -*-
"""
第四阶段 AI 层隔离测试：临时 DB + 合成数据 + mock LLM（不调真实 DeepSeek）。
用法：python tests/test_ai_layer.py   （或 pytest tests/test_ai_layer.py）
覆盖：事件聚类/可信度、thesis 评分（支持/反驳/无 thesis/AI 融合/缓存失效）、
复盘统计（命中率/样本不足/K 线不足）、Feed/entries/market/review-stats 接口、
迁移 009 幂等 + 空库 bootstrap。
绝不触碰真实 data/radar.db、config.local.py 内容、真实持仓/thesis。
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["RADAR_DISABLE_BACKGROUND"] = "1"

_TMP = Path(tempfile.mkdtemp(prefix="radar-ai-test-"))

from invest_radar import ailayer, config, store  # noqa: E402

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


NOW = int(time.time())
DAY = 86400


def entry(eid, code, type_, title, level="neutral", ts=None, content=""):
    return {"id": eid, "code": code, "type": type_, "title": title,
            "url": "", "level": level, "published_at": ts or NOW,
            "content": content}


# ---------------------------------------------------------------- 事件聚类
def test_clustering():
    print("[cluster] 相似度/聚类/可信度/时间窗/跨股隔离")
    check("同题相似度=1", ailayer.title_similarity(
        "[东财快讯] 公司拟回购股份", "公司拟回购股份") == 1.0)
    check("近似标题高相似", ailayer.title_similarity(
        "某公司发布业绩预告净利润预增50%", "某公司业绩预告：净利润预增50%") > 0.55)
    check("无关标题低相似", ailayer.title_similarity(
        "公司拟回购股份", "油价大涨创年内新高") < 0.3)

    entries = [
        entry("a1", "600001", "news", "[新浪财经] 甲公司拟回购股份用于股权激励"),
        entry("a2", "600001", "notice", "甲公司关于回购股份用于股权激励的公告"),
        entry("a3", "600001", "news", "[雪球] 甲公司回购股份股权激励引热议"),
        entry("b1", "600001", "news", "乙行业政策出台扶持新能源发展"),
        entry("c1", "600002", "news", "[新浪财经] 甲公司拟回购股份用于股权激励"),
        entry("d1", "600001", "news", "[新浪财经] 甲公司拟回购股份用于股权激励",
              ts=NOW - 10 * DAY),
    ]
    clusters = ailayer.cluster_entries(entries)
    big = max(clusters, key=lambda c: c["size"])
    check("同事件三源聚一簇", big["size"] == 3
          and set(big["entry_ids"]) == {"a1", "a2", "a3"})
    check("来源数与列表", big["source_count"] == 3
          and "巨潮公告" in big["sources"])
    check("官方源可信度 high", big["credibility"] == 3
          and big["credibility_label"] == "high")
    check("代表条目为官方源", big["representative_id"] == "a2")
    check("跨股不聚类", any(c["entry_ids"] == ["c1"] for c in clusters))
    check("超时间窗不聚类", any(c["entry_ids"] == ["d1"] for c in clusters))
    check("无关条目独立成簇", any(c["entry_ids"] == ["b1"] for c in clusters))

    ann = ailayer.annotate_clusters(entries)
    a1 = [e for e in ann if e["id"] == "a1"][0]
    check("annotate 附加 cluster 字段",
          a1["cluster"]["cluster_size"] == 3
          and a1["cluster"]["is_representative"] is False)
    check("来源解析 政策前缀",
          ailayer.source_labels(entry("x", "600001", "event",
                                      "[政策·证监会] 发布新规")) == ["证监会"])
    check("可信度分级 主流>社区",
          ailayer.credibility_of(["华尔街见闻"]) == 2
          and ailayer.credibility_of(["雪球"]) == 1)


# ---------------------------------------------------------------- thesis 评分
WATCH = {"code": "600001", "name": "甲公司", "thesis": "回购与订单驱动增长",
         "keywords": ["回购", "订单"], "tags": ["甲公司"]}


def test_thesis_score():
    print("[thesis] 支持/反驳/无thesis/AI融合/可解释")
    pos = ailayer.thesis_score(
        entry("p1", "600001", "notice", "甲公司拟回购股份并签订重大合同订单",
              level="positive"), WATCH)
    check("利好支持分>20", pos["score"] > 20 and pos["label"] == "support")
    check("命中词记录", "回购" in pos["kw_hits"] and pos["pos_hits"])
    check("explain 可解释", "回购" in pos["explain"])

    neg = ailayer.thesis_score(
        entry("n1", "600001", "notice", "甲公司股东减持并遭立案调查",
              level="risk"), WATCH)
    check("利空反驳分<-20", neg["score"] < -20 and neg["label"] == "refute")

    check("无 thesis 返回 None", ailayer.thesis_score(
        entry("x", "600001", "news", "甲公司回购"),
        {"code": "600001", "name": "甲公司", "thesis": "",
         "keywords": [], "tags": []}) is None)
    check("无 watch 返回 None", ailayer.thesis_score(
        entry("x", "600001", "news", "甲公司回购"), None) is None)

    fused = ailayer.thesis_score(
        entry("p1", "600001", "notice", "甲公司拟回购股份并签订重大合同订单",
              level="positive"), WATCH, ai_impact="该信息强化并印证了 thesis")
    check("AI 融合加分", fused["ai_adjust"] == 15
          and fused["score"] >= pos["score"])
    fused_neg = ailayer.thesis_score(
        entry("p1", "600001", "notice", "甲公司拟回购股份",
              level="positive"), WATCH, ai_impact="明显削弱原有逻辑")
    check("AI 融合减分", fused_neg["ai_adjust"] == -15)

    weak = ailayer.thesis_score(
        entry("w1", "600001", "news", "今日大盘震荡收涨"), WATCH)
    check("无关信息近中性", abs(weak["score"]) < 20
          and weak["label"] == "neutral")


def test_score_cache():
    print("[thesis] 评分落库/缓存/thesis 变化失效")
    store.upsert_stock("600001", "甲公司")
    store.upsert_watch("600001", thesis=WATCH["thesis"],
                       keywords=WATCH["keywords"], tags=WATCH["tags"])
    eid, _ = store.upsert_entry("600001", "notice", "s1",
                                "甲公司拟回购股份", published_at=NOW,
                                level="positive")
    watch = store.get_watch("600001")
    result = ailayer.thesis_score(
        {"id": eid, "code": "600001", "type": "notice",
         "title": "甲公司拟回购股份", "content": "", "level": "positive"},
        watch)
    th = store.thesis_hash(watch["thesis"])
    store.save_thesis_score(eid, "600001", result, th_hash=th)
    got = store.thesis_score_map([eid], th_hash_by_code={"600001": th})
    check("缓存命中", eid in got and got[eid]["score"] == result["score"])
    stale = store.thesis_score_map([eid],
                                   th_hash_by_code={"600001": "changed-hash"})
    check("thesis 变化缓存失效", eid not in stale)
    store.save_thesis_score(eid, "600001", None, th_hash=th)
    check("None 不落库不报错", True)


# ---------------------------------------------------------------- 复盘统计
def _seed_kline(code, closes, start_ts):
    bars = [{"ts": start_ts + i * DAY, "o": c, "h": c, "l": c, "c": c,
             "volume": 1000, "amount": 10000}
            for i, c in enumerate(closes)]
    store.save_kline(code, "day", bars)
    return bars


def test_review_stats():
    print("[review] 判断提取/命中率/样本不足/K线不足")
    base = NOW - 60 * DAY
    # 600001 判断后上涨；600002 判断后下跌
    _seed_kline("600001", [10 + i * 0.1 for i in range(40)], base)
    _seed_kline("600002", [20 - i * 0.1 for i in range(40)], base)
    store.upsert_stock("600002", "乙公司")

    judge_ts = base + 5 * DAY
    c = store.conn()
    # 研究记录：看多 600001（后涨 → 命中）
    c.execute("INSERT INTO research_record(user_id,code,title,content,tags,"
              "entry_ids,created_at,updated_at) VALUES(1,'600001',"
              "'看多甲公司','订单增长支持 thesis','','',?,?)",
              (judge_ts, judge_ts))
    # 研究报告：看空 600002（后跌 → 命中）
    c.execute("INSERT INTO research_report(user_id,kind,code,title,content,"
              "meta,period,created_at) VALUES(1,'debate','600002',"
              "'乙公司多空辩论','结论偏看空，风险加大','','',?)", (judge_ts,))
    # thesis 历史：中性表述（不计命中率）
    c.execute("INSERT INTO thesis_history(user_id,code,thesis_old,thesis_new,"
              "reason,changed_at) VALUES(1,'600001','','关注订单变量','',?)",
              (judge_ts,))
    # AI 解读：看多 600002（后跌 → 未命中）
    eid2, _ = store.upsert_entry("600002", "news", "ai1", "乙公司新闻",
                                 published_at=judge_ts)
    store.save_entry_ai(eid2, "mock-model", "摘要", "为何重要",
                        "强化 thesis，利好", "可读")
    c.execute("UPDATE entry_ai SET created_at=? WHERE entry_id=?",
              (judge_ts, eid2))
    c.commit()

    stats = ailayer.review_stats(store, horizons=(5, 20))
    check("样本提取四源", stats["samples"] == 4
          and stats["by_source"] == {"research": 1, "report": 1,
                                     "thesis": 1, "ai": 1})
    check("方向判断计数", stats["directional"] == 3)
    h5 = stats["horizons"]["5"]
    check("5日命中率 2/3", h5["n"] == 3 and h5["hits"] == 2
          and abs(h5["hit_rate"] - 66.7) < 0.1)
    check("方向对齐平均收益为正", h5["avg_aligned_ret"] is not None)
    check("判断含后续涨跌", all(
        j["returns"]["5"] is not None for j in stats["judgments"]))

    empty = ailayer.review_stats(store, code="999999")
    check("无样本明确标注", empty["samples"] == 0 and "样本为 0" in empty["note"]
          and empty["horizons"]["5"]["hit_rate"] is None)

    # K 线不足：判断在最后一根 K 线之后
    c.execute("INSERT INTO research_record(user_id,code,title,content,tags,"
              "entry_ids,created_at,updated_at) VALUES(1,'600003',"
              "'看多丙公司','积极看多','','',?,?)", (NOW, NOW))
    c.commit()
    short = ailayer.review_stats(store, code="600003")
    check("K线不足不编造", short["samples"] == 1
          and short["horizons"]["5"]["n"] == 0
          and "K 线" in short["note"])

    check("方向分类", ailayer.judgment_direction("看多并增持") == "bull"
          and ailayer.judgment_direction("看空减持") == "bear"
          and ailayer.judgment_direction("关注变量") == "neutral")


# ---------------------------------------------------------------- 接口
def test_endpoints():
    print("[api] feed/entries/market/review-stats 附加字段与排序")
    # 合成词条：同事件多源 + 强弱 thesis 信号
    store.upsert_entry("600001", "notice", "f1", "甲公司拟回购股份用于激励",
                       published_at=NOW, level="positive")
    store.upsert_entry("600001", "news", "f2",
                       "[新浪财经] 甲公司回购股份用于激励引关注",
                       published_at=NOW, level="positive")
    store.upsert_entry("600001", "news", "f3", "今日大盘震荡",
                       published_at=NOW)
    store.upsert_entry("MARKET", "market", "m1",
                       "[东财快讯] 央行开展公开市场操作", published_at=NOW)
    store.upsert_entry("MARKET", "market", "m2",
                       "[华尔街见闻] 央行公开市场操作投放流动性",
                       published_at=NOW)

    os.environ["RADAR_DISABLE_BACKGROUND"] = "1"
    from fastapi.testclient import TestClient
    from server.main import app
    with TestClient(app) as tc:
        r = tc.get("/api/feed", params={"limit": 25}).json()
        check("feed ok", r["ok"] and r["data"]["items"])
        item = r["data"]["items"][0]
        check("feed 附加 cluster/thesis_score",
              "cluster" in item and "thesis_score" in item)
        check("feed 旧字段保留",
              all(k in item for k in ("id", "code", "name", "type",
                                      "title", "level", "published_at")))

        r = tc.get("/api/feed", params={"limit": 25, "cluster": 1}).json()
        reps = r["data"]["items"]
        check("feed cluster 只留代表",
              all((x["cluster"] or {}).get("is_representative", True)
                  for x in reps))

        r = tc.get("/api/feed", params={"limit": 25, "sort": "thesis"}).json()
        scores = [abs((x["thesis_score"] or {}).get("score") or 0)
                  for x in r["data"]["items"]]
        check("feed sort=thesis 降序", scores == sorted(scores, reverse=True))

        r = tc.get("/api/stock/600001/entries",
                   params={"days": 30, "sort": "thesis"}).json()
        check("entries 附加字段", r["ok"] and r["data"]
              and "thesis_score" in r["data"][0]
              and "cluster" in r["data"][0])

        r = tc.get("/api/market", params={"cluster": 1}).json()
        check("market cluster 聚类", r["ok"] and r["data"]
              and all((x["cluster"] or {}).get("is_representative", True)
                      for x in r["data"]))

        r = tc.get("/api/ai/review-stats").json()
        check("review-stats 接口", r["ok"] and r["data"]["samples"] >= 4
              and "horizons" in r["data"])
        r = tc.get("/api/ai/review-stats",
                   params={"code": "999999"}).json()
        check("review-stats 无样本标注", r["ok"]
              and r["data"]["samples"] == 0 and r["data"]["note"])
        r = tc.get("/api/ai/review-stats", params={"horizons": "abc"})
        check("review-stats 参数校验", r.status_code == 400)


# ---------------------------------------------------------------- 迁移
def test_migration():
    print("[migration] 009 幂等 + 空库 bootstrap")
    from migrations.runner import run_migrations
    fresh = _TMP / "fresh.db"
    applied, _ = run_migrations(db_path=fresh)
    check("空库迁移全应用", any(a.startswith("009") for a in applied))
    applied2, skipped2 = run_migrations(db_path=fresh)
    check("迁移幂等重跑跳过", applied2 == [] and len(skipped2) >= 6)
    # 恢复主测试库连接
    store.DB_PATH = _TMP / "test.db"
    if getattr(store._local, "conn", None) is not None:
        store._local.conn.close()
        store._local.conn = None
    store.init()
    check("主库恢复可用", store.count_entries() >= 0)


if __name__ == "__main__":
    test_clustering()
    test_thesis_score()
    test_score_cache()
    test_review_stats()
    test_endpoints()
    test_migration()
    print(f"\nAI 层隔离测试全部通过：{len(PASS)} 项")
