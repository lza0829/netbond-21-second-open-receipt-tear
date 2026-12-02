"""核读廊读侧：争配结论从 gate_events 事件流复算，并与状态表/实时投影对拍。"""
from __future__ import annotations
from app.db import ACTIVE_GATE_STATES, CLOSED_GATE_STATES, CONTEND_REJECT, CONTEND_SUPERSEDE
from app.services.cred_lane import cred_binding_violations


def recompute_contention(conn, device_id: int) -> dict:
    """从事件流复算某设备的争配结论——题面要求的「从库复算」。

    依据每笔开闸事件的 result 与其引用的会话，给出后开成败与先开命运，
    并区分普通开闸（无先开）与争配（有先开）。
    """
    events = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM gate_events WHERE device_id=? ORDER BY id",
            (device_id,),
        ).fetchall()
    ]
    contention_rows = []
    for ev in events:
        if ev["event_type"] == "拒开":
            contention_rows.append(
                {
                    "gate_event_id": ev["id"],
                    "口径": CONTEND_REJECT,
                    "后开": "硬拒",
                    "后开会话": None,
                    "先开会话": ev["prior_session_id"],
                    "先开命运": "继续有效",
                    "result": ev["result"],
                    "at": ev["at"],
                    "detail": ev["detail"],
                }
            )
        elif ev["event_type"] == "挤开":
            contention_rows.append(
                {
                    "gate_event_id": ev["id"],
                    "口径": CONTEND_SUPERSEDE,
                    "后开": "成功",
                    "后开会话": ev["session_id"],
                    "先开会话": ev["superseded_session_id"],
                    "先开命运": "作废挤开",
                    "result": ev["result"],
                    "at": ev["at"],
                    "detail": ev["detail"],
                }
            )
        # 普通「开闸」（无先开）与「开闸失败」不产生争配行
    active = [
        dict(r)
        for r in conn.execute(
            "SELECT id, status FROM join_sessions WHERE device_id=? AND status IN (?,?) ORDER BY id",
            (device_id, *ACTIVE_GATE_STATES),
        ).fetchall()
    ]
    return {
        "device_id": device_id,
        "事件总数": len(events),
        "争配行": contention_rows,
        "当前开闸中会话": active,
        "开闸中条数": len(active),
    }


def rebuild_gate_projections(conn, device_id: int | None = None) -> list[dict]:
    """从事件流重建争配投影行（不写库，供对拍）。"""
    sql = "SELECT * FROM gate_events"
    args: tuple = ()
    if device_id is not None:
        sql += " WHERE device_id=?"
        args = (device_id,)
    sql += " ORDER BY id"
    out = []
    for ev in conn.execute(sql, args).fetchall():
        ev = dict(ev)
        if ev["event_type"] == "拒开":
            out.append(
                {
                    "kind": "争配",
                    "ref_id": ev["id"],
                    "projection": (
                        f"互斥拒开·后开硬拒·先开会话{ev['prior_session_id']}继续"
                    ),
                }
            )
        elif ev["event_type"] == "挤开":
            out.append(
                {
                    "kind": "争配",
                    "ref_id": ev["id"],
                    "projection": (
                        f"挤开先开·新会话{ev['session_id']}·"
                        f"旧会话{ev['superseded_session_id']}作废"
                    ),
                }
            )
    return out


def live_gate_projections(conn, device_id: int | None = None) -> list[dict]:
    """读取实时核读廊里的争配投影行。"""
    sql = "SELECT kind, ref_id, projection FROM verify_proj WHERE kind='争配'"
    args: tuple = ()
    if device_id is not None:
        # ref_id 存的是 gate_events.id，需要先圈出本设备事件
        ids = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM gate_events WHERE device_id=?", (device_id,)
            ).fetchall()
        ]
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        sql += f" AND ref_id IN ({placeholders})"
        args = tuple(ids)
    sql += " ORDER BY id"
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def consistency_violations(conn) -> list[dict]:
    """跨表互证：配网闸 / 凭证匣 / 事件流 / 核读廊对不上即报。"""
    problems: list[dict] = []

    # 1) 每设备至多一条开闸中（开闸中/握手中）会话——双会话并行账必触
    dup_rows = conn.execute(
        """
        SELECT device_id, COUNT(*) AS c
        FROM join_sessions
        WHERE status IN (?,?)
        GROUP BY device_id HAVING c > 1
        """,
        ACTIVE_GATE_STATES,
    ).fetchall()
    for r in dup_rows:
        problems.append(
            {"检查": "单设备单开闸", "设备": r["device_id"], "问题": f"存在{r['c']}条并行开闸中会话"}
        )

    # 2) 有效凭证不得挂在已中止的会话上（已挤开/已回退/已关闸/握手失败）。
    #    握手满步成功入网的会话是正常收口，设备此后仍持这张凭证，不算串账。
    bad_cred = conn.execute(
        """
        SELECT c.id AS cred_id, c.session_id, s.status AS sstatus
        FROM credentials c
        JOIN join_sessions s ON s.id = c.session_id
        WHERE c.status='有效' AND s.status NOT IN (?,?,?)
        """,
        (*ACTIVE_GATE_STATES, "已入网"),
    ).fetchall()
    for r in bad_cred:
        problems.append(
            {
                "检查": "凭证归属",
                "凭证": r["cred_id"],
                "问题": f"有效凭证挂在收口会话{r['session_id']}({r['sstatus']})",
            }
        )

    # 3) 每条挤开事件：旧会话必须已收口为已挤开；新会话必须真实存在；
    #    链式挤开下中间的新会话会被后续挤开再作废（也是已挤开），属正常，
    #    真正的腐败是「被挤开的会话竟然还开闸中」或新会话行消失。
    for ev in conn.execute(
        "SELECT * FROM gate_events WHERE event_type='挤开' ORDER BY id"
    ).fetchall():
        old = conn.execute(
            "SELECT status, device_id FROM join_sessions WHERE id=?",
            (ev["superseded_session_id"],),
        ).fetchone()
        new = conn.execute(
            "SELECT status, device_id FROM join_sessions WHERE id=?", (ev["session_id"],)
        ).fetchone()
        if not old or old["status"] != "已挤开":
            problems.append(
                {"检查": "挤开收口", "事件": ev["id"], "问题": "被挤开的先开会话未置已挤开"}
            )
        if not new:
            problems.append(
                {"检查": "挤开新会话", "事件": ev["id"], "问题": "挤开产生的新会话行不存在"}
            )
        elif new["status"] == "已挤开":
            # 链式挤开下中间的新会话被后续再挤开，属正常
            pass
        elif new["status"] not in ACTIVE_GATE_STATES + CLOSED_GATE_STATES:
            problems.append(
                {"检查": "挤开新会话", "事件": ev["id"], "问题": f"新会话状态异常：{new['status']}"}
            )
        # 旧凭证不得改挂新会话
        leaked = conn.execute(
            "SELECT id FROM credentials WHERE session_id=? AND id IN "
            "(SELECT id FROM credentials WHERE session_id=?)",
            (ev["session_id"], ev["superseded_session_id"]),
        ).fetchall()
        if leaked:
            problems.append(
                {"检查": "旧证归属", "事件": ev["id"], "问题": "旧会话凭证被误挂到新会话"}
            )

    # 任何仍开闸中的会话，都绝不能出现在某笔事件的「被挤开」引用里（全局查一次）
    leaked_active = conn.execute(
        "SELECT DISTINCT s.id FROM join_sessions s JOIN gate_events e "
        "ON e.superseded_session_id = s.id WHERE s.status IN (?,?)",
        ACTIVE_GATE_STATES,
    ).fetchall()
    if leaked_active:
        problems.append(
            {"检查": "挤开即收口",
             "问题": f"被挤开会话仍处开闸中：{[r['id'] for r in leaked_active]}"}
        )

    # 4) 事件流复算的争配投影必须与实时核读廊逐行一致
    rebuilt = {(r["kind"], r["ref_id"], r["projection"]) for r in rebuild_gate_projections(conn)}
    live = {(r["kind"], r["ref_id"], r["projection"]) for r in live_gate_projections(conn)}
    if rebuilt != live:
        problems.append(
            {
                "检查": "投影对拍",
                "问题": "事件流复算与核读廊实时争配行不一致",
                "仅事件流有": sorted(rebuilt - live),
                "仅核读廊有": sorted(live - rebuilt),
            }
        )

    # 5) 拒开口径下，核读廊不得出现第二条「开闸中」会话投影（由检查1已覆盖，
    #    这里再就事件流断言：拒开事件不得带新会话号）
    for ev in conn.execute("SELECT * FROM gate_events WHERE event_type='拒开'").fetchall():
        if ev["session_id"] is not None:
            problems.append(
                {"检查": "拒开无新会话", "事件": ev["id"], "问题": "拒开事件竟挂了新会话号"}
            )

    # 6) 回执与核读廊上写着的凭证号，逐条按匣内绑定核对（只报告，不抹字）
    problems.extend(cred_binding_violations(conn))

    # 7) 同一张已下发的证不得被两笔会话同时握成功：任一凭证的成功回执只能来自一个会话
    for r in conn.execute(
        "SELECT cred_id, COUNT(DISTINCT session_id) AS c FROM handshake_steps "
        "WHERE cred_id IS NOT NULL AND result='通过' "
        "GROUP BY cred_id HAVING c > 1"
    ).fetchall():
        problems.append(
            {
                "检查": "一证一握",
                "凭证": r["cred_id"],
                "问题": f"同一张凭证被{r['c']}笔会话握手成功",
            }
        )
    return problems
