from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import db_path


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    # 手动管理事务：读走自动提交，写必须显式包 tx()，避免多语句半截落库。
    conn.isolation_level = None
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def tx(conn: sqlite3.Connection):
    """BEGIN IMMEDIATE：写事务立即抢写锁，多连接并发时按 busy_timeout 串行。

    `家数推进与探针写入同笔成败` 依赖此上下文：块内任一步抛错，探针行与缺口桶一起回滚。
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_schema(conn: sqlite3.Connection) -> None:
    # WAL 只需在库初始化时设置一次；不要每次连接都设置，避免并发连接抢锁。
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS images (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          tag TEXT NOT NULL,
          pull_state TEXT NOT NULL,
          layers_done INTEGER NOT NULL DEFAULT 0,
          layers_total INTEGER NOT NULL DEFAULT 4,
          ready_at TEXT
        );
        CREATE TABLE IF NOT EXISTS pods (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          image_id INTEGER,
          run_state TEXT NOT NULL,
          sidecar TEXT,
          cpu_quota REAL NOT NULL DEFAULT 1.0,
          mem_quota_mb INTEGER NOT NULL DEFAULT 512,
          FOREIGN KEY(image_id) REFERENCES images(id)
        );
        CREATE TABLE IF NOT EXISTS start_orders (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL,
          action TEXT NOT NULL,
          target_image_id INTEGER,
          status TEXT NOT NULL,
          note TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(pod_id) REFERENCES pods(id)
        );
        CREATE TABLE IF NOT EXISTS probes (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL UNIQUE,
          color TEXT NOT NULL,
          fail_streak INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT,
          FOREIGN KEY(pod_id) REFERENCES pods(id)
        );
        CREATE TABLE IF NOT EXISTS quotas (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          cpu_used REAL NOT NULL,
          cpu_limit REAL NOT NULL,
          mem_used_mb INTEGER NOT NULL,
          mem_limit_mb INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS restart_policy (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          mode TEXT NOT NULL,
          backoff_sec INTEGER NOT NULL DEFAULT 5
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref TEXT,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        -- 对读屏物化缺口桶（单行）。gap_count 是物化值，bucket_version 供并发乐观校验。
        -- last_event_id 回指 events 里本次桶变动的同笔事件，供审计时序核对。
        CREATE TABLE IF NOT EXISTS probe_gap_bucket (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          gap_count INTEGER NOT NULL,
          bucket_version INTEGER NOT NULL DEFAULT 0,
          refreshed_at TEXT,
          refreshed_by TEXT,
          last_event_id INTEGER
        );
        -- 桶变动审计流水：每次桶动在同一事务追加一行，审计按版本链回放，
        -- 验「版本连续、事件可回指、终值等于桶现值」。
        CREATE TABLE IF NOT EXISTS probe_gap_bucket_journal (
          id INTEGER PRIMARY KEY,
          bucket_version INTEGER NOT NULL UNIQUE,
          event_id INTEGER NOT NULL,
          gap_count INTEGER NOT NULL,
          at TEXT NOT NULL,
          by TEXT NOT NULL,
          FOREIGN KEY(event_id) REFERENCES events(id)
        );
        """
    )
    # 旧库补列（全新库该列已随建表存在）；必须先补列再做种子插入，否则旧表上 INSERT 会缺列。
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(probe_gap_bucket)").fetchall()}
    if "last_event_id" not in cols:
        conn.execute("ALTER TABLE probe_gap_bucket ADD COLUMN last_event_id INTEGER")
    conn.execute(
        "INSERT OR IGNORE INTO probe_gap_bucket"
        "(id, gap_count, bucket_version, refreshed_at, refreshed_by, last_event_id) "
        "VALUES (1, 0, 0, NULL, '初始化', NULL)"
    )
    # 清掉历史假齐绿面板写入的旁路键（这些键不属于任何真源规格）。
    conn.execute(
        "DELETE FROM settings WHERE key IN "
        "('veil_snap_pbucket28','veil_ok_pbucket28','veil_ord_pbucket28',"
        "'mask_last_pbucket28','mask_ok_pbucket28','facade_last_pbucket28',"
        "'facade_ok_pbucket28','panel_last_pbucket28','panel_ok_pbucket28',"
        "'surface_ok','surface_last','ledger_tag')"
    )
