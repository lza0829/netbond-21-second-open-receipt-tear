"""验收夹具公共件：起真实 uvicorn（真 socket、真 sqlite 文件），
用独立 sqlite 连接从库复算，断言不靠接口自证。

每个脚本拿到的都是全新临时库，互不串账。
"""
from __future__ import annotations
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
VENV_PY = Path(__file__).resolve().parents[1] / ".venv" / "bin" / "python"

ACTIVE = ("开闸中", "握手中")
PASS = "PASS"
FAIL = "FAIL"
_SERIAL = {"n": 0}


def unique_serial(prefix: str) -> str:
    _SERIAL["n"] += 1
    return f"{prefix}-{os.getpid()}-{_SERIAL['n']}"


class Reporter:
    def __init__(self, title: str):
        self.title = title
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, bool(ok), detail))
        flag = PASS if ok else FAIL
        print(f"[{flag}] {name}" + (f"  —— {detail}" if detail and not ok else ""))
        return ok

    def summary(self) -> int:
        n_pass = sum(1 for _, ok, _ in self.results if ok)
        n_fail = len(self.results) - n_pass
        print(f"\n=== {self.title}：{n_pass} 通过 / {n_fail} 失败 / 共 {len(self.results)} 项 ===")
        return 1 if n_fail else 0


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="nb_gate_")
        self.db_path = os.path.join(self.tmp, "netbond.db")
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc = None

    def __enter__(self):
        self.start()
        return self

    def start(self):
        env = dict(os.environ, NETBOND_DB=self.db_path)
        self.proc = subprocess.Popen(
            [str(VENV_PY), "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"],
            cwd=str(BACKEND_DIR), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                r = httpx.get(self.base + "/api/健康", timeout=2)
                if r.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.2)
        self.stop()
        raise RuntimeError("uvicorn 起不来")

    def restart(self):
        """同一临时库文件，停服再拉起（验重启后归属不漂移）。"""
        self.stop()
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base, timeout=30)

    # —— 独立只读连接：从库复算，不走应用接口 ——
    def ro_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    # —— 独立写连接：仅测试造脏数据用（模拟「廊上写了别人的号」） ——
    def rw_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def exec_write(self, sql: str, args=()) -> None:
        with self.rw_conn() as conn:
            conn.execute(sql, args)

    def q(self, sql: str, args=()):
        with self.ro_conn() as conn:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()):
        rows = self.q(sql, args)
        return rows[0] if rows else None

    # —— 常用读侧复算 ——
    def active_sessions(self, device_id: int):
        return self.q(
            "SELECT * FROM join_sessions WHERE device_id=? AND status IN (?,?) ORDER BY id",
            (device_id, *ACTIVE),
        )

    def session(self, session_id: int):
        return self.one("SELECT * FROM join_sessions WHERE id=?", (session_id,))

    def creds(self, device_id: int):
        return self.q("SELECT * FROM credentials WHERE device_id=? ORDER BY id", (device_id,))

    def cred_binding(self, cred_id: int):
        row = self.one("SELECT session_id FROM credentials WHERE id=?", (cred_id,))
        return row["session_id"] if row else None

    def gate_events(self, device_id: int):
        return self.q("SELECT * FROM gate_events WHERE device_id=? ORDER BY id", (device_id,))

    def contention_proj(self, device_id: int):
        ids = [r["id"] for r in self.gate_events(device_id)]
        if not ids:
            return []
        ph = ",".join("?" for _ in ids)
        return self.q(
            f"SELECT * FROM verify_proj WHERE kind='争配' AND ref_id IN ({ph}) ORDER BY id",
            tuple(ids),
        )

    def max_ids(self, device_id: int):
        return {
            "gate_max": self.one(
                "SELECT COALESCE(MAX(id),0) AS m FROM gate_events WHERE device_id=?", (device_id,)
            )["m"],
            "proj_max": self.one("SELECT COALESCE(MAX(id),0) AS m FROM verify_proj")["m"],
            "sess_max": self.one(
                "SELECT COALESCE(MAX(id),0) AS m FROM join_sessions WHERE device_id=?", (device_id,)
            )["m"],
            "cred_max": self.one(
                "SELECT COALESCE(MAX(id),0) AS m FROM credentials WHERE device_id=?", (device_id,)
            )["m"],
        }

    def first_pending_device(self, cli: httpx.Client) -> int:
        devs = cli.get("/api/待入网册").json()
        return next(d["id"] for d in devs if d["join_state"] == "待入网")

    def set_contend(self, cli: httpx.Client, contend: str):
        r = cli.post("/api/配网规", json={"contend": contend})
        assert r.status_code == 200, r.text
        return r.json()["contend"]

    def open_gate(self, cli: httpx.Client, device_id: int):
        return cli.post("/api/配网闸/开闸", json={"device_id": device_id})

    def issue(self, cli: httpx.Client, device_id: int, session_id: int, ssid="home-edge"):
        return cli.post("/api/凭证匣/下发", json={
            "device_id": device_id, "session_id": session_id, "ssid": ssid})

    def fault(self, cli: httpx.Client, enabled: bool):
        return cli.post("/api/核读廊/故障/挤开半截崩", json={"enabled": enabled})


def run(main_fn) -> int:
    sys.exit(main_fn())
