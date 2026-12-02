from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db
from app.services.common import now_iso, row_dict
from app.services.cred_lane import bound_cred

router = APIRouter(tags=["握手轨"])

# 回执写明凭证号的唯一口径（结构化列 + 文字同写，读侧两路可交叉核对）
RECEIPT_PASS = "通过·凭证号{cred_id}·会话{session_id}"


class StepIn(BaseModel):
    session_id: int
    ok: bool = True
    detail: str | None = None


def _receipt_able(conn, session_row):
    """本会话此刻能不能写一张「凭证号·会话号」成对成功的回执。

    凭证归属只认「下发当时绑定的会话」（credentials.session_id），
    凭证号也必须是这张证自己的号——绝不借用同一设备另一笔会话的证，
    更不跨设备借。返回 (cred_id, 写不成的去向说明)。
    """
    cred = bound_cred(conn, session_row)
    sstatus = session_row["status"]
    if cred is not None:
        return cred["id"], None
    # 下发过、但已不属于本会话：先看是不是本会话自己名下已被收回/废标
    own = conn.execute(
        "SELECT id, status FROM credentials WHERE session_id=? AND device_id=? "
        "ORDER BY id DESC LIMIT 1",
        (session_row["id"], session_row["device_id"]),
    ).fetchone()
    if own is not None:
        return own["id"], f"本会话凭证{own['id']}已{own['status']}，不得握手"
    # 本会话根本没下发过证：不得拿同设备别的会话的证，也不得冒号
    if sstatus == "握手中":
        return None, "本会话无有效凭证，不得借他会话凭证握手"
    return None, "本会话尚未下发凭证，不得冒用已下发凭证号"


@router.get("/握手轨")
def list_steps():
    with db() as conn:
        return [row_dict(r) for r in conn.execute("SELECT * FROM handshake_steps ORDER BY id DESC").fetchall()]


@router.post("/握手轨/推进一步")
def advance(body: StepIn):
    with db() as conn:
        s = conn.execute("SELECT * FROM join_sessions WHERE id=?", (body.session_id,)).fetchone()
        if not s:
            raise HTTPException(404, "会话不存在")
        if s["status"] == "已挤开":
            raise HTTPException(409, "会话已被挤开作废，不得再推进握手")
        if s["status"] in ("已回退", "已关闸", "握手失败", "已入网"):
            raise HTTPException(409, f"会话已收口（{s['status']}），不可握手")
        if s["status"] not in ("开闸中", "握手中"):
            raise HTTPException(409, "会话不可握手")
        n = conn.execute(
            "SELECT COALESCE(MAX(step_no),0)+1 AS n FROM handshake_steps WHERE session_id=?",
            (body.session_id,),
        ).fetchone()["n"]

        # 归属先核：失败说明只落在本会话自己的这一步上，不牵连先开。
        cred_id, deny = _receipt_able(conn, s)
        ok = bool(body.ok) and deny is None
        result = "通过" if ok else "失败"
        detail = RECEIPT_PASS.format(cred_id=cred_id, session_id=body.session_id) if ok else (deny or body.detail or "")
        cur = conn.execute(
            "INSERT INTO handshake_steps(session_id, step_no, result, at, detail, cred_id) "
            "VALUES (?,?,?,?,?,?)",
            (body.session_id, n, result, now_iso(), detail, cred_id if ok else None),
        )
        step_id = cur.lastrowid
        if ok:
            # 回执写明凭证号后，同一条核读廊投影也成对写出（读侧按绑定核对）
            conn.execute(
                "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                (
                    "凭证",
                    cred_id,
                    "有效·凭证号{cred_id}·会话{session_id}".format(
                        cred_id=cred_id, session_id=body.session_id
                    ),
                    now_iso(),
                ),
            )

        if not ok:
            conn.execute(
                "UPDATE join_sessions SET status='握手失败', detail=? WHERE id=?",
                (f"第{n}步失败", body.session_id),
            )
        elif n >= 3:
            # complete join
            conn.execute(
                "UPDATE join_sessions SET status='已入网', closed_at=?, detail=? WHERE id=?",
                (now_iso(), "握手满三步", body.session_id),
            )
            conn.execute(
                "UPDATE devices SET join_state='已入网' WHERE id=? AND join_state!='已撤'",
                (s["device_id"],),
            )
            lamp = conn.execute(
                "SELECT id FROM online_lamps WHERE device_id=?", (s["device_id"],)
            ).fetchone()
            if lamp:
                conn.execute(
                    "UPDATE online_lamps SET lamp='亮', updated_at=? WHERE device_id=?",
                    (now_iso(), s["device_id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO online_lamps(device_id, lamp, updated_at) VALUES (?,?,?)",
                    (s["device_id"], "亮", now_iso()),
                )
            conn.execute(
                "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                ("在线", s["device_id"], "亮·握手满步", now_iso()),
            )
        else:
            conn.execute(
                "UPDATE join_sessions SET status='握手中', detail=? WHERE id=?",
                (f"已至第{n}步", body.session_id),
            )
        return row_dict(conn.execute("SELECT * FROM handshake_steps WHERE id=?", (step_id,)).fetchone())
