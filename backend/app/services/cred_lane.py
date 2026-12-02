"""凭证归属：下发即绑定，绑定此后只读。

归属的唯一事实是 credentials.session_id —— 下发那一刻写下的会话号。
任何读侧刷新（凭证匣 / 核读廊）、握手推进、服务重启都不得改挂；
也绝不从别的会话、别的设备借一张已经下发的证来充数。
"""
from __future__ import annotations

import re

# 回执/投影里凭证号与会话号并排成对时使用的写法：凭证号7·会话3
_RECEIPT_RE = re.compile(r"凭证号(\d+)·会话(\d+)")


def _field(row, key):
    """sqlite3.Row 与 dict 都能读；列不存在时返回 None。"""
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def bound_cred(conn, session_row):
    """本会话自己名下、仍有效的凭证；没有就是 None（绝不借用别人的证）。"""
    return conn.execute(
        "SELECT * FROM credentials "
        "WHERE session_id=? AND device_id=? AND status='有效' "
        "ORDER BY id DESC LIMIT 1",
        (session_row["id"], session_row["device_id"]),
    ).fetchone()


def receipt_cred_id(step):
    """回执写明的凭证号：优先结构化 cred_id 列，其次解析历史 detail 文本。"""
    cid = _field(step, "cred_id")
    if cid is not None:
        return int(cid)
    m = _RECEIPT_RE.search(_field(step, "detail") or "")
    return int(m.group(1)) if m else None


def _cred(conn, cred_id: int):
    return conn.execute(
        "SELECT id, session_id, device_id, status FROM credentials WHERE id=?",
        (cred_id,),
    ).fetchone()


def cred_binding_violations(conn) -> list[dict]:
    """把回执 / 核读廊上写着的凭证号，逐条拿回凭证匣按绑定核对。

    对不上的只报告、绝不悄悄抹掉廊上的字：读侧要能和匣里的绑定一起看。
    """
    problems: list[dict] = []

    # 1) 握手回执：写进哪一笔会话，就必须是该会话名下绑定的那张证
    for step in conn.execute(
        "SELECT id, session_id, cred_id, detail FROM handshake_steps ORDER BY id"
    ).fetchall():
        cid = receipt_cred_id(step)
        if cid is None:
            continue
        structured = _field(step, "cred_id")
        text = _RECEIPT_RE.search(_field(step, "detail") or "")
        if structured is not None and text is not None and int(text.group(1)) != int(structured):
            problems.append(
                {
                    "检查": "回执凭证归属",
                    "步号": step["id"],
                    "问题": f"回执结构化凭证号{structured}与文字凭证号{text.group(1)}不一致",
                }
            )
        cred = _cred(conn, cid)
        if cred is None:
            problems.append(
                {
                    "检查": "回执凭证归属",
                    "步号": step["id"],
                    "问题": f"回执引用不存在的凭证{cid}",
                }
            )
        elif cred["session_id"] != step["session_id"]:
            problems.append(
                {
                    "检查": "回执凭证归属",
                    "步号": step["id"],
                    "问题": (
                        f"回执把凭证{cid}（匣内绑会话{cred['session_id']}）"
                        f"写进会话{step['session_id']}"
                    ),
                }
            )

    # 2) 核读廊「凭证」投影：文字里的凭证号/会话号对必须与匣内绑定一致
    for proj in conn.execute(
        "SELECT id, ref_id, projection FROM verify_proj WHERE kind='凭证' ORDER BY id"
    ).fetchall():
        m = _RECEIPT_RE.search(proj["projection"] or "")
        if not m:
            continue
        cid, sess = int(m.group(1)), int(m.group(2))
        if proj["ref_id"] != cid:
            problems.append(
                {
                    "检查": "廊上凭证归属",
                    "投影": proj["id"],
                    "问题": f"投影引用号{proj['ref_id']}与文字凭证号{cid}不一致",
                }
            )
        cred = _cred(conn, cid)
        if cred is None:
            problems.append(
                {
                    "检查": "廊上凭证归属",
                    "投影": proj["id"],
                    "问题": f"廊上引用不存在的凭证{cid}",
                }
            )
        elif cred["session_id"] != sess:
            problems.append(
                {
                    "检查": "廊上凭证归属",
                    "投影": proj["id"],
                    "问题": (
                        f"廊上把凭证{cid}写成会话{sess}，"
                        f"匣内绑定为会话{cred['session_id']}"
                    ),
                }
            )

    # 3) 凭证不得跨设备挂到别的设备的会话上
    for row in conn.execute(
        "SELECT c.id AS cred_id, c.device_id AS cred_dev, c.session_id, s.device_id AS sess_dev "
        "FROM credentials c JOIN join_sessions s ON s.id=c.session_id "
        "WHERE s.device_id != c.device_id"
    ).fetchall():
        problems.append(
            {
                "检查": "凭证跨设备",
                "凭证": row["cred_id"],
                "问题": (
                    f"凭证属设备{row['cred_dev']}，却挂在设备{row['sess_dev']}"
                    f"的会话{row['session_id']}"
                ),
            }
        )

    return problems
