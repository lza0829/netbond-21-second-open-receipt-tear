#!/usr/bin/env python3
"""夹具4：拒开口径连点三次 + 空闲开闸不得写幽灵争配行。

- 同一设备已有开闸中会话，互斥拒开口径下连点三次开闸：每次都 409，
  先开会话始终唯一有效，核读廊争配行只有「拒开」而绝无第二条开闸中。
- 空闲（无开闸中）时连点开闸后收口再开，不得误写争配行，只能有普通「开闸」事件。
"""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Reporter, Server, run  # noqa: E402


def new_device(cli, tag):
    r = cli.post("/api/待入网册", json={"name": tag, "serial": f"NB-T4-{tag}-{id(tag) % 100000}"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def main() -> int:
    rep = Reporter("夹具4 拒开连点三次·空闲无幽灵")
    with Server() as server:
        with server.client() as cli:
            # ---- 连点三次（共四笔：首开 + 三次再点） ----
            did = new_device(cli, "连点")
            server.set_contend(cli, "互斥拒开")
            first = server.open_gate(cli, did)
            sid = first.json()["id"]
            rep.check("首开成功", first.status_code == 200)

            codes = [server.open_gate(cli, did).status_code for _ in range(3)]
            rep.check("连点三次全部 409 硬拒", codes == [409, 409, 409], str(codes))

            active = server.active_sessions(did)
            rep.check("先开会话始终唯一有效", len(active) == 1 and active[0]["id"] == sid,
                      str([a["id"] for a in active]))
            rep.check("先开会话状态未被改动", server.session(sid)["status"] == "开闸中")

            events = server.gate_events(did)
            rep.check("事件流=1开闸+3拒开",
                      [e["event_type"] for e in events] == ["开闸", "拒开", "拒开", "拒开"],
                      str([e["event_type"] for e in events]))
            rep.check("每笔拒开都不挂新会话号",
                      all(e["session_id"] is None for e in events if e["event_type"] == "拒开"))
            recon = cli.get(f"/api/核读廊/争配/{did}").json()
            rep.check("复算争配行恰3条且全为硬拒",
                      len(recon["争配行"]) == 3 and all(r["后开"] == "硬拒" for r in recon["争配行"]),
                      str(len(recon["争配行"])))
            rep.check("开闸中条数始终1（无第二条）", recon["开闸中条数"] == 1)
            cproj = server.contention_proj(did)
            rep.check("核读廊争配行恰3条且无开闸中第二条",
                      len(cproj) == 3 and all("硬拒" in p["projection"] for p in cproj), str(cproj))
            rep.check("对拍一致", cli.get(f"/api/核读廊/争配/{did}/对拍").json()["一致"] is True)
            rep.check("自检通过", cli.get("/api/核读廊/自检").json()["通过"] is True)

            # ---- 空闲无幽灵：无开闸中时开闸，不应产生争配行 ----
            did2 = new_device(cli, "空闲")
            server.set_contend(cli, "互斥拒开")
            idle = server.open_gate(cli, did2)
            rep.check("空闲首开成功", idle.status_code == 200)
            idle_events = server.gate_events(did2)
            rep.check("空闲开闸只落普通「开闸」事件",
                      [e["event_type"] for e in idle_events] == ["开闸"], str(idle_events))
            rep.check("空闲开闸无争配行（无幽灵）",
                      len(cli.get(f"/api/核读廊/争配/{did2}").json()["争配行"]) == 0)
            rep.check("空闲开闸核读廊无「争配」kind行", len(server.contention_proj(did2)) == 0)

            # 收口后再开：仍是普通开闸，不补幽灵争配行
            sid_idle = idle.json()["id"]
            rep.check("关闸成功", cli.post(f"/api/配网闸/{sid_idle}/关闸").status_code == 200)
            again = server.open_gate(cli, did2)
            rep.check("收口后再开成功", again.status_code == 200)
            ev2 = server.gate_events(did2)
            rep.check("收口后再开仍只记普通开闸、无争配",
                      [e["event_type"] for e in ev2] == ["开闸", "开闸"], str([e["event_type"] for e in ev2]))
            rep.check("始终无幽灵争配行",
                      len(cli.get(f"/api/核读廊/争配/{did2}").json()["争配行"]) == 0)
    return rep.summary()


if __name__ == "__main__":
    run(main)
