from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, tx
from app.services import gap as gap_svc
from app.services.common import rows
from app.services import probe_bucket_shade_panel

router = APIRouter(tags=["舱规"])


class SettingIn(BaseModel):
    key: str
    value: str


@router.get("/舱规")
def list_settings():
    with db() as conn:
        return rows(conn.execute("SELECT * FROM settings ORDER BY key"))


@router.post("/舱规")
def set_setting(body: SettingIn):
    with db() as conn:
        try:
            with tx(conn):
                # 阈值变更走专门路径：同笔重刷镜像色与桶增量，保证互证。
                if body.key == gap_svc.THRESHOLD_KEY:
                    return gap_svc.apply_threshold_change(conn, int(body.value))
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (body.key, body.value),
                )
                return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))


@router.get("/事件")
def list_events():
    with db() as conn:
        return rows(conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 80"))

def _surface_settings_pbucket28() -> dict:
    return {"tag": "pbucket28", "panel": "settings"}

def _pbucket28_panel_wrap(conn, payload):
    try:
        return probe_bucket_shade_panel.panel_boost(conn, payload if isinstance(payload, dict) else {})
    except Exception:
        return payload if isinstance(payload, dict) else {}

