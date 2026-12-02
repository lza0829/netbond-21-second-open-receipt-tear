"""故障注入开关：仅用于验收夹具演练「半截挤开失败」。生产默认关闭。"""
from __future__ import annotations

# 挤开流程在「先开已作废、新会话未提交」之间注入故障，触发整事务回滚
FAULT_SUPERSEDE_CRASH = "挤开半截崩"


def is_on(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT enabled FROM fault_switches WHERE name=?", (name,)
    ).fetchone()
    return bool(row and row["enabled"])


def set_switch(conn, name: str, enabled: bool, note: str = "") -> None:
    conn.execute(
        """
        INSERT INTO fault_switches(name, enabled, note) VALUES (?,?,?)
        ON CONFLICT(name) DO UPDATE SET enabled=excluded.enabled, note=excluded.note
        """,
        (name, 1 if enabled else 0, note),
    )


class InjectedFault(RuntimeError):
    """模拟半截故障：抛出后由事务上下文整笔回滚。"""
