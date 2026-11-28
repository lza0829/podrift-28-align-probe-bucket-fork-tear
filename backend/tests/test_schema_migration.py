"""旧库迁移夹具：老版 schema（无 last_event_id / 无审计流水表 / 含假齐绿旁路键）
启动 init_schema 后必须平滑升级，且不丢既有桶数据。
"""
from __future__ import annotations

import sqlite3

from app.db import connect, init_schema


def _build_legacy_db(path):
    c = sqlite3.connect(path)
    c.executescript(
        """
        CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE events(
          id INTEGER PRIMARY KEY, kind TEXT, ref TEXT, detail TEXT, at TEXT);
        CREATE TABLE probe_gap_bucket(
          id INTEGER PRIMARY KEY CHECK(id=1),
          gap_count INTEGER NOT NULL,
          bucket_version INTEGER NOT NULL DEFAULT 0,
          refreshed_at TEXT,
          refreshed_by TEXT
        );
        INSERT INTO probe_gap_bucket VALUES(1, 3, 2, NULL, '手改');
        INSERT INTO settings VALUES('veil_ok_pbucket28','1');
        INSERT INTO settings VALUES('mask_ok_pbucket28','1');
        """
    )
    c.commit()
    c.close()


def test_legacy_schema_migrates_without_data_loss(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy.db"
    _build_legacy_db(db_file)
    monkeypatch.setenv("PODRIFT_DB", str(db_file))

    conn = connect()
    try:
        init_schema(conn)  # 不应因旧表缺列而报错
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(probe_gap_bucket)")}
        assert "last_event_id" in cols
        journal = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='probe_gap_bucket_journal'"
        ).fetchone()
        assert journal is not None
        # 旧假齐绿旁路键被清
        leftover = conn.execute(
            "SELECT COUNT(*) AS c FROM settings WHERE key LIKE '%pbucket28%'"
        ).fetchone()["c"]
        assert leftover == 0
        # 既有桶数据原样保留
        row = conn.execute("SELECT gap_count, bucket_version FROM probe_gap_bucket WHERE id=1").fetchone()
        assert row["gap_count"] == 3 and row["bucket_version"] == 2
    finally:
        conn.close()
