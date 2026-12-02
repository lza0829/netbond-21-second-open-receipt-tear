from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH

# 开闸型（未收口）会话状态：争配互斥只认这两个
ACTIVE_GATE_STATES = ("开闸中", "握手中")
# 收口态，一律不得再推进握手 / 再下发
CLOSED_GATE_STATES = ("已关闸", "已回退", "已挤开", "握手失败", "已入网")
# 争配拨杆仅有的两档口径
CONTEND_REJECT = "互斥拒开"
CONTEND_SUPERSEDE = "挤开先开"
CONTEND_VALUES = (CONTEND_REJECT, CONTEND_SUPERSEDE)


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db():
    """普通写事务：BEGIN IMMEDIATE 立即拿写锁，把同设备争用串行化。"""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS devices (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          serial TEXT NOT NULL UNIQUE,
          join_state TEXT NOT NULL DEFAULT '待入网',
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS join_sessions (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT '开闸中',
          window_sec INTEGER NOT NULL DEFAULT 120,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS credentials (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          session_id INTEGER,
          ssid TEXT NOT NULL,
          token_ver INTEGER NOT NULL DEFAULT 1,
          status TEXT NOT NULL DEFAULT '有效',
          issued_at TEXT NOT NULL,
          revoked_at TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS handshake_steps (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL,
          step_no INTEGER NOT NULL,
          result TEXT NOT NULL,
          at TEXT NOT NULL,
          detail TEXT,
          cred_id INTEGER,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id),
          FOREIGN KEY(cred_id) REFERENCES credentials(id)
        );
        CREATE TABLE IF NOT EXISTS rollback_marks (
          id INTEGER PRIMARY KEY,
          session_id INTEGER,
          device_id INTEGER,
          kind TEXT NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          watermark TEXT,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS online_lamps (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL UNIQUE,
          lamp TEXT NOT NULL DEFAULT '熄',
          updated_at TEXT NOT NULL,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS rotate_jobs (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          old_cred_id INTEGER,
          new_cred_id INTEGER,
          status TEXT NOT NULL DEFAULT '在途',
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS verify_proj (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref_id INTEGER NOT NULL,
          projection TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS join_rules (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          window_sec INTEGER NOT NULL DEFAULT 120,
          contend TEXT NOT NULL DEFAULT '互斥拒开',
          rollback_default TEXT NOT NULL DEFAULT '收回凭证',
          rotate_policy TEXT NOT NULL DEFAULT '旧证即废'
        );

        -- 开闸事件流：争配结论的唯一复算源（拒开/挤开/失败都逐笔留痕）
        CREATE TABLE IF NOT EXISTS gate_events (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          session_id INTEGER,
          superseded_session_id INTEGER,
          event_type TEXT NOT NULL,           -- 开闸 / 挤开 / 拒开 / 开闸失败
          contend TEXT NOT NULL,             -- 落账时拨杆口径
          prior_session_id INTEGER,
          result TEXT NOT NULL,              -- 成功 / 硬拒 / 失败回滚
          detail TEXT,
          at TEXT NOT NULL,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );

        -- 测试/演练用故障注入开关（生产默认全空）
        CREATE TABLE IF NOT EXISTS fault_switches (
          name TEXT PRIMARY KEY,
          enabled INTEGER NOT NULL DEFAULT 0,
          note TEXT
        );
        """
    )
    # 旧库迁移：历史「允许并行」是双会话并行账，统一收成新口径「挤开先开」
    row = conn.execute("SELECT contend FROM join_rules WHERE id=1").fetchone()
    if row is not None and row["contend"] not in CONTEND_VALUES:
        conn.execute(
            "UPDATE join_rules SET contend=? WHERE id=1",
            (CONTEND_SUPERSEDE,),
        )
    # 老库 rollback_marks 补列（SQLite 无 IF NOT EXISTS 加列，先探测）
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(rollback_marks)").fetchall()}
    if "device_id" not in cols:
        conn.execute("ALTER TABLE rollback_marks ADD COLUMN device_id INTEGER")
    if "watermark" not in cols:
        conn.execute("ALTER TABLE rollback_marks ADD COLUMN watermark TEXT")
    # 老库 handshake_steps 补列：回执写明的凭证号（与 detail 文字并行留痕）
    step_cols = {r["name"] for r in conn.execute("PRAGMA table_info(handshake_steps)").fetchall()}
    if "cred_id" not in step_cols:
        conn.execute("ALTER TABLE handshake_steps ADD COLUMN cred_id INTEGER")
