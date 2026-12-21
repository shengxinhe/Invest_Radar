# -*- coding: utf-8 -*-
"""
Feed 分页隔离测试（合成版）：临时 DB + 80 条合成词条，离线可重复。
原 tests/test_feed_pagination.py 依赖真实 DB，仅供本机验收；
本文件是其隔离等价版，进 CI。断言：全量翻页无重复/不遗漏、
同时间戳正确切页、risk/positive 筛选、非法游标容错。
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["RADAR_DISABLE_BACKGROUND"] = "1"

_TMP = Path(tempfile.mkdtemp(prefix="radar-feed-test-"))

from invest_radar import config, store  # noqa: E402

config.DATA_DIR = _TMP
config.WATCHLIST = []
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


def seed():
    now = int(time.time())
    store.upsert_stock("600001", "甲公司")
    store.upsert_stock("600002", "乙公司")
    items = []
    levels = ["risk", "positive", "neutral"]
    types = ["notice", "news", "qa", "report", "event"]
    for i in range(80):
        # 每 10 条共享同一时间戳，验证同时间戳切页
        ts = now - (i // 10) * 3600
        items.append({
            "code": "600001" if i % 2 == 0 else "600002",
            "type": types[i % len(types)],
            "source_id": f"syn-{i}",
            "title": f"合成词条 {i}",
            "url": "",
            "published_at": ts,
            "content": "",
            "level": levels[i % len(levels)],
        })
    # MARKET 条目不应出现在 Feed
    items.append({"code": "MARKET", "type": "market", "source_id": "syn-m",
                  "title": "市场快讯", "url": "", "published_at": now,
                  "content": "", "level": "neutral"})
    store.bulk_upsert_entries(items)


def crawl(tc, flt=None, page=25):
    ids, pages, cursor = [], 0, ""
    while True:
        params = {"limit": page}
        if cursor:
            params["cursor"] = cursor
        if flt:
            params["filter"] = flt
        r = tc.get("/api/feed", params=params).json()
        assert r["ok"], r
        d = r["data"]
        pages += 1
        ids.extend(x["id"] for x in d["items"])
        cursor = d.get("next_cursor")
        if not cursor or not d["items"]:
            break
        if pages > 100:
            raise AssertionError("分页疑似死循环")
    return ids, pages


def main():
    seed()
    from fastapi.testclient import TestClient
    from server.main import app
    with TestClient(app) as tc:
        ids, pages = crawl(tc)
        check("全量翻页无重复", len(ids) == len(set(ids)))
        total = store.conn().execute(
            "SELECT COUNT(*) n FROM entry WHERE code!='MARKET'"
        ).fetchone()["n"]
        check("覆盖完整不遗漏", len(ids) == total == 80)
        check("MARKET 不进 Feed", len(ids) == 80)

        ids_small, _ = crawl(tc, page=7)
        check("小页同时间戳切页一致", set(ids_small) == set(ids)
              and len(ids_small) == len(ids))

        risk_ids, _ = crawl(tc, flt="risk", page=10)
        risk_total = store.conn().execute(
            "SELECT COUNT(*) n FROM entry WHERE code!='MARKET' "
            "AND level='risk'").fetchone()["n"]
        check("risk 筛选完整", len(risk_ids) == risk_total
              and len(risk_ids) == len(set(risk_ids)))

        pos_ids, _ = crawl(tc, flt="positive", page=10)
        pos_total = store.conn().execute(
            "SELECT COUNT(*) n FROM entry WHERE code!='MARKET' "
            "AND level='positive'").fetchone()["n"]
        check("positive 筛选完整", len(pos_ids) == pos_total)

        r = tc.get("/api/feed", params={"cursor": "not-a-cursor"}).json()
        check("非法游标容错", r["ok"] and r["data"]["items"])
    print(f"\nFeed 分页隔离测试全部通过：{len(PASS)} 项")


if __name__ == "__main__":
    main()
