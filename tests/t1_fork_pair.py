#!/usr/bin/env python3
"""夹具1：争配分叉 + 会话对拍。

同设备「已有开闸中再开」，两臂（互斥拒开 / 挤开先开）各跑两种先开状态：
  A. 先开未下发就再开（开闸中）
  B. 先开已下发未握完再开（握手中）
两臂对「后开成败」与「先开是否仍有效开闸」的可观测量必须相反可核。
读侧结论同时从 API 复算与独立 sqlite 直读两路核对。
"""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import PASS, Reporter, Server, run  # noqa: E402


def new_device(cli, tag):
    r = cli.post("/api/待入网册", json={"name": tag, "serial": f"NB-T1-{tag}-{id(tag) % 100000}"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def arm_case(server, cli, rep, arm: str, pre: str):
    label = f"{arm}｜{pre}"
    did = new_device(cli, label.replace("｜", "-"))
    server.set_contend(cli, arm)

    # 先开一笔，记会话号
    o1 = server.open_gate(cli, did)
    sid1 = o1.json()["id"]
    if pre == "先开已下发未握完":
        ir = server.issue(cli, did, sid1)
        assert ir.status_code == 200, ir.text
        expect_active_state = "握手中"
    else:
        expect_active_state = "开闸中"

    before_max = server.max_ids(did)
    o2 = server.open_gate(cli, did)

    # 两路复算：API 与独立 sqlite 直读
    api_recon = cli.get(f"/api/核读廊/争配/{did}").json()
    diff = cli.get(f"/api/核读廊/争配/{did}/对拍").json()
    events = server.gate_events(did)
    active = server.active_sessions(did)
    after_max = server.max_ids(did)
    selfcheck = cli.get("/api/核读廊/自检").json()

    if arm == "互斥拒开":
        rep.check(f"[{label}] 后开硬拒 409", o2.status_code == 409, str(o2.status_code))
        s1 = server.session(sid1)
        rep.check(f"[{label}] 先开会话仍有效开闸", s1["status"] == expect_active_state, s1["status"])
        rep.check(f"[{label}] 开闸中仅一条且为先开",
                  len(active) == 1 and active[0]["id"] == sid1, str([a["id"] for a in active]))
        rep.check(f"[{label}] 未产生新会话号", after_max["sess_max"] == before_max["sess_max"])
        last = events[-1]
        rep.check(f"[{label}] 事件流落「拒开·硬拒」",
                  last["event_type"] == "拒开" and last["result"] == "硬拒"
                  and last["prior_session_id"] == sid1 and last["session_id"] is None,
                  str(last))
        rep.check(f"[{label}] 复算后开=硬拒/先开=继续有效",
                  len(api_recon["争配行"]) == 1 and api_recon["争配行"][0]["后开"] == "硬拒"
                  and api_recon["争配行"][0]["先开命运"] == "继续有效")
        rep.check(f"[{label}] 核读廊无第二条开闸中投影",
                  len(server.contention_proj(did)) == 1 and api_recon["开闸中条数"] == 1)
        # 已下发的凭证在拒开臂必须仍有效、仍挂先开
        if pre == "先开已下发未握完":
            cred = [c for c in server.creds(did) if c["session_id"] == sid1]
            rep.check(f"[{label}] 先开凭证仍有效未被牵连",
                      len(cred) == 1 and cred[0]["status"] == "有效", str(cred))
        return {"后开": "硬拒", "先开仍有效开闸": True}

    # 挤开先开臂
    rep.check(f"[{label}] 后开成功 200", o2.status_code == 200, str(o2.status_code))
    sid2 = o2.json()["id"]
    s1 = server.session(sid1)
    s2 = server.session(sid2)
    rep.check(f"[{label}] 先开会话被置已挤开", s1["status"] == "已挤开", s1["status"])
    rep.check(f"[{label}] 新会话有效开闸", s2["status"] == "开闸中")
    rep.check(f"[{label}] 开闸中仅一条且为新会话",
              len(active) == 1 and active[0]["id"] == sid2, str([a["id"] for a in active]))
    rep.check(f"[{label}] 产生了新会话号", after_max["sess_max"] == sid2 and sid2 > sid1)
    last = events[-1]
    rep.check(f"[{label}] 事件流落「挤开·成功」并挂新旧会话",
              last["event_type"] == "挤开" and last["result"] == "成功"
              and last["session_id"] == sid2 and last["superseded_session_id"] == sid1, str(last))
    rep.check(f"[{label}] 复算后开=成功/先开=作废挤开",
              len(api_recon["争配行"]) == 1 and api_recon["争配行"][0]["后开"] == "成功"
              and api_recon["争配行"][0]["先开命运"] == "作废挤开")
    rep.check(f"[{label}] 事件流与核读廊对拍一致", diff["一致"] is True)
    # 旧凭证被随旧会话收回，且没有凭证挂到新会话
    leaked = [c for c in server.creds(did) if c["session_id"] == sid2]
    rep.check(f"[{label}] 新会话无误挂凭证", len(leaked) == 0, str(leaked))
    if pre == "先开已下发未握完":
        old = [c for c in server.creds(did) if c["session_id"] == sid1]
        rep.check(f"[{label}] 旧会话凭证已收回且归属不变",
                  len(old) == 1 and old[0]["status"] == "已收回", str(old))
    rep.check(f"[{label}] 跨表自检通过", selfcheck["通过"] is True, str(selfcheck["问题"]))
    return {"后开": "成功", "先开仍有效开闸": False}


def main() -> int:
    rep = Reporter("夹具1 争配分叉·会话对拍")
    arms = ["互斥拒开", "挤开先开"]
    pres = ["先开未下发", "先开已下发未握完"]
    observed = {}
    with Server() as server:
        with server.client() as cli:
            for arm in arms:
                for pre in pres:
                    observed[(arm, pre)] = arm_case(server, cli, rep, arm, pre)

    # 两臂可观测量必须相反
    for pre in pres:
        a, b = observed[("互斥拒开", pre)], observed[("挤开先开", pre)]
        rep.check(
            f"对拍相反｜{pre}：后开成败相反",
            a["后开"] != b["后开"] and a["后开"] == "硬拒" and b["后开"] == "成功",
            f"{a} vs {b}",
        )
        rep.check(
            f"对拍相反｜{pre}：先开是否仍有效开闸相反",
            a["先开仍有效开闸"] is True and b["先开仍有效开闸"] is False,
            f"{a} vs {b}",
        )
    return rep.summary()


if __name__ == "__main__":
    run(main)
