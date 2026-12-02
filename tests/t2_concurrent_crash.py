#!/usr/bin/env python3
"""夹具2：双人同时点开闸（真并发）+ 挤开半截回滚。

- 两个线程在 Barrier 上对齐后同时对同一设备点开闸，两档口径各跑一次；
  无论哪档，库里同设备开闸中会话永远只能有一条，不得双会话并行账。
- 挤开臂叠加「半截崩」：第二次开闸注入故障，验证整事务回滚到再点开闸前水位。
"""
from __future__ import annotations
import threading
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ACTIVE, Reporter, Server, run  # noqa: E402


def new_device(cli, tag):
    r = cli.post("/api/待入网册", json={"name": tag, "serial": f"NB-T2-{tag}-{id(tag) % 100000}"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def concurrent_open(server, did):
    """两线程同时点开闸，返回 (状态码列表, 响应体列表)。"""
    barrier = threading.Barrier(2)
    out = []

    def worker():
        with server.client() as cli:
            barrier.wait()  # 对齐，尽量同时发出
            r = server.open_gate(cli, did)
            out.append((r.status_code, r.text))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted((c for c, _ in out), reverse=True)
    return codes, out


def main() -> int:
    rep = Reporter("夹具2 双人同开·半截回滚")
    with Server() as server:
        with server.client() as cli:
            # ---- 并发·互斥拒开臂 ----
            did_r = new_device(cli, "并发-拒开")
            server.set_contend(cli, "互斥拒开")
            codes_r, _ = concurrent_open(server, did_r)
            rep.check("拒开臂 同时开闸→一200一409", sorted(codes_r) == [200, 409], str(codes_r))
            active_r = server.active_sessions(did_r)
            rep.check("拒开臂 仅一条开闸中（无并行账）", len(active_r) == 1, str([a["id"] for a in active_r]))
            rep.check("拒开臂 自检通过", cli.get("/api/核读廊/自检").json()["通过"] is True)
            ev_r = server.gate_events(did_r)
            types_r = sorted(e["event_type"] for e in ev_r)
            rep.check("拒开臂 事件流=开闸+拒开各一", types_r == ["开闸", "拒开"], str(types_r))

            # ---- 并发·挤开臂 ----
            did_s = new_device(cli, "并发-挤开")
            server.set_contend(cli, "挤开先开")
            codes_s, _ = concurrent_open(server, did_s)
            rep.check("挤开臂 同时开闸→两笔200", codes_s == [200, 200], str(codes_s))
            active_s = server.active_sessions(did_s)
            rep.check("挤开臂 仅一条开闸中（胜出者）", len(active_s) == 1, str([a["id"] for a in active_s]))
            sess_s = server.q(
                "SELECT id,status FROM join_sessions WHERE device_id=? ORDER BY id", (did_s,))
            rep.check("挤开臂 另一笔已挤开，无并行",
                      {s["status"] for s in sess_s} == {"开闸中", "已挤开"}, str(sess_s))
            rep.check("挤开臂 自检通过", cli.get("/api/核读廊/自检").json()["通过"] is True)

            # 并发期间任何时刻都不该出现两条 active（串行化证据：胜出者唯一）
            winner = active_s[0]["id"]
            loser = [s["id"] for s in sess_s if s["id"] != winner][0]
            rep.check("挤开臂 输家会话号≠赢家", winner != loser)
            ev_s = server.gate_events(did_s)
            last = ev_s[-1]
            rep.check("挤开臂 末笔事件把输家挂为先开",
                      last["event_type"] == "挤开" and last["superseded_session_id"] == loser
                      and last["session_id"] == winner, str(last))

            # ---- 半截挤开失败：回滚到再点开闸前 ----
            did_c = new_device(cli, "半截挤开")
            server.set_contend(cli, "挤开先开")
            o1 = server.open_gate(cli, did_c)
            sid1 = o1.json()["id"]
            server.issue(cli, did_c, sid1)  # 先开已下发，握手中
            before = server.max_ids(did_c)
            cred_before = server.creds(did_c)
            s1_before = server.session(sid1)
            rep.check("半截前 先开会话握手中", s1_before["status"] == "握手中", s1_before["status"])

            server.fault(cli, True)
            crash = server.open_gate(cli, did_c)
            server.fault(cli, False)
            rep.check("半截故障 返回500", crash.status_code == 500, str(crash.status_code))

            after = server.max_ids(did_c)
            rep.check("半截后 各表最大号退回点击前（无新会话/事件/投影）",
                      before == after, f"before={before} after={after}")
            s1_after = server.session(sid1)
            rep.check("半截后 先开会话号与状态回到点击前（仍握手中）",
                      s1_after["status"] == "握手中" and s1_after["id"] == sid1, s1_after["status"])
            cred_after = server.creds(did_c)
            rep.check("半截后 凭证匣回到点击前（仍有效、仍挂先开）",
                      cred_after == cred_before, str(cred_after))
            active_c = server.active_sessions(did_c)
            rep.check("半截后 开闸中仍只先开一条",
                      len(active_c) == 1 and active_c[0]["id"] == sid1, str([a["id"] for a in active_c]))
            # 回退痕由独立事务补记（唯一允许越过点击前水位的痕迹）
            marks = server.q("SELECT * FROM rollback_marks WHERE device_id=? ORDER BY id", (did_c,))
            rep.check("半截后 回退痕旁读有独立补记", len(marks) == 1 and marks[0]["kind"] == "挤开半截回退",
                      str(marks))
            # 故障关闭后再开可正常挤开（系统未被半截故障卡死）
            rec = server.open_gate(cli, did_c)
            rep.check("故障消除后 再开成功", rec.status_code == 200, str(rec.status_code))
            rep.check("收口后自检通过", cli.get("/api/核读廊/自检").json()["通过"] is True)
    return rep.summary()


if __name__ == "__main__":
    run(main)
