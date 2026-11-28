"""探针缺口家数：真源、原子推进、纠偏与读侧投影。

设计见 docs/probe_gap.md。要点（臂一：证据链重放，全站单臂不得混用）：
- 真源二选一，默认 `streak`（连击重放为准，桶是缓存）。`bucket` 仅用于两臂分开验，
  任一时刻只有一个权威读数。
- 探针写入、事件旁读与缺口家数推进在同一个 BEGIN IMMEDIATE 事务里同笔成败。
- 桶的每次变动都在同事务落一条事件，`last_event_id` 回指该事件，审计按此核对。
- 探针写入只按「归属变化增量」推桶，绝不整桶重算覆盖 -> 手改偏移不会被探针写入抹掉。
- `纠偏` 仅在 `streak` 臂可用，把桶重算回连击值；`bucket` 臂下拒绝，禁止重放盖掉已刷桶。
- 桶带 `bucket_version`，改桶可带 `expected_version` 做乐观锁。
- `健康齐` 是服务端算出来的宣称：三链互证、灯色自洽、连击为零且审计可核才点亮。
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


def _event(conn: sqlite3.Connection, kind: str, ref: str, detail: str) -> int:
    """同事务落一条旁读事件并返回其 id（桶变动靠它做审计回指）。"""
    cur = conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        (kind, ref, detail, now_iso()),
    )
    return int(cur.lastrowid)


def _write_bucket(
    conn: sqlite3.Connection,
    new_count: int,
    *,
    by: str,
    event_id: int,
    ts: str,
) -> int:
    """统一桶写口：升版本、回指事件、追加审计流水。返回新版本号。

    所有桶变动（探针增量 / 阈值变更 / 手改 / 纠偏 / 种子）都必须走这里，
    保证「桶动必有事件、必有流水」，旁路 SQL 改桶在审计回放时立刻现形。
    """
    row = get_bucket(conn)
    new_version = int(row["bucket_version"]) + 1
    conn.execute(
        "UPDATE probe_gap_bucket SET gap_count=?, bucket_version=?, "
        "refreshed_at=?, refreshed_by=?, last_event_id=? WHERE id=1",
        (int(new_count), new_version, ts, by, event_id),
    )
    conn.execute(
        "INSERT INTO probe_gap_bucket_journal"
        "(bucket_version, event_id, gap_count, at, by) VALUES (?,?,?,?,?)",
        (new_version, event_id, int(new_count), ts, by),
    )
    return new_version


def _advance_bucket(conn: sqlite3.Connection, delta: int, by: str, event_id: int) -> None:
    """按增量推桶。delta=0 不碰桶（家数没变就不动内容/版本/流水）。"""
    if int(delta) == 0:
        return
    row = get_bucket(conn)
    newv = max(0, int(row["gap_count"]) + int(delta))
    _write_bucket(conn, newv, by=by, event_id=event_id, ts=now_iso())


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
    # 探针行、事件、桶推进同一事务；事件先落，桶推进回指该事件，任一步失败整笔回滚。
    event_id = _event(
        conn,
        "探针",
        str(pod_id),
        f"{pod['name']} 连击 {old_streak}→{new_streak}（{new_color}），缺口 {delta:+d}",
    )
    _advance_bucket(conn, delta, by=f"探针增量 pod={pod_id}", event_id=event_id)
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
    """手改对读屏缺口桶（核验/模拟人工拧花）。两臂下都允许，只改桶不改连击。

    手改也走统一桶写口：落事件、升版本、追加审计流水，因此手改在审计里可核、可回放，
    不会变成「桶被偷改而旁读无痕」。
    """
    if int(gap_count) < 0:
        raise GapInvalid("缺口家数不能为负")
    row = get_bucket(conn)
    _check_version(row, expected_version)
    ts = now_iso()
    event_id = _event(conn, "缺口桶", "1", f"手改缺口桶 {row['gap_count']}→{int(gap_count)}")
    new_version = _write_bucket(conn, int(gap_count), by="手改", event_id=event_id, ts=ts)
    return {"ok": True, "gap_count": int(gap_count), "bucket_version": new_version}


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
    ts = now_iso()
    event_id = _event(conn, "缺口桶", "1", f"纠偏重放 {row['gap_count']}→{truth}")
    new_version = _write_bucket(conn, truth, by="纠偏重放", event_id=event_id, ts=ts)
    return {"ok": True, "gap_count": truth, "bucket_version": new_version}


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
    """改阈值：同事务重刷镜像色、事件与桶增量，保持 连击/红灯/桶 互证。"""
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
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (THRESHOLD_KEY, str(new_t)),
    )
    event_id = _event(
        conn, "舱规", THRESHOLD_KEY,
        f"阈值 {old_t}→{new_t}，缺口 {new_count - old_count:+d}",
    )
    _advance_bucket(
        conn, new_count - old_count,
        by=f"阈值 {old_t}→{new_t}", event_id=event_id,
    )
    return {"ok": True, "threshold": new_t, "gap_delta": new_count - old_count}


# ---------------------------------------------------------------- 读侧投影


def audit_bucket(conn: sqlite3.Connection, bucket_row: sqlite3.Row) -> dict:
    """按桶变动流水回放审计：版本连续、事件可回指、终值等于桶现值。

    任何绕过统一桶写口的 SQL 改桶（删流水、摘事件、直改 gap_count）都会在此现形。
    """
    problems: list[str] = []
    journal = conn.execute(
        "SELECT j.bucket_version, j.event_id, j.gap_count, j.at, j.by, e.id AS eid "
        "FROM probe_gap_bucket_journal j LEFT JOIN events e ON e.id = j.event_id "
        "ORDER BY j.bucket_version"
    ).fetchall()

    expect_version = 1
    last_count = None
    for j in journal:
        if int(j["bucket_version"]) != expect_version:
            problems.append(f"流水版本断档：期望 {expect_version}，实际 {j['bucket_version']}")
            break
        if j["eid"] is None:
            problems.append(f"版本 {j['bucket_version']} 的旁读事件缺失（事件被摘）")
        last_count = int(j["gap_count"])
        expect_version += 1

    current_version = int(bucket_row["bucket_version"])
    if current_version > 0 and len(journal) != current_version:
        problems.append(f"流水条数 {len(journal)} 与桶版本 {current_version} 不符（有桶动未入流水）")
    if current_version > 0 and last_count != int(bucket_row["gap_count"]):
        problems.append(
            f"流水终值 {last_count} 与桶现值 {int(bucket_row['gap_count'])} 不符（桶被旁路改写）"
        )
    if current_version > 0:
        pointed = conn.execute(
            "SELECT id FROM events WHERE id=?", (bucket_row["last_event_id"],)
        ).fetchone()
        if pointed is None:
            problems.append("桶回指事件不存在（旁读缺序）")

    return {
        "可核": not problems,
        "流水条数": len(journal),
        "桶版本": current_version,
        "问题": problems,
    }


def gap_view(conn: sqlite3.Connection) -> dict:
    """读侧按选定真源重放。客户端的数字不作数。

    同时暴露两臂读数，便于分开验：`跟连击`（重放）与 `跟桶`（物化缓存）。
    `缺口家数` 始终等于当前真源那一臂。`健康齐` 是服务端算出的唯一健康宣称。
    """
    threshold = get_threshold(conn)
    source = get_source(conn)
    row = get_bucket(conn)

    streak = streak_gap_count(conn, threshold)
    red = red_count(conn)
    bucket = int(row["gap_count"])
    diff = bucket - streak
    authoritative = streak if source == "streak" else bucket
    mutual = bucket == streak == red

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

    audit = audit_bucket(conn, row)

    # 健康齐点亮条件（docs/probe_gap.md）：三链互证、灯色自洽、无连红、审计可核。
    # 页上还有红灯时，桶再绿也不得单独撑起健康宣称。
    blockers = []
    if not mutual:
        blockers.append(f"三链未互证（连击 {streak} / 桶 {bucket} / 红灯 {red}，差额 {diff:+d}）")
    if not color_ok:
        blockers.append("存在灯色与连击推导不一致的探针")
    if streak > 0:
        blockers.append(f"仍有 {streak} 家探针失败连击达阈值（页上连红）")
    if not audit["可核"]:
        blockers.append("审计流水不可核：" + "；".join(audit["问题"]))
    healthy = not blockers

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
        "互证": mutual,
        "灯色自洽": color_ok,
        "健康齐": healthy,
        "齐绿阻断": blockers,
        "审计": audit,
        "明细": detail,
    }
