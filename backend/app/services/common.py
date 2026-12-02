from __future__ import annotations
from datetime import datetime, timezone


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def row_dict(row) -> dict:
    return dict(row) if row is not None else {}


# 开闸事件类型
EV_OPEN = "开闸"
EV_SUPERSEDE = "挤开"
EV_REJECT = "拒开"

# 事件结果
R_OK = "成功"
R_REJECT = "硬拒"


def record_gate_event(
    conn,
    *,
    device_id: int,
    event_type: str,
    contend: str,
    result: str,
    session_id: int | None = None,
    superseded_session_id: int | None = None,
    prior_session_id: int | None = None,
    detail: str = "",
) -> int:
    """在当前事务内追加一笔开闸事件，返回事件号。"""
    cur = conn.execute(
        """
        INSERT INTO gate_events(
          device_id, session_id, superseded_session_id, event_type,
          contend, prior_session_id, result, detail, at
        ) VALUES (?,?,?,?,?,?,?,?,?)
        """,
        (
            device_id,
            session_id,
            superseded_session_id,
            event_type,
            contend,
            prior_session_id,
            result,
            detail,
            now_iso(),
        ),
    )
    return cur.lastrowid


def write_proj(conn, *, kind: str, ref_id: int, projection: str) -> None:
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        (kind, ref_id, projection, now_iso()),
    )
