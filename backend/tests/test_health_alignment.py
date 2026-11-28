"""假齐绿收口回归夹具（臂一：证据链重放）。

对应题面四类复现 + 健康齐/审计新不变量：
1. 桶绿页连红：桶被手改抹零，但页上仍有连红 -> 健康齐不得点亮，桶不得单独撑健康。
2. 页绿桶记缺口：桶高于连击 -> 差额非零、互证失败、健康齐冻结。
3. 旁读改写/被摘：探针写后连击不得被任何旁路偷改；删事件/流水 -> 审计不可核。
4. 手改灯与刷桶交错：乐观锁版本 + 同笔事件流水不乱。
5. 半截失败：探针行、事件、桶、流水整笔回滚。
6. 启停单失败如实回执，且不碰探针/桶。
"""
from __future__ import annotations


def gap(c):
    r = c.get("/api/对读/缺口")
    assert r.status_code == 200, r.text
    return r.json()


def set_streak(c, pod_id, streak):
    return c.post(f"/api/探针/{pod_id}", json={"fail_streak": streak})


def test_seed_blocks_health_while_red_probe_exists(client):
    # 种子里 worker-b 连击 3 达阈值：即便三链互证，也因「页上有连红」不能健康齐。
    g = gap(client)
    assert g["互证"] is True
    assert g["跟连击"] == 1
    assert g["健康齐"] is False
    assert any("连红" in b for b in g["齐绿阻断"])
    assert g["审计"]["可核"] is True


def test_bucket_painted_green_cannot_carry_health_while_page_red(client):
    """复现一：桶绿页连红。把桶手改到 0，页上 worker-b 仍连红。"""
    r = client.post("/api/对读/缺口桶/手改", json={"gap_count": 0})
    assert r.status_code == 200, r.text
    g = gap(client)
    assert g["跟桶"] == 0           # 桶色块「绿」
    assert g["跟连击"] == 1         # 探针页仍连红
    assert g["互证"] is False
    assert g["健康齐"] is False     # 桶不得单独撑起健康齐
    assert any("互证" in b for b in g["齐绿阻断"])
    assert any("连红" in b for b in g["齐绿阻断"])


def test_page_green_bucket_records_gap_freezes_health(client):
    """复现二：页绿桶记缺口。先把红灯归零（页全绿），再把桶手改成 2。"""
    set_streak(client, 2, 0)  # worker-b 出缺，连击归零，页全绿
    client.post("/api/对读/缺口桶/纠偏", json={})
    g0 = gap(client)
    assert g0["跟连击"] == 0 and g0["跟桶"] == 0
    assert g0["健康齐"] is True  # 全绿且互证可核 -> 可亮

    client.post("/api/对读/缺口桶/手改", json={"gap_count": 2})
    g = gap(client)
    assert g["跟连击"] == 0      # 页上灯全绿
    assert g["跟桶"] == 2        # 桶却记了缺口
    assert g["差额"] == 2
    assert g["互证"] is False
    assert g["健康齐"] is False  # 缺口未结前不得算健康齐
    assert g["齐绿阻断"]


def test_probe_write_is_not_rewritten_after_commit(client):
    """复现三（旁读偷改）：探针归零的事务提交后，连击必须就是 0，无旁路 MAX(streak,3)。"""
    r = set_streak(client, 2, 0)
    assert r.status_code == 200, r.text
    g = gap(client)
    detail = {d["pod_id"]: d for d in g["明细"]}
    assert detail[2]["fail_streak"] == 0
    assert detail[2]["color"] == "绿"
    assert detail[2]["色一致"] is True
    # 再读一次探针列表，确认没有第二次连接偷偷改色
    probes = client.get("/api/探针").json()
    p2 = [p for p in probes if p["pod_id"] == 2][0]
    assert p2["fail_streak"] == 0 and p2["color"] == "绿"


def test_audit_catches_removed_event_and_journal_gap(client):
    """复现三（旁读被摘）：删事件或删流水，审计立刻不可核并冻结健康齐。"""
    set_streak(client, 1, 3)  # 制造一次桶变动（版本 +1，带事件与流水）
    g = gap(client)
    assert g["审计"]["可核"] is True

    from app.db import connect

    # 摘掉桶回指的旁读事件（先解流水外键，再删事件），模拟旁读被删/缺序
    conn = connect()
    try:
        bucket = conn.execute("SELECT last_event_id FROM probe_gap_bucket WHERE id=1").fetchone()
        conn.execute("DELETE FROM probe_gap_bucket_journal WHERE event_id=?", (bucket["last_event_id"],))
        conn.execute("DELETE FROM events WHERE id=?", (bucket["last_event_id"],))
        conn.commit()
    finally:
        conn.close()

    g = gap(client)
    assert g["审计"]["可核"] is False
    assert g["健康齐"] is False
    assert any("事件" in p or "流水" in p for p in g["审计"]["问题"])

    # 再删一条流水，版本链断档也要被点名
    conn = connect()
    try:
        conn.execute(
            "DELETE FROM probe_gap_bucket_journal WHERE bucket_version="
            "(SELECT MAX(bucket_version) FROM probe_gap_bucket_journal)"
        )
        conn.commit()
    finally:
        conn.close()
    g = gap(client)
    assert g["审计"]["可核"] is False
    assert g["健康齐"] is False


def test_bypass_bucket_update_detected_by_journal_replay(client):
    """直接 SQL 改桶（不走统一写口）：流水终值与桶现值不符，审计现形。"""
    from app.db import connect

    conn = connect()
    try:
        conn.execute("UPDATE probe_gap_bucket SET gap_count=99 WHERE id=1")
        conn.commit()
    finally:
        conn.close()
    g = gap(client)
    assert g["跟桶"] == 99
    assert g["审计"]["可核"] is False
    assert any("旁路改写" in p for p in g["审计"]["问题"])
    assert g["健康齐"] is False


def test_interleaved_manual_light_and_bucket_refresh_keeps_audit_chain(client):
    """复现四：手改灯（探针写）与刷桶（手改/纠偏）交错，版本链与流水连续可回放。"""
    set_streak(client, 1, 3)                                   # 探针：版本 +1
    client.post("/api/对读/缺口桶/手改", json={"gap_count": 7})  # 手改桶：版本 +1
    set_streak(client, 1, 0)                                   # 探针归零：版本再 +1
    client.post("/api/对读/缺口桶/纠偏", json={})               # 纠偏：版本再 +1

    g = gap(client)
    assert g["互证"] is True
    assert g["审计"]["可核"] is True
    assert g["审计"]["流水条数"] == g["桶版本"]
    # 每条流水都能回指到真实事件
    from app.db import connect
    conn = connect()
    try:
        dangling = conn.execute(
            "SELECT COUNT(*) AS c FROM probe_gap_bucket_journal j "
            "LEFT JOIN events e ON e.id=j.event_id WHERE e.id IS NULL"
        ).fetchone()["c"]
    finally:
        conn.close()
    assert dangling == 0


def test_half_failure_rolls_back_event_bucket_and_journal(client, monkeypatch):
    """半截失败：桶推进抛错时，探针行、事件、桶、流水整笔回滚。"""
    from app.services import gap as gap_svc

    before = gap(client)
    events_before = client.get("/api/事件").json()
    orig = gap_svc._advance_bucket

    def boom(conn, delta, by, event_id):
        raise RuntimeError("模拟桶写入失败")

    monkeypatch.setattr(gap_svc, "_advance_bucket", boom)
    r = set_streak(client, 1, 3)
    assert r.status_code in (500, 400), r.text
    monkeypatch.setattr(gap_svc, "_advance_bucket", orig)

    after = gap(client)
    assert after["跟连击"] == before["跟连击"]
    assert after["跟桶"] == before["跟桶"]
    assert after["桶版本"] == before["桶版本"]
    assert after["审计"]["流水条数"] == before["审计"]["流水条数"]
    assert len(client.get("/api/事件").json()) == len(events_before)
    assert after["互证"] is True


def test_failed_order_returns_truth_and_does_not_touch_probe(client):
    """启停单失败：回执如实是失败，且探针/桶不被任何旁路改写。"""
    before = gap(client)
    # worker-b 用的镜像 app/worker 未就绪，启动必失败
    r = client.post("/api/启停单", json={"pod_id": 2, "action": "启动"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "失败"
    assert "成功" not in body["note"]
    assert "surface_ok" not in body and "panel_pbucket28" not in body

    after = gap(client)
    assert after["跟连击"] == before["跟连击"]
    assert after["跟桶"] == before["跟桶"]
    assert after["桶版本"] == before["桶版本"]


def test_no_surface_fields_leak_in_any_projection(client):
    """所有读侧投影都不得携带假齐绿面板字段。"""
    for path in ("/api/对读", "/api/舱体", "/api/探针", "/api/启停单", "/api/舱规"):
        payload = client.get(path).json()
        text = str(payload)
        for banned in ("surface_ok", "pbucket28", "panel_pbucket28", "veil", "ledger"):
            assert banned not in text, (path, banned)


def test_health_green_only_when_all_evidence_chains_agree(client):
    """全链路一致且无连红时健康齐才亮；任一侧造差即灭，纠偏后恢复。"""
    set_streak(client, 2, 0)  # 清掉种子里的唯一红灯
    client.post("/api/对读/缺口桶/纠偏", json={})
    g = gap(client)
    assert g["跟连击"] == 0 and g["互证"] is True and g["灯色自洽"] is True
    assert g["健康齐"] is True
    assert g["齐绿阻断"] == []

    # 制造差额即灭
    client.post("/api/对读/缺口桶/手改", json={"gap_count": 1})
    assert gap(client)["健康齐"] is False
    # 纠偏归零后恢复
    client.post("/api/对读/缺口桶/纠偏", json={})
    assert gap(client)["健康齐"] is True
