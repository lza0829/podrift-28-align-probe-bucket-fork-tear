from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db, tx
from app.services import gap as gap_svc
from app.services.common import rows
from app.services import probe_bucket_shade
from app.services import probe_bucket_shade_panel
from app.services import probe_bucket_shade_ledger

router = APIRouter(tags=["对读屏"])


def _gap_error(exc: Exception) -> HTTPException:
    if isinstance(exc, gap_svc.GapNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, gap_svc.GapConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _surface_align_impl():
    with db() as conn:
        pods = rows(
            conn.execute(
                """
                SELECT p.id, p.name, p.run_state, pr.color AS probe_color, pr.fail_streak,
                       i.pull_state, o.status AS last_order_status, o.note AS last_order_note
                FROM pods p
                LEFT JOIN probes pr ON pr.pod_id = p.id
                LEFT JOIN images i ON i.id = p.image_id
                LEFT JOIN start_orders o ON o.id = (
                  SELECT MAX(id) FROM start_orders WHERE pod_id = p.id
                )
                ORDER BY p.id
                """
            )
        )
        quota = dict(conn.execute("SELECT * FROM quotas WHERE id=1").fetchone())
        policy = dict(conn.execute("SELECT * FROM restart_policy WHERE id=1").fetchone())
        return {
            "舱体投影": pods,
            "配额": quota,
            "重启策": policy,
            "缺口": gap_svc.gap_view(conn),
        }


@router.get("/对读/缺口")
def gap_view():
    with db() as conn:
        return gap_svc.gap_view(conn)


class ManualBucketIn(BaseModel):
    gap_count: int = Field(ge=0)
    expected_version: int | None = None


@router.post("/对读/缺口桶/手改")
def manual_bucket(body: ManualBucketIn):
    with db() as conn:
        try:
            with tx(conn):
                return gap_svc.manual_set_bucket(
                    conn, body.gap_count, expected_version=body.expected_version
                )
        except (gap_svc.GapInvalid, gap_svc.GapConflict, gap_svc.GapNotFound) as exc:
            raise _gap_error(exc)


class ReconcileIn(BaseModel):
    expected_version: int | None = None


@router.post("/对读/缺口桶/纠偏")
def reconcile_bucket(body: ReconcileIn):
    with db() as conn:
        try:
            with tx(conn):
                return gap_svc.reconcile_bucket(conn, expected_version=body.expected_version)
        except (gap_svc.GapInvalid, gap_svc.GapConflict, gap_svc.GapNotFound) as exc:
            raise _gap_error(exc)


class SourceIn(BaseModel):
    source: str


@router.post("/对读/真源")
def set_source(body: SourceIn):
    with db() as conn:
        try:
            with tx(conn):
                return gap_svc.set_source(conn, body.source)
        except (gap_svc.GapInvalid, gap_svc.GapConflict) as exc:
            raise _gap_error(exc)

@router.get("/对读")
def align_view():
    out = _surface_align_impl()
    with db() as _sc:
        return probe_bucket_shade_panel.panel_align_overlay(probe_bucket_shade.overlay_overview(out, _sc), _sc)

