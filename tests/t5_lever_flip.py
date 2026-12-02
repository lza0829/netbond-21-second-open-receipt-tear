#!/usr/bin/env python3
"""夹具5：争配拨杆翻转前后对照。

同一台设备、同一笔先开会话，只翻转拨杆：
  翻到「互斥拒开」再开 → 后开硬拒、先开继续；
  再翻到「挤开先开」再开 → 后开成功、先开作废。
并验证非法口径（旧的「允许并行」）被规则接口拒绝，读侧两路对拍一致。
"""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Reporter, Server, run  # noqa: E402


def new_device(cli, tag):
    r = cli.post("/api/待入网册", json={"name": tag, "serial": f"NB-T5-{tag}-{id(tag) % 100000}"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def main() -> int:
    rep = Reporter("夹具5 争配拨杆翻转前后对照")
    with Server() as server:
        with server.client() as cli:
            did = new_device(cli, "拨杆翻转")

            # 非法口径必须被拒（不允许再出现「允许并行」双花档）
            bad = cli.post("/api/配网规", json={"contend": "允许并行"})
            rep.check("非法口径「允许并行」被拒 400", bad.status_code == 400, str(bad.status_code))

            # 先开一笔，握手中（已下发）
            server.set_contend(cli, "互斥拒开")
            sid1 = server.open_gate(cli, did).json()["id"]
            server.issue(cli, did, sid1)
            rep.check("先开会话握手中", server.session(sid1)["status"] == "握手中")

            # 翻转到拒开（本就是拒开，显式断言）后再开
            cur = server.set_contend(cli, "互斥拒开")
            rep.check("拨杆=互斥拒开", cur == "互斥拒开", cur)
            r_reject = server.open_gate(cli, did)
            rep.check("拒开档 后开硬拒409", r_reject.status_code == 409, str(r_reject.status_code))
            rep.check("拒开档 先开仍握手中有效", server.session(sid1)["status"] == "握手中")
            rep.check("拒开档 开闸中唯一=先开",
                      [a["id"] for a in server.active_sessions(did)] == [sid1])
            cred_reject = server.one(
                "SELECT status FROM credentials WHERE session_id=?", (sid1,))
            rep.check("拒开档 先开凭证仍有效", cred_reject["status"] == "有效", str(cred_reject))

            # 翻到挤开先开，再开
            cur = server.set_contend(cli, "挤开先开")
            rep.check("拨杆翻=挤开先开", cur == "挤开先开", cur)
            r_super = server.open_gate(cli, did)
            rep.check("挤开档 后开成功200", r_super.status_code == 200, str(r_super.status_code))
            sid2 = r_super.json()["id"]
            rep.check("挤开档 先开已作废(已挤开)", server.session(sid1)["status"] == "已挤开")
            rep.check("挤开档 新会话开闸中且唯一",
                      [a["id"] for a in server.active_sessions(did)] == [sid2])
            cred_super = server.one(
                "SELECT status,session_id FROM credentials WHERE session_id=?", (sid1,))
            rep.check("挤开档 旧凭证随旧会话收回、归属不变",
                      cred_super["status"] == "已收回" and cred_super["session_id"] == sid1,
                      str(cred_super))

            # 同一设备事件流里两档结论都能从库复算，且彼此可区分
            events = server.gate_events(did)
            seq = [(e["event_type"], e["result"], e["contend"]) for e in events]
            rep.check("事件流含拒开与挤开两段、口径分别留痕",
                      ("拒开", "硬拒", "互斥拒开") in seq
                      and ("挤开", "成功", "挤开先开") in seq, str(seq))
            recon = cli.get(f"/api/核读廊/争配/{did}").json()
            rows = {(r["口径"], r["后开"], r["先开命运"]) for r in recon["争配行"]}
            rep.check("复算同时给出两档相反结论",
                      ("互斥拒开", "硬拒", "继续有效") in rows
                      and ("挤开先开", "成功", "作废挤开") in rows, str(rows))
            rep.check("对拍一致", cli.get(f"/api/核读廊/争配/{did}/对拍").json()["一致"] is True)
            rep.check("自检通过", cli.get("/api/核读廊/自检").json()["通过"] is True)
    return rep.summary()


if __name__ == "__main__":
    run(main)
