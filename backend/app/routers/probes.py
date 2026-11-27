from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, tx
from app.services import gap as gap_svc
from app.services.common import rows
from app.services import probe_bucket_shade

router = APIRouter(tags=["探针灯"])


class ProbePatch(BaseModel):
    # fail_streak 是唯一的写入语义来源；color 可给可不给，给了必须与连击推导一致。
    fail_streak: int | None = None
    color: str | None = None


@router.get("/探针")
def list_probes():
    with db() as conn:
        return rows(
            conn.execute(
                """
                SELECT pr.*, p.name AS pod_name
                FROM probes pr JOIN pods p ON p.id = pr.pod_id
                ORDER BY pr.pod_id
                """
            )
        )


def _surface_probe_impl(pod_id: int, body: ProbePatch):
    with db() as conn:
        try:
            with tx(conn):
                return gap_svc.apply_probe_change(
                    conn, pod_id, fail_streak=body.fail_streak, color=body.color
                )
        except gap_svc.GapNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except gap_svc.GapInvalid as exc:
            raise HTTPException(status_code=400, detail=str(exc))

@router.post("/探针/{pod_id}")
def set_probe(pod_id: int, body: ProbePatch):
    out = _surface_probe_impl(pod_id, body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return probe_bucket_shade.after_probe(_sc, out)

