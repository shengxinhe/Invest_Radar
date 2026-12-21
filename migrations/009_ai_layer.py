# -*- coding: utf-8 -*-
"""第四阶段 AI 层：entry_thesis_score 评分缓存表（新库 SCHEMA 已含，旧库补建，幂等）"""
DESCRIPTION = "ai layer: entry_thesis_score cache table for thesis scoring"

upgrade_sql = """
CREATE TABLE IF NOT EXISTS entry_thesis_score (
  user_id     INTEGER NOT NULL DEFAULT 1,
  entry_id    TEXT NOT NULL,
  code        TEXT NOT NULL,
  score       REAL,
  label       TEXT DEFAULT '',
  relevance   REAL DEFAULT 0,
  explain     TEXT DEFAULT '',
  thesis_hash TEXT DEFAULT '',
  updated_at  INTEGER,
  PRIMARY KEY (user_id, entry_id)
);
CREATE INDEX IF NOT EXISTS idx_ets_user_code
  ON entry_thesis_score(user_id, code, score);
"""


def upgrade(c):
    # CREATE IF NOT EXISTS 天然幂等；逐列检查兜底半成品表
    c.executescript(upgrade_sql)
    existing = {r[1] for r in c.execute(
        "PRAGMA table_info(entry_thesis_score)").fetchall()}
    for name, decl in [("label", "TEXT DEFAULT ''"),
                       ("relevance", "REAL DEFAULT 0"),
                       ("explain", "TEXT DEFAULT ''"),
                       ("thesis_hash", "TEXT DEFAULT ''"),
                       ("updated_at", "INTEGER")]:
        if name not in existing:
            c.execute(
                f"ALTER TABLE entry_thesis_score ADD COLUMN {name} {decl}")
