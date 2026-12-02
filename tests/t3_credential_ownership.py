#!/usr/bin/env python3
"""夹具3：挤开后旧凭证归属，与新会话分开翻核读廊。

先开会话下发凭证1；挤开后新会话再下发凭证2。验证：
  - 凭证1 仍挂旧会话、状态已收回，绝不改挂新会话；
  - 凭证2 挂新会话、有效；
  - 两笔凭证在凭证匣有效列与核读廊上能分别核对，归属不串。
另含：挤开后旧会话再推进握手必须被拒。
"""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Reporter, Server, run  # noqa: E402


def new_device(cli, tag):
    r = cli.post("/api/待入网册", json={"name": tag, "serial": f"NB-T3-{tag}-{id(tag) % 100000}"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def main() -> int:
    rep = Reporter("夹具3 挤开后旧凭证归属")
    with Server() as server:
        with server.client() as cli:
            did = new_device(cli, "凭证归属")
            server.set_contend(cli, "挤开先开")

            # 先开 + 凭证1
            sid1 = server.open_gate(cli, did).json()["id"]
            i1 = server.issue(cli, did, sid1, ssid="net-old")
            rep.check("凭证1 下发成功", i1.status_code == 200, i1.text)
            cred1_id = i1.json()["id"]

            # 挤开
            sup = server.open_gate(cli, did)
            rep.check("挤开成功", sup.status_code == 200, sup.text)
            sid2 = sup.json()["id"]

            # 挤开后旧会话不得再推进握手
            h = cli.post("/api/握手轨/推进一步", json={"session_id": sid1})
            rep.check("旧会话挤开后拒握手", h.status_code == 409, str(h.status_code))
            # 旧会话也拒再下发
            i_old = server.issue(cli, did, sid1)
            rep.check("旧会话挤开后拒下发", i_old.status_code == 409, str(i_old.status_code))

            # 新会话下发凭证2
            i2 = server.issue(cli, did, sid2, ssid="net-new")
            rep.check("凭证2 下发成功", i2.status_code == 200, i2.text)
            cred2_id = i2.json()["id"]

            creds = {c["id"]: c for c in server.creds(did)}
            c1, c2 = creds[cred1_id], creds[cred2_id]
            rep.check("凭证1 仍挂旧会话", c1["session_id"] == sid1, str(c1))
            rep.check("凭证1 已收回（非有效列）", c1["status"] == "已收回" and c1["revoked_at"], str(c1))
            rep.check("凭证2 挂新会话且有效",
                      c2["session_id"] == sid2 and c2["status"] == "有效", str(c2))
            rep.check("新旧凭证是两行不同凭证", cred1_id != cred2_id)
            # 关键：没有任何凭证同时出现在两个会话（归属不串）
            sessions_of_creds = {(c["id"], c["session_id"]) for c in creds.values()}
            rep.check("无凭证改挂新会话",
                      (cred1_id, sid2) not in sessions_of_creds and (cred2_id, sid1) not in sessions_of_creds,
                      str(sessions_of_creds))

            # 凭证匣「有效列」视角：本设备有效凭证只剩凭证2
            valid = [c for c in creds.values() if c["status"] == "有效"]
            rep.check("有效列仅凭证2", len(valid) == 1 and valid[0]["id"] == cred2_id, str([c["id"] for c in valid]))

            # 核读廊分开翻：争配行（挤开）+ 两行凭证投影
            recon = cli.get(f"/api/核读廊/争配/{did}").json()
            rep.check("争配复算 后开成功/先开作废",
                      recon["争配行"][0]["后开会话"] == sid2
                      and recon["争配行"][0]["先开会话"] == sid1, str(recon["争配行"]))
            all_proj = cli.get("/api/核读廊").json()
            cred_proj = [p for p in all_proj if p["kind"] == "凭证"]
            ref1 = [p for p in cred_proj if p["ref_id"] == cred1_id]
            ref2 = [p for p in cred_proj if p["ref_id"] == cred2_id]
            rep.check("核读廊 凭证1投影独立可翻", len(ref1) == 1 and "v" in ref1[0]["projection"], str(ref1))
            rep.check("核读廊 凭证2投影独立可翻", len(ref2) == 1 and ref2[0]["id"] != ref1[0]["id"], str(ref2))
            rep.check("对拍一致", cli.get(f"/api/核读廊/争配/{did}/对拍").json()["一致"] is True)
            rep.check("跨表自检通过", cli.get("/api/核读廊/自检").json()["通过"] is True,
                      str(cli.get("/api/核读廊/自检").json()))
    return rep.summary()


if __name__ == "__main__":
    run(main)
