"""探针缺口家数真源夹具。

覆盖：
1. 手改缺口桶 -> 按连击重放 -> 对照差额（跟桶 / 跟连击不得长期双账）
2. 补连击后纠偏（探针增量 + 纠偏抹平历史手改偏移）
3. 并发改桶（乐观锁版本，仅一笔成功）
4. 半截双家数回滚（探针写入与桶推进同笔成败）
另加：两臂读侧分开验、阈值变更互证、灯色自洽。
"""
from __future__ import annotations


def gap(c):
    r = c.get("/api/对读/缺口")
    assert r.status_code == 200, r.text
    return r.json()


def set_streak(c, pod_id, streak):
    return c.post(f"/api/探针/{pod_id}", json={"fail_streak": streak})


def set_threshold(c, n):
    return c.post("/api/舱规", json={"key": "probe_fail_threshold", "value": str(n)})


# --------------------------------------------------------------- 基线

def test_seed_is_consistent(client):
    g = gap(client)
    assert g["真源"] == "streak"
    assert g["互证"] is True
    assert g["跟桶"] == g["跟连击"] == g["启停红灯缺口张数"]
    # seed: worker-b 连击 3 >= 阈值 3 -> 一家缺口
    assert g["跟连击"] == 1
    assert g["差额"] == 0


# --------------------------------------------------------------- 夹具 1：手改桶再按连击重放

def test_manual_bucket_then_replay_shows_diff(client):
    g0 = gap(client)  # 跟连击=1
    r = client.post("/api/对读/缺口桶/手改", json={"gap_count": 5})
    assert r.status_code == 200, r.text

    g = gap(client)
    # 真源仍是连击，权威家数不跟被手改的桶走
    assert g["跟连击"] == 1
    assert g["跟桶"] == 5
    assert g["缺口家数"] == 1
    assert g["差额"] == 4
    assert g["互证"] is False

    # 纠偏：按连击重放，把桶拉回真值，双账归零
    r = client.post("/api/对读/缺口桶/纠偏", json={})
    assert r.status_code == 200, r.text
    g = gap(client)
    assert g["跟桶"] == g["跟连击"] == 1
    assert g["差额"] == 0
    assert g["互证"] is True


# --------------------------------------------------------------- 夹具 2：补连击后纠偏

def test_streak_bump_advances_then_reconcile(client):
    # web-a (pod 1) 连击 0 -> 推进到 3，跨过阈值，缺口 +1
    r = set_streak(client, 1, 3)
    assert r.status_code == 200, r.text
    assert r.json()["gap_delta"] == 1
    g = gap(client)
    assert g["跟连击"] == 2
    assert g["跟桶"] == 2  # 增量同笔推进
    assert g["互证"] is True

    # 手工拧花制造偏移，再补连击：探针写入只按增量，不会顺手"抹平"手改
    client.post("/api/对读/缺口桶/手改", json={"gap_count": 10})
    r = set_streak(client, 2, 0)  # worker-b 出缺，缺口 -1
    assert r.json()["gap_delta"] == -1
    g = gap(client)
    assert g["跟连击"] == 1
    assert g["跟桶"] == 9  # 10 - 1，手改偏移保留
    assert g["差额"] == 8

    # 纠偏抹平历史手改偏移
    client.post("/api/对读/缺口桶/纠偏", json={})
    g = gap(client)
    assert g["跟桶"] == g["跟连击"] == 1
    assert g["差额"] == 0


# --------------------------------------------------------------- 夹具 3：并发改桶

def test_concurrent_bucket_edit_optimistic_lock(client):
    g = gap(client)
    v = g["桶版本"]
    # 两笔都基于同一版本：第一笔成功，第二笔 409
    r1 = client.post("/api/对读/缺口桶/手改", json={"gap_count": 4, "expected_version": v})
    assert r1.status_code == 200, r1.text
    r2 = client.post("/api/对读/缺口桶/手改", json={"gap_count": 9, "expected_version": v})
    assert r2.status_code == 409, r2.text
    g = gap(client)
    assert g["跟桶"] == 4  # 只有第一笔落地
    assert g["桶版本"] == v + 1

    # 纠偏同样受版本保护
    r3 = client.post("/api/对读/缺口桶/纠偏", json={"expected_version": v})
    assert r3.status_code == 409, r3.text
    r4 = client.post("/api/对读/缺口桶/纠偏", json={"expected_version": g["桶版本"]})
    assert r4.status_code == 200, r4.text


# --------------------------------------------------------------- 夹具 4：半截失败回滚

def test_partial_failure_rolls_back_both(client, monkeypatch):
    from app.services import gap as gap_svc

    before = gap(client)
    pod = 1
    old_streak = 0

    # 让桶推进在探针行/事件已写之后抛错，验证整笔回滚
    orig = gap_svc._advance_bucket

    def boom(conn, delta, by, event_id):
        raise RuntimeError("模拟桶写入失败")

    monkeypatch.setattr(gap_svc, "_advance_bucket", boom)
    # 走同一进程的 client，patch 生效
    r = set_streak(client, pod, 3)
    assert r.status_code == 500 or r.status_code == 400, r.text
    monkeypatch.setattr(gap_svc, "_advance_bucket", orig)

    after = gap(client)
    # 探针行没变，桶也没变，不出现双账
    assert after["跟连击"] == before["跟连击"]
    assert after["跟桶"] == before["跟桶"]
    detail = {d["pod_id"]: d for d in after["明细"]}
    assert detail[pod]["fail_streak"] == old_streak
    assert after["互证"] is True


def test_inconsistent_color_rejected(client):
    # 只给红，但连击值会推导为绿（阈值 3 下 streak=0 应为绿）-> 拒绝
    r = client.post("/api/探针/1", json={"color": "红", "fail_streak": 0})
    assert r.status_code == 400, r.text
    # 只给色也能写：红自动抬到阈值
    r = client.post("/api/探针/1", json={"color": "红"})
    assert r.status_code == 200, r.text
    g = gap(client)
    assert g["灯色自洽"] is True


# --------------------------------------------------------------- 两臂分开验

def test_two_arms_read_separately(client):
    client.post("/api/对读/缺口桶/手改", json={"gap_count": 7})

    # 臂一（streak）：权威=连击
    g = gap(client)
    assert g["真源"] == "streak"
    assert g["缺口家数"] == g["跟连击"] == 1

    # 臂二（bucket）：真源切换后权威=桶，但另一读数仍可读
    r = client.post("/api/对读/真源", json={"source": "bucket"})
    assert r.status_code == 200, r.text
    g = gap(client)
    assert g["真源"] == "bucket"
    assert g["缺口家数"] == g["跟桶"] == 7
    assert g["跟连击"] == 1  # 另一臂读数不丢

    # bucket 臂禁止用重放覆盖已刷桶
    r = client.post("/api/对读/缺口桶/纠偏", json={})
    assert r.status_code == 409, r.text

    # 切回 streak 后可纠偏
    client.post("/api/对读/真源", json={"source": "streak"})
    r = client.post("/api/对读/缺口桶/纠偏", json={})
    assert r.status_code == 200, r.text
    assert gap(client)["互证"] is True


# --------------------------------------------------------------- 阈值变更互证

def test_threshold_change_keeps_invariance(client):
    # 阈值 3 -> 2：worker-b(3) 仍缺；web-a(0) 仍不缺 -> 不变
    set_threshold(client, 2)
    g = gap(client)
    assert g["阈值"] == 2
    assert g["互证"] is True
    assert g["灯色自洽"] is True

    # 阈值抬到 4：worker-b(3) 出缺 -> 缺口 -1，灯转绿，桶同笔跟
    set_threshold(client, 4)
    g = gap(client)
    assert g["跟连击"] == 0
    assert g["跟桶"] == 0
    assert g["启停红灯缺口张数"] == 0
    assert g["互证"] is True
    assert g["灯色自洽"] is True


# --------------------------------------------------------------- 真并发（多连接）

def test_true_parallel_bucket_edits_serialize(client, tmp_path):
    """多个真实连接同时带同一 expected_version 改桶：恰好一笔成功，其余 409。

    验证 BEGIN IMMEDIATE + busy_timeout 下版本不丢、不双写。
    """
    import threading
    from app.services import gap as gap_svc
    from app.db import connect, tx as tx_ctx

    g = gap(client)
    v = g["桶版本"]
    results = []
    barrier = threading.Barrier(6)

    def worker(n):
        barrier.wait()
        conn = connect()
        try:
            with tx_ctx(conn):
                gap_svc.manual_set_bucket(conn, 100 + n, expected_version=v)
            results.append(("ok", n))
        except gap_svc.GapConflict:
            results.append(("conflict", n))
        except Exception as exc:  # pragma: no cover
            results.append(("err", repr(exc)))
        finally:
            conn.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    oks = [r for r in results if r[0] == "ok"]
    conflicts = [r for r in results if r[0] == "conflict"]
    assert len(oks) == 1, results
    assert len(conflicts) == 5, results
    # 版本只 +1，不因并发丢失
    assert gap(client)["桶版本"] == v + 1
