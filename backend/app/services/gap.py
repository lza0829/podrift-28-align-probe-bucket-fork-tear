"""探针缺口家数：真源、原子推进、纠偏与读侧投影。

设计见 docs/probe_gap.md。要点：
- 真源二选一，默认 `streak`（连击重放为准，桶是缓存）。另一臂 `bucket` 可切换，用于分开验。
- 探针写入与缺口家数推进在同一个 BEGIN IMMEDIATE 事务里同笔成败。
- 探针写入只按「归属变化增量」推桶，绝不整桶重算覆盖 -> 手改偏移不会被探针写入抹掉。
- `纠偏` 仅在 `streak` 臂可用，把桶重算回连击值；`bucket` 臂下拒绝，禁止重放盖掉已刷桶。
- 桶带 `bucket_version`，改桶可带 `expected_version` 做乐观锁。
"""
from __future__ import annotations

import sqlite3

from app.services.common import now_iso

THRESHOLD_KEY = "probe_fail_threshold"
SOURCE_KEY = "probe_gap_source"
DEFAULT_THRESHOLD = 3
SOURCES = ("streak", "bucket")
DEFAULT_SOURCE = "streak"

RED = "红"
GREEN = "绿"


class GapInvalid(ValueError):
    pass


class GapConflict(RuntimeError):
    pass


class GapNotFound(LookupError):
    pass


# ---------------------------------------------------------------- 配置读取


def get_threshold(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (THRESHOLD_KEY,)).fetchone()
    if row is None:
        return DEFAULT_THRESHOLD
    try:
        value = int(str(row["value"]).strip())
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD
    return max(1, value)


def get_source(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (SOURCE_KEY,)).fetchone()
    if row is None or row["value"] not in SOURCES:
        return DEFAULT_SOURCE
    return row["value"]


# ---------------------------------------------------------------- 计数真值


def streak_gap_count(conn: sqlite3.Connection, threshold: int | None = None) -> int:
    """按连击重放的真值：fail_streak >= 阈值的探针家数。"""
    t = get_threshold(conn) if threshold is None else threshold
    return int(
        conn.execute("SELECT COUNT(*) AS c FROM probes WHERE fail_streak >= ?", (t,)).fetchone()["c"]
    )


def red_count(conn: sqlite3.Connection) -> int:
    """启停红灯缺口张数：color 物化镜像列的红灯数。"""
    return int(conn.execute("SELECT COUNT(*) AS c FROM probes WHERE color='红'").fetchone()["c"])


def get_bucket(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM probe_gap_bucket WHERE id=1").fetchone()
    if row is None:  # 极端情况：schema 未建，补一行
        conn.execute(
            "INSERT INTO probe_gap_bucket(id, gap_count, bucket_version) VALUES (1, 0, 0)"
        )
        row = conn.execute("SELECT * FROM probe_gap_bucket WHERE id=1").fetchone()
    return row


def derived_color(fail_streak: int, threshold: int) -> str:
    return RED if fail_streak >= threshold else GREEN


# ---------------------------------------------------------------- 内部写


def _event(conn: sqlite3.Connection, kind: str, ref: str, detail: str) -> None:
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        (kind, ref, detail, now_iso()),
    )


def _advance_bucket(conn: sqlite3.Connection, delta: int, by: str) -> None:
    """按增量推桶并升版本。delta=0 不碰桶（家数没变就不动内容/版本）。"""
    if int(delta) == 0:
        return
    row = get_bucket(conn)
    newv = int(row["gap_count"]) + int(delta)
    if newv < 0:
        newv = 0
    conn.execute(
        "UPDATE probe_gap_bucket SET gap_count=?, bucket_version=bucket_version+1, "
        "refreshed_at=?, refreshed_by=? WHERE id=1",
        (newv, now_iso(), by),
    )


def _check_version(row: sqlite3.Row, expected_version: int | None) -> None:
    if expected_version is None:
        return
    if int(row["bucket_version"]) != int(expected_version):
        raise GapConflict(
            f"桶版本已变（期望 {expected_version}，实际 {row['bucket_version']}），请刷新后重试"
        )


# ---------------------------------------------------------------- 探针写入（调用方必须已开 tx）


def apply_probe_change(
    conn: sqlite3.Connection,
    pod_id: int,
    *,
    fail_streak: int | None = None,
    color: str | None = None,
) -> dict:
    """在事务内改一个探针，并同笔推进缺口桶。返回写入结果。

    - color 为镜像列：必须与 fail_streak 推导结果一致，否则 GapInvalid（保证红灯数==连击数）。
    - 桶按「归属是否变化」的增量推进，不重算覆盖。
    """
    pod = conn.execute("SELECT id, name FROM pods WHERE id=?", (pod_id,)).fetchone()
    if pod is None:
        raise GapNotFound("舱体不存在")

    threshold = get_threshold(conn)
    probe = conn.execute("SELECT * FROM probes WHERE pod_id=?", (pod_id,)).fetchone()
    old_streak = int(probe["fail_streak"]) if probe is not None else 0

    if fail_streak is not None:
        if int(fail_streak) < 0:
            raise GapInvalid("fail_streak 不能为负")
        new_streak = int(fail_streak)
    elif color is not None:
        # 只给颜色：绿归零；红至少给到阈值（保证红即缺口）
        new_streak = 0 if color == GREEN else max(threshold, 1)
    else:
        raise GapInvalid("需要 fail_streak 或 color")

    new_color = derived_color(new_streak, threshold)
    if color is not None and color != new_color:
        raise GapInvalid(
            f"颜色与连击不一致：给色 {color}，但 fail_streak={new_streak} 在阈值 {threshold} 下应为 {new_color}"
        )

    old_in_gap = 1 if old_streak >= threshold else 0
    new_in_gap = 1 if new_streak >= threshold else 0
    delta = new_in_gap - old_in_gap

    ts = now_iso()
    if probe is None:
        conn.execute(
            "INSERT INTO probes(pod_id, color, fail_streak, updated_at) VALUES (?,?,?,?)",
            (pod_id, new_color, new_streak, ts),
        )
    else:
        conn.execute(
            "UPDATE probes SET color=?, fail_streak=?, updated_at=? WHERE pod_id=?",
            (new_color, new_streak, ts, pod_id),
        )
    # 同笔推进缺口家数（此调用若抛错，探针行随事务一起回滚）
    _advance_bucket(conn, delta, by=f"探针增量 pod={pod_id}")

    _event(
        conn,
        "探针",
        str(pod_id),
        f"{pod['name']} 连击 {old_streak}→{new_streak}（{new_color}），缺口 {delta:+d}",
    )
    return {
        "ok": True,
        "pod_id": pod_id,
        "color": new_color,
        "fail_streak": new_streak,
        "in_gap": bool(new_in_gap),
        "gap_delta": delta,
    }


# ---------------------------------------------------------------- 桶操作（调用方必须已开 tx）


def manual_set_bucket(
    conn: sqlite3.Connection,
    gap_count: int,
    *,
    expected_version: int | None = None,
) -> dict:
    """手改对读屏缺口桶（核验/模拟人工拧花）。两臂下都允许，只改桶不改连击。"""
    if int(gap_count) < 0:
        raise GapInvalid("缺口家数不能为负")
    row = get_bucket(conn)
    _check_version(row, expected_version)
    conn.execute(
        "UPDATE probe_gap_bucket SET gap_count=?, bucket_version=bucket_version+1, "
        "refreshed_at=?, refreshed_by=? WHERE id=1",
        (int(gap_count), now_iso(), "手改"),
    )
    _event(conn, "缺口桶", "1", f"手改缺口桶 {row['gap_count']}→{int(gap_count)}")
    return {"ok": True, "gap_count": int(gap_count), "bucket_version": int(row["bucket_version"]) + 1}


def reconcile_bucket(
    conn: sqlite3.Connection,
    *,
    expected_version: int | None = None,
) -> dict:
    """按连击重放重算桶（纠偏）。

    仅 `streak` 臂允许：另一臂以桶为真源，「禁止用重放盖掉已刷桶」。
    """
    source = get_source(conn)
    if source != "streak":
        raise GapConflict("当前真源为桶，禁止用连击重放覆盖已刷桶")
    row = get_bucket(conn)
    _check_version(row, expected_version)
    threshold = get_threshold(conn)
    truth = streak_gap_count(conn, threshold)
    conn.execute(
        "UPDATE probe_gap_bucket SET gap_count=?, bucket_version=bucket_version+1, "
        "refreshed_at=?, refreshed_by=? WHERE id=1",
        (truth, now_iso(), "纠偏重放"),
    )
    _event(conn, "缺口桶", "1", f"纠偏重放 {row['gap_count']}→{truth}")
    return {"ok": True, "gap_count": truth, "bucket_version": int(row["bucket_version"]) + 1}


# ---------------------------------------------------------------- 真源与阈值变更（调用方必须已开 tx）


def set_source(conn: sqlite3.Connection, source: str) -> dict:
    if source not in SOURCES:
        raise GapInvalid(f"未知真源：{source}")
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (SOURCE_KEY, source),
    )
    _event(conn, "真源", "缺口", f"真源切为 {source}")
    return {"ok": True, "source": source}


def apply_threshold_change(conn: sqlite3.Connection, new_threshold: int) -> dict:
    """改阈值：同事务重刷镜像色与桶增量，保持 连击/红灯/桶 互证。"""
    new_t = int(new_threshold)
    if new_t < 1:
        raise GapInvalid("阈值至少为 1")
    old_t = get_threshold(conn)
    old_count = streak_gap_count(conn, old_t)
    new_count = streak_gap_count(conn, new_t)
    conn.execute(
        "UPDATE probes SET color = CASE WHEN fail_streak >= ? THEN '红' ELSE '绿' END",
        (new_t,),
    )
    _advance_bucket(conn, new_count - old_count, by=f"阈值 {old_t}→{new_t}")
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (THRESHOLD_KEY, str(new_t)),
    )
    _event(conn, "舱规", THRESHOLD_KEY, f"阈值 {old_t}→{new_t}，缺口 {new_count - old_count:+d}")
    return {"ok": True, "threshold": new_t, "gap_delta": new_count - old_count}


# ---------------------------------------------------------------- 读侧投影


def gap_view(conn: sqlite3.Connection) -> dict:
    """读侧按选定真源重放。客户端的数字不作数。

    同时暴露两臂读数，便于分开验：`跟连击`（重放）与 `跟桶`（物化缓存）。
    `缺口家数` 始终等于当前真源那一臂。
    """
    threshold = get_threshold(conn)
    source = get_source(conn)
    row = get_bucket(conn)

    streak = streak_gap_count(conn, threshold)
    red = red_count(conn)
    bucket = int(row["gap_count"])
    diff = bucket - streak
    authoritative = streak if source == "streak" else bucket

    detail = []
    color_ok = True
    for r in conn.execute(
        """
        SELECT pr.pod_id, p.name, pr.color, pr.fail_streak
        FROM probes pr LEFT JOIN pods p ON p.id = pr.pod_id
        ORDER BY pr.pod_id
        """
    ):
        streak_val = int(r["fail_streak"])
        expect = derived_color(streak_val, threshold)
        ok = r["color"] == expect
        color_ok = color_ok and ok
        detail.append(
            {
                "pod_id": r["pod_id"],
                "name": r["name"],
                "color": r["color"],
                "fail_streak": streak_val,
                "入缺": streak_val >= threshold,
                "应色": expect,
                "色一致": ok,
            }
        )

    return {
        "真源": source,
        "阈值": threshold,
        "缺口家数": authoritative,  # 当前真源权威值
        "跟连击": streak,
        "跟桶": bucket,
        "启停红灯缺口张数": red,
        "差额": diff,  # 跟桶 - 跟连击
        "桶版本": int(row["bucket_version"]),
        "桶刷新于": row["refreshed_at"],
        "桶刷新人": row["refreshed_by"],
        "互证": bucket == streak == red,
        "灯色自洽": color_ok,
        "明细": detail,
    }
