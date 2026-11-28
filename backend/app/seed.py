from __future__ import annotations
from app.db import connect, init_schema, tx
from app.services.common import now_iso
from app.services import gap as gap_svc


def seed_if_empty() -> None:
    conn = connect()
    init_schema(conn)
    try:
        n = conn.execute("SELECT COUNT(*) AS c FROM pods").fetchone()["c"]
        if n:
            return
        with tx(conn):
            _seed(conn)
    finally:
        conn.close()


def _seed(conn) -> None:
    ts = now_iso()
    conn.execute(
        "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) VALUES (?,?,?,?,?,?)",
        ("app/core", "1.4.2", "已就绪", 4, 4, ts),
    )
    conn.execute(
        "INSERT INTO images(name, tag, pull_state, layers_done, layers_total, ready_at) VALUES (?,?,?,?,?,?)",
        ("app/worker", "0.9.1", "拉取中", 2, 4, None),
    )
    conn.execute(
        "INSERT INTO pods(name, image_id, run_state, sidecar, cpu_quota, mem_quota_mb) VALUES (?,?,?,?,?,?)",
        ("web-a", 1, "已停止", "log-ship", 0.5, 256),
    )
    conn.execute(
        "INSERT INTO pods(name, image_id, run_state, sidecar, cpu_quota, mem_quota_mb) VALUES (?,?,?,?,?,?)",
        ("worker-b", 2, "已停止", None, 1.0, 512),
    )
    conn.execute(
        "INSERT INTO probes(pod_id, color, fail_streak, updated_at) VALUES (?,?,?,?)",
        (1, "绿", 0, ts),
    )
    conn.execute(
        "INSERT INTO probes(pod_id, color, fail_streak, updated_at) VALUES (?,?,?,?)",
        (2, "红", 3, ts),
    )
    conn.execute(
        "INSERT INTO quotas(id, cpu_used, cpu_limit, mem_used_mb, mem_limit_mb) VALUES (1,?,?,?,?)",
        (1.2, 4.0, 768, 2048),
    )
    conn.execute(
        "INSERT INTO restart_policy(id, mode, backoff_sec) VALUES (1,?,?)",
        ("失败重启", 8),
    )
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?)",
        (gap_svc.THRESHOLD_KEY, str(gap_svc.DEFAULT_THRESHOLD)),
    )
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?)",
        (gap_svc.SOURCE_KEY, gap_svc.DEFAULT_SOURCE),
    )
    # 物化桶从连击真值起步，走统一桶写口：种子即落事件与审计流水，不起双账。
    seed_gap = gap_svc.streak_gap_count(conn, gap_svc.DEFAULT_THRESHOLD)
    event_id = conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("种子", "缺口桶", f"种子初始化缺口桶 {seed_gap}", ts),
    ).lastrowid
    gap_svc._write_bucket(conn, seed_gap, by="种子", event_id=int(event_id), ts=ts)
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("种子", "系统", "舱隙底座初始化", ts),
    )
