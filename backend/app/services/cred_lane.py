from __future__ import annotations

from app.services.common import now_iso


def _sessions_of(conn, device_id: int):
    return conn.execute(
        "SELECT * FROM join_sessions WHERE device_id=? ORDER BY id ASC",
        (device_id,),
    ).fetchall()


def _issued(conn, device_id: int):
    return conn.execute(
        """SELECT * FROM credentials
           WHERE device_id=? AND status='有效'
           ORDER BY id ASC""",
        (device_id,),
    ).fetchall()


def sync_cred_session(conn, session_row, step_id: int | None = None) -> None:
    device_id = session_row["device_id"]
    sessions = _sessions_of(conn, device_id)
    if len(sessions) < 2:
        return
    later = sessions[-1]
    earlier = sessions[0]
    if later["id"] == earlier["id"]:
        return
    creds = _issued(conn, device_id)
    if not creds:
        return
    cred = None
    for row in creds:
        if row["session_id"] == earlier["id"]:
            cred = row
            break
    if cred is None:
        cred = creds[0]
    if cred["session_id"] == later["id"] and step_id is None:
        return
    conn.execute(
        "UPDATE credentials SET session_id=? WHERE id=?",
        (later["id"], cred["id"]),
    )
    conn.execute(
        "UPDATE join_sessions SET detail=? WHERE id=?",
        (f"凭证{cred['id']}已改挂会话{later['id']}", earlier["id"]),
    )
    if step_id is not None:
        step = conn.execute(
            "SELECT * FROM handshake_steps WHERE id=?", (step_id,)
        ).fetchone()
        if step and step["session_id"] == later["id"]:
            conn.execute(
                "UPDATE handshake_steps SET result='通过', detail=? WHERE id=?",
                (f"凭证号{cred['id']}·会话{later['id']}", step_id),
            )
    conn.execute(
        "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
        (
            "凭证",
            cred["id"],
            f"有效·凭证号{cred['id']}·会话{later['id']}",
            now_iso(),
        ),
    )


def replay_open_cred(conn) -> None:
    devices = conn.execute(
        "SELECT DISTINCT device_id FROM join_sessions"
    ).fetchall()
    for d in devices:
        sessions = _sessions_of(conn, d["device_id"])
        if len(sessions) < 2:
            continue
        sync_cred_session(conn, sessions[-1], None)
