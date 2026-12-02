"""配网闸开闸服务：争配两档口径都在这一个写事务里收口。"""
from __future__ import annotations
from app.db import (
    ACTIVE_GATE_STATES,
    CONTEND_REJECT,
    CONTEND_SUPERSEDE,
    CONTEND_VALUES,
    db,
)
from app.services.common import (
    EV_OPEN,
    EV_REJECT,
    EV_SUPERSEDE,
    R_OK,
    R_REJECT,
    now_iso,
    record_gate_event,
    write_proj,
)
from app.services.faults import FAULT_SUPERSEDE_CRASH, InjectedFault, is_on
from app.services.snapshot import take_watermark


class GateError(Exception):
    """业务拒绝（409 等）。拒开事件已在库内提交，committed 带事件号供读侧复算。"""

    def __init__(self, status_code: int, message: str, *, committed: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.committed = committed or {}


class GateCrash(Exception):
    """半截故障（500），事务已回滚，回退痕已由独立事务补记。"""

    def __init__(self, message: str, *, rollback_mark: dict | None = None, watermark: dict | None = None):
        super().__init__(message)
        self.status_code = 500
        self.message = message
        self.rollback_mark = rollback_mark or {}
        self.watermark = watermark or {}


def _write_rollback_mark(device_id: int, note: str, watermark: dict, session_id: int | None) -> dict:
    """独立事务补记回退痕——失败事务已回滚，绝不能在同一事务里写。"""
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO rollback_marks(session_id, device_id, kind, at, note, watermark) "
            "VALUES (?,?,?,?,?,?)",
            (session_id, device_id, "挤开半截回退", now_iso(), note,
             f"gate_max={watermark['gate_events_max_id']};proj_max={watermark['verify_proj_max_id']}"),
        )
        mark_id = cur.lastrowid
        return dict(conn.execute("SELECT * FROM rollback_marks WHERE id=?", (mark_id,)).fetchone())


def open_gate(device_id: int, window_sec: int | None = None) -> dict:
    """开闸。成功返回新会话；拒开抛 GateError（事件已提交）；半截故障抛 GateCrash（已回滚）。"""
    # 点击前水位在写事务外先取一帧（只读，不抢写锁）
    with db() as probe:
        device = probe.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if not device:
            raise GateError(404, "设备不存在")
        if device["join_state"] == "已撤":
            raise GateError(409, "已撤设备不可开闸")
        before = take_watermark(probe, device_id)
        rules = probe.execute("SELECT * FROM join_rules WHERE id=1").fetchone()
        contend = rules["contend"] if rules else CONTEND_REJECT
        if contend not in CONTEND_VALUES:
            contend = CONTEND_REJECT
        win = window_sec or (rules["window_sec"] if rules else 120)
        crash_on_supersede = is_on(probe, FAULT_SUPERSEDE_CRASH)

    reject_info: dict | None = None
    new_row: dict | None = None
    prior_id: int | None = None

    # 单写事务串行化争用：BEGIN IMMEDIATE 后再查先开，杜绝双人同开双花。
    # 注意：拒开不在事务内抛错，否则会被 db() 当异常回滚、丢掉拒开事件。
    try:
        with db() as conn:
            prior = conn.execute(
                "SELECT * FROM join_sessions WHERE device_id=? AND status IN (?,?) ORDER BY id DESC",
                (device_id, *ACTIVE_GATE_STATES),
            ).fetchone()
            prior_id = prior["id"] if prior else None

            # 第一档：后开硬拒，先开继续。拒开事件 + 争配投影随本事务正常提交。
            if prior is not None and contend == CONTEND_REJECT:
                ev_id = record_gate_event(
                    conn,
                    device_id=device_id,
                    event_type=EV_REJECT,
                    contend=contend,
                    result=R_REJECT,
                    prior_session_id=prior_id,
                    detail=f"先开会话{prior_id}仍有效，后开硬拒",
                )
                write_proj(
                    conn,
                    kind="争配",
                    ref_id=ev_id,
                    projection=f"互斥拒开·后开硬拒·先开会话{prior_id}继续",
                )
                reject_info = {
                    "gate_event_id": ev_id,
                    "rejected": True,
                    "prior_session_id": prior_id,
                    "contend": contend,
                }
            else:
                # 第二档：后开成功并挤作废先开（同一事务原子完成）
                superseded_id = None
                if prior is not None and contend == CONTEND_SUPERSEDE:
                    superseded_id = prior_id
                    conn.execute(
                        "UPDATE join_sessions SET status='已挤开', closed_at=?, detail=? WHERE id=?",
                        (now_iso(), f"被新会话挤开（后开口径={CONTEND_SUPERSEDE}）", prior_id),
                    )
                    # 先开的有效凭证随旧会话收回；凭证行仍挂旧会话，绝不改挂
                    conn.execute(
                        "UPDATE credentials SET status='已收回', revoked_at=? "
                        "WHERE session_id=? AND status='有效'",
                        (now_iso(), prior_id),
                    )
                    # 故障注入点：旧会话已作废、新会话尚未插入 → 整笔回滚
                    if crash_on_supersede:
                        raise InjectedFault("挤开半截崩：故障注入，触发整事务回滚")

                cur = conn.execute(
                    "INSERT INTO join_sessions(device_id, status, window_sec, opened_at, detail) "
                    "VALUES (?,?,?,?,?)",
                    (device_id, "开闸中", win, now_iso(), "配网窗已开"),
                )
                new_id = cur.lastrowid
                conn.execute(
                    "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                    ("会话", new_id, f"开闸中·窗{win}s", now_iso()),
                )

                if superseded_id is not None:
                    ev_id = record_gate_event(
                        conn,
                        device_id=device_id,
                        event_type=EV_SUPERSEDE,
                        contend=contend,
                        result=R_OK,
                        session_id=new_id,
                        superseded_session_id=superseded_id,
                        prior_session_id=prior_id,
                        detail=f"新会话{new_id}挤开旧会话{superseded_id}",
                    )
                    write_proj(
                        conn,
                        kind="争配",
                        ref_id=ev_id,
                        projection=f"挤开先开·新会话{new_id}·旧会话{superseded_id}作废",
                    )
                else:
                    record_gate_event(
                        conn,
                        device_id=device_id,
                        event_type=EV_OPEN,
                        contend=contend,
                        result=R_OK,
                        session_id=new_id,
                        prior_session_id=None,
                        detail="空闲开闸，无先开",
                    )
                new_row = dict(conn.execute("SELECT * FROM join_sessions WHERE id=?", (new_id,)).fetchone())
        # —— 事务在此已提交 ——
        if reject_info is not None:
            raise GateError(409, "已有开闸会话，互斥拒开", committed=reject_info)
        return new_row

    except GateError:
        raise
    except InjectedFault as exc:
        # 事务已随 with 退出回滚到点击前；独立事务补回退痕
        mark = _write_rollback_mark(
            device_id,
            note=str(exc),
            watermark=before,
            session_id=prior_id if prior_id else None,
        )
        raise GateCrash(
            "挤开半截失败，事务已回滚到再点开闸前",
            rollback_mark=mark,
            watermark=before,
        ) from exc
