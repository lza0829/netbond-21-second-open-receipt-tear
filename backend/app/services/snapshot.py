"""水位快照：半截挤开失败后，用来证明库已退到「再点开闸前」。

只从库表读数，不落任何东西；对比两帧快照即可得出水位是否一致。
"""
from __future__ import annotations


def take_watermark(conn, device_id: int) -> dict:
    sessions = [
        dict(r)
        for r in conn.execute(
            "SELECT id, device_id, status, window_sec, opened_at, closed_at, detail "
            "FROM join_sessions WHERE device_id=? ORDER BY id",
            (device_id,),
        ).fetchall()
    ]
    creds = [
        dict(r)
        for r in conn.execute(
            "SELECT id, device_id, session_id, ssid, token_ver, status, issued_at, revoked_at "
            "FROM credentials WHERE device_id=? ORDER BY id",
            (device_id,),
        ).fetchall()
    ]
    marks = [
        dict(r)
        for r in conn.execute(
            "SELECT id, session_id, device_id, kind, note, watermark "
            "FROM rollback_marks WHERE device_id=? ORDER BY id",
            (device_id,),
        ).fetchall()
    ]
    device = conn.execute(
        "SELECT id, name, serial, join_state, note FROM devices WHERE id=?",
        (device_id,),
    ).fetchone()
    gate_max = conn.execute(
        "SELECT COALESCE(MAX(id),0) AS m FROM gate_events WHERE device_id=?",
        (device_id,),
    ).fetchone()["m"]
    proj_max = conn.execute("SELECT COALESCE(MAX(id),0) AS m FROM verify_proj").fetchone()["m"]
    return {
        "device_id": device_id,
        "device": dict(device) if device else None,
        "sessions": sessions,
        "credentials": creds,
        "rollback_marks": marks,
        "gate_events_max_id": gate_max,
        "verify_proj_max_id": proj_max,
    }


def watermark_equal(a: dict, b: dict, *, ignore_marks: bool = False) -> bool:
    """比较两帧水位。回退痕由独立事务补记时，可忽略 marks 单独说明。"""
    keys = ("device", "sessions", "credentials", "gate_events_max_id", "verify_proj_max_id")
    if not all(a[k] == b[k] for k in keys):
        return False
    if not ignore_marks and a["rollback_marks"] != b["rollback_marks"]:
        return False
    return True
