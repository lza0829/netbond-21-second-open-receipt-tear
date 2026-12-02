from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import now_iso, row_dict
from app.services.gate import GateCrash, GateError, open_gate

router = APIRouter(tags=["配网闸"])


class OpenIn(BaseModel):
    device_id: int
    window_sec: int | None = None


@router.get("/配网闸")
def list_sessions():
    with db() as conn:
        rows = conn.execute("SELECT * FROM join_sessions ORDER BY id DESC").fetchall()
        return [row_dict(r) for r in rows]


@router.post("/配网闸/开闸")
def open_session(body: OpenIn):
    try:
        return open_gate(body.device_id, body.window_sec)
    except GateError as e:
        # 409 硬拒：拒开事件已提交，committed 带事件号便于读侧复算
        raise HTTPException(e.status_code, e.message) from e
    except GateCrash as e:
        # 500 半截失败：事务已回滚，回退痕已补记
        raise HTTPException(
            e.status_code,
            {
                "message": e.message,
                "rollback_mark": e.rollback_mark,
                "watermark": e.watermark,
            },
        ) from e


@router.post("/配网闸/{session_id}/关闸")
def close_session(session_id: int):
    with db() as conn:
        s = conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "会话不存在")
        if s["status"] in ("已关闸", "已回退", "已挤开"):
            raise HTTPException(409, "会话已收口")
        conn.execute(
            "UPDATE join_sessions SET status='已关闸', closed_at=? WHERE id=?",
            (now_iso(), session_id),
        )
        return row_dict(conn.execute("SELECT * FROM join_sessions WHERE id=?", (session_id,)).fetchone())
