from __future__ import annotations
from fastapi import APIRouter
from pydantic import BaseModel
from app.db import db
from app.services.common import row_dict
from app.services.faults import FAULT_SUPERSEDE_CRASH
from app.services.projection import (
    consistency_violations,
    live_gate_projections,
    rebuild_gate_projections,
    recompute_contention,
)

router = APIRouter(tags=["核读廊"])


@router.get("/核读廊")
def list_proj():
    """只读。读侧刷新不得改任何凭证归属。"""
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM verify_proj ORDER BY id DESC LIMIT 80").fetchall()]


@router.get("/核读廊/摘要")
def summary():
    with db() as conn:
        devices = conn.execute("SELECT COUNT(*) AS c FROM devices WHERE join_state!='已撤'").fetchone()["c"]
        open_s = conn.execute(
            "SELECT COUNT(*) AS c FROM join_sessions WHERE status IN ('开闸中','握手中')"
        ).fetchone()["c"]
        valid_c = conn.execute("SELECT COUNT(*) AS c FROM credentials WHERE status='有效'").fetchone()["c"]
        lit = conn.execute("SELECT COUNT(*) AS c FROM online_lamps WHERE lamp='亮'").fetchone()["c"]
        return {
            "在册设备": devices,
            "开闸中会话": open_s,
            "有效凭证": valid_c,
            "在线灯亮": lit,
        }


@router.get("/核读廊/争配行")
def gate_event_rows():
    """开闸事件流整表：争配结论的复算源（前端事件流表用）。"""
    with db() as conn:
        return [
            row_dict(r)
            for r in conn.execute("SELECT * FROM gate_events ORDER BY id DESC LIMIT 120").fetchall()
        ]


@router.get("/核读廊/争配/{device_id}")
def contention(device_id: int):
    """从 gate_events 事件流复算某设备的争配结论（后开成败/先开命运）。"""
    with db() as conn:
        return recompute_contention(conn, device_id)


@router.get("/核读廊/争配/{device_id}/对拍")
def contention_diff(device_id: int):
    """事件流复算 vs 核读廊实时争配行，逐行对拍。"""
    with db() as conn:
        rebuilt = rebuild_gate_projections(conn, device_id)
        live = live_gate_projections(conn, device_id)
        return {
            "device_id": device_id,
            "事件流复算": rebuilt,
            "核读廊实时": live,
            "一致": rebuilt == live,
        }


@router.get("/核读廊/自检")
def self_check():
    """跨表互证：配网闸/凭证匣/事件流/核读廊对不上即列出问题。"""
    with db() as conn:
        problems = consistency_violations(conn)
        return {"通过": not problems, "问题": problems}


@router.get("/核读廊/凭证归属")
def cred_ownership():
    """凭证归属旁读：每张已下发的证，匣内绑定会话 vs 回执/廊上写着的会话。

    后开会话的回执行若出现先开的号，这里并排列出「回执写的」与「匣内绑定」，
    读侧一起看，不把廊上的字抹掉。
    """
    with db() as conn:
        rows = conn.execute(
            """
            SELECT c.id AS cred_id, c.device_id, c.session_id AS bound_session_id,
                   c.status, c.ssid,
                   s.status AS bound_session_status
            FROM credentials c
            LEFT JOIN join_sessions s ON s.id = c.session_id
            ORDER BY c.id
            """
        ).fetchall()
        out = []
        for r in rows:
            bound = r["bound_session_id"]
            steps = conn.execute(
                "SELECT id, session_id, step_no, result, detail FROM handshake_steps "
                "WHERE cred_id=? ORDER BY id",
                (r["cred_id"],),
            ).fetchall()
            projs = conn.execute(
                "SELECT id, projection FROM verify_proj WHERE kind='凭证' AND ref_id=? ORDER BY id",
                (r["cred_id"],),
            ).fetchall()
            receipt_sessions = sorted({s["session_id"] for s in steps})
            out.append(
                {
                    "凭证": r["cred_id"],
                    "设备": r["device_id"],
                    "SSID": r["ssid"],
                    "状态": r["status"],
                    "匣内绑定会话": bound,
                    "绑定会话状态": r["bound_session_status"],
                    "回执会话": receipt_sessions,
                    "回执": [row_dict(s) for s in steps],
                    "廊上投影": [row_dict(p) for p in projs],
                    "回执与绑定一致": all(s == bound for s in receipt_sessions),
                }
            )
        return out


class FaultIn(BaseModel):
    enabled: bool


@router.post("/核读廊/故障/挤开半截崩")
def toggle_fault(body: FaultIn):
    """验收演练用：开/关挤开半截故障注入。"""
    with db() as conn:
        from app.services.faults import set_switch
        set_switch(conn, FAULT_SUPERSEDE_CRASH, body.enabled, note="挤开流程中途崩，验整事务回滚")
        row = conn.execute("SELECT * FROM fault_switches WHERE name=?", (FAULT_SUPERSEDE_CRASH,)).fetchone()
        return row_dict(row)
