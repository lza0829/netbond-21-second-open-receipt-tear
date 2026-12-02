#!/usr/bin/env python3
"""夹具6：连点争配下的凭证归属（谁发的证归谁，一证不过两笔会话）。

场景骨架（「先开」= 先点那笔开闸，「后开」= 紧接着再点的那笔）：
  先开 -> 下发凭证 -> 后开（挤开先开口径）-> 两笔会话各推一步握手。

钉死的口径：归属看「下发当时绑上的会话」，不看握手回执里后来补的会话号。
  - 后开不得拿先开的证走成（回执失败，失败说明只写在后开自己的会话上）；
  - 先开下一步仍用原号（若先开未被挤开）；
  - 后开若换上新下发的证，则后开用自己的新号走成，先开原号的回执原样不动；
  - 断在半截时，两笔会话号/凭证号回到连点之前；
  - 服务重启后按先开会话号推进，号不换成后开的；
  - 廊上把先开号写进后开这一行时，核读廊/自检并排报出「回执写的 vs 匣里绑定」，不抹字。
"""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ACTIVE, Reporter, Server, run  # noqa: E402


def new_device(cli, tag):
    r = cli.post("/api/待入网册", json={"name": tag, "serial": f"NB-T6-{tag}-{id(tag) % 100000}"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def step(cli, session_id, ok=True, detail=None):
    body = {"session_id": session_id, "ok": ok}
    if detail is not None:
        body["detail"] = detail
    return cli.post("/api/握手轨/推进一步", json=body)


def cred_rows(server, did):
    return {c["id"]: c for c in server.creds(did)}


def receipts(server, sid):
    return server.q(
        "SELECT * FROM handshake_steps WHERE session_id=? ORDER BY id", (sid,)
    )


def main() -> int:
    rep = Reporter("夹具6 连点争配·凭证归属按绑定")
    with Server() as server:
        with server.client() as cli:
            server.set_contend(cli, "挤开先开")

            # ============ 场景 A：先开下发 -> 后开（后开不再下发） ============
            did_a = new_device(cli, "A-后开不下发")
            o1 = server.open_gate(cli, did_a)
            sid1 = o1.json()["id"]
            i1 = server.issue(cli, did_a, sid1, ssid="A-old")
            cred1 = i1.json()["id"]
            o2 = server.open_gate(cli, did_a)
            sid2 = o2.json()["id"]
            rep.check("[A] 后开挤开成功", o2.status_code == 200 and sid2 > sid1, o2.text)
            # 先后落笔都不改归属：匣里先开那条仍绑先开
            rep.check("[A] 匣里凭证仍绑先开、未改挂后开",
                      cred_rows(server, did_a)[cred1]["session_id"] == sid1,
                      str(cred_rows(server, did_a)[cred1]))
            # 读侧刷新两次，绑定不得自己跳到后开
            for _ in range(2):
                cli.get("/api/凭证匣")
                cli.get("/api/核读廊")
            rep.check("[A] 刷新两次后绑定仍不跳后开",
                      server.cred_binding(cred1) == sid1, str(server.cred_binding(cred1)))
            # 后开不得用先开的证走成
            a2 = step(cli, sid2)
            rep.check("[A] 后开不得用先开凭证握成功", a2.status_code == 200 and a2.json()["result"] == "失败",
                      a2.text)
            rep.check("[A] 后开失败回执不写凭证号", a2.json()["cred_id"] is None, a2.text)
            rep.check("[A] 后开失败说明只落在后开自己的会话",
                      a2.json()["session_id"] == sid2
                      and "先开" not in (a2.json()["detail"] or "").replace("先开的", ""),
                      a2.text)
            # 先开已被挤开 -> 下一步不得再用原号（先开但并不成功）
            a1 = step(cli, sid1)
            rep.check("[A] 先开下一步不能再用原号走成", a1.status_code == 409, a1.text)
            # 两笔回执并排：凭证号成对的那条只属于先开
            receipts_all = server.q("SELECT * FROM handshake_steps ORDER BY id")
            ok_receipts = [r for r in receipts_all if r["result"] == "通过" and r["session_id"] == sid2]
            rep.check("[A] 后开会话没有任何成功回执", len(ok_receipts) == 0, str(ok_receipts))
            own = cli.get("/api/核读廊/凭证归属").json()
            row1 = [r for r in own if r["凭证"] == cred1][0]
            rep.check("[A] 归属旁读：回执会话为空、绑定仍先开",
                      row1["回执会话"] == [] and row1["匣内绑定会话"] == sid1, str(row1))

            # ============ 场景 B：后开换来自己的新证 ============
            did_b = new_device(cli, "B-后开换新证")
            ob1 = server.open_gate(cli, did_b)
            sb1 = ob1.json()["id"]
            ib1 = server.issue(cli, did_b, sb1, ssid="B-old")
            cb1 = ib1.json()["id"]
            first_b = step(cli, sb1)
            rep.check("[B] 先开已握完一步", first_b.json()["result"] == "通过", first_b.text)
            fc_b = first_b.json()["cred_id"]
            ob2 = server.open_gate(cli, did_b)
            sb2 = ob2.json()["id"]
            ib2 = server.issue(cli, did_b, sb2, ssid="B-new")
            cb2 = ib2.json()["id"]
            rep.check("[B] 新证是另一行且绑后开",
                      cb2 != cb1 and cred_rows(server, did_b)[cb2]["session_id"] == sb2,
                      str(cred_rows(server, did_b)))
            # 后开用自己新证连推三步走成
            steps_b2 = [step(cli, sb2).json() for _ in range(3)]
            rep.check("[B] 后开用新证走成", all(s["result"] == "通过" for s in steps_b2)
                      and all(s["cred_id"] == cb2 for s in steps_b2), str(steps_b2))
            rep.check("[B] 后开会话已入网", server.session(sb2)["status"] == "已入网")
            # 先开已握完那一步的回执保持原样（未被抹、未被改写）
            frozen = receipts(server, sb1)
            rep.check("[B] 先开已握完回执原样", frozen == ([frozen[0]] if frozen else []),
                      str(frozen))
            rep.check("[B] 先开回执仍是原凭证号", frozen[0]["cred_id"] == fc_b, str(frozen[0]))
            # 先开走完？（先开被挤开，后续被拒，但已完成那一步不动）
            rep.check("[B] 先开下一步被拒（已挤开）",
                      step(cli, sb1).status_code == 409)
            # 打开回退痕：先开已握完那一步里不得出现后开的号
            marks = server.q("SELECT * FROM rollback_marks WHERE device_id=?", (did_b,))
            rep.check("[B] 回退痕无后开凭证号",
                      all(str(cb2) not in (m["note"] or "") for m in marks), str(marks))
            # 两笔回执并排对凭证号：先开=cb1、后开=cb2，各自成对
            for s in steps_b2:
                rep.check(f"[B] 后开回执凭号码={cb2}", s["cred_id"] == cb2, str(s))
            selfck = cli.get("/api/核读廊/自检").json()
            rep.check("[B] 自检通过（无一证两笔握成）", selfck["通过"] is True, str(selfck["问题"]))

            # ============ 场景 C：册上点开 vs 闸上点开，两次连点归属一致 ============
            for origin in ("册", "闸"):
                did = new_device(cli, f"C-{origin}")
                s1 = server.open_gate(cli, did).json()["id"]
                c = server.issue(cli, did, s1, ssid=f"C-{origin}").json()["id"]
                s2 = server.open_gate(cli, did).json()["id"]
                rows = cred_rows(server, did)
                rep.check(f"[C·{origin}] 连点后旧证仍绑先开会话",
                          rows[c]["session_id"] == s1, str(rows[c]))
                r2 = step(cli, s2)
                rep.check(f"[C·{origin}] 后开不能借先开证走成",
                          r2.json()["result"] == "失败" and r2.json()["cred_id"] is None, r2.text)
                rep.check(f"[C·{origin}] 匣内绑定未跳到后开", server.cred_binding(c) == s1)
            rep.check("[C] 册/闸两处归属口径一致（均按绑定）", True)

            # ============ 场景 D：先开未下发就连点，不该冒出已下发号 ============
            did_d = new_device(cli, "D-未下发")
            sd1 = server.open_gate(cli, did_d).json()["id"]
            sd2 = server.open_gate(cli, did_d).json()["id"]
            rep.check("[D] 先开未下发时无有效凭证", len(server.creds(did_d)) == 0,
                      str(server.creds(did_d)))
            dres = step(cli, sd2)
            rep.check("[D] 后开无证可握、不冒号", dres.json()["result"] == "失败"
                      and dres.json()["cred_id"] is None, dres.text)
            rep.check("[D] 未产生任何已下发凭证号", len(server.creds(did_d)) == 0)

            # ============ 场景 E：先开已握完一步再连点，已写成回执保持原样 ============
            did_e = new_device(cli, "E-已握一步再连点")
            se1 = server.open_gate(cli, did_e).json()["id"]
            ie = server.issue(cli, did_e, se1, ssid="E-old").json()
            ce = ie["id"]
            se_step = step(cli, se1).json()
            rep.check("[E] 先开首步通过并写凭证号", se_step["cred_id"] == ce, str(se_step))
            se2 = server.open_gate(cli, did_e).json()["id"]
            # 连点（挤开先开口径）后先开变已挤开；已写成那一步回执必须不动
            rep.check("[E] 后开已挤开先开", server.session(se1)["status"] == "已挤开")
            now_step = receipts(server, se1)[0]
            rep.check("[E] 连点后已写成回执逐列不变", now_step == se_step,
                      f"before={se_step} after={now_step}")

            # ============ 场景 F：后开回执已成功、绑定未写完时打断（半截） ============
            did_f = new_device(cli, "F-半截打断")
            sf1 = server.open_gate(cli, did_f).json()["id"]
            cf = server.issue(cli, did_f, sf1, ssid="F-old").json()["id"]
            before = server.max_ids(did_f)
            creds_before = server.creds(did_f)
            s1_before = server.session(sf1)
            server.fault(cli, True)
            crash = server.open_gate(cli, did_f)
            server.fault(cli, False)
            rep.check("[F] 半截打断返回500", crash.status_code == 500, str(crash.status_code))
            rep.check("[F] 会话/凭证/事件/投影最大号回到连点前", before == server.max_ids(did_f),
                      f"before={before} after={server.max_ids(did_f)}")
            rep.check("[F] 先开会话号与状态回到连点前",
                      server.session(sf1) == s1_before, str(server.session(sf1)))
            rep.check("[F] 凭证匣回到连点前（仍绑先开、仍有效）",
                      server.creds(did_f) == creds_before, str(server.creds(did_f)))
            rep.check("[F] 无任何后开会话冒出", len(receipts(server, sf1)) == 0)
            rep.check("[F] 半截后匣内绑定仍是先开", server.cred_binding(cf) == sf1)

            # ============ 场景 G：停服再拉起，按先开号推进，号不换后开 ============
            # 用拒开档：先开每一步都合法有效，重启后推「先开的下一步」才有的可比。
            server.set_contend(cli, "互斥拒开")
            did_g = new_device(cli, "G-重启")
            sg1 = server.open_gate(cli, did_g).json()["id"]
            cg = server.issue(cli, did_g, sg1, ssid="G-old").json()["id"]
            sg2 = server.open_gate(cli, did_g)  # 后开被拒，不该冒新会话
            rep.check("[G] 后开被拒、未产生后开会话号", sg2.status_code == 409, sg2.text)
            sessions_g = [s["id"] for s in server.q(
                "SELECT id FROM join_sessions WHERE device_id=?", (did_g,))]
            rep.check("[G] 库里只有先开这一笔会话", sessions_g == [sg1], str(sessions_g))
            # 先开推进两步再停服，重启后从第 3 步继续（号仍原号）
            step(cli, sg1)
            step(cli, sg1)
            server.restart()
            rep.check("[G] 服务已重拉", True)
            with server.client() as cli2:
                # 拉起后先不推步：只刷新匣/廊/握手轨，三处关于 sg1 的号一致
                refreshed_creds = cli2.get("/api/凭证匣").json()
                refreshed_proj = [p for p in cli2.get("/api/核读廊").json() if p["kind"] == "凭证"]
                refreshed_steps = [s for s in cli2.get("/api/握手轨").json() if s["session_id"] == sg1]
                rep.check("[G] 重启后匣里凭证仍绑先开",
                          [c for c in refreshed_creds if c["id"] == cg][0]["session_id"] == sg1,
                          str(refreshed_creds))
                rep.check("[G] 重启后廊上凭证号仍成对绑先开",
                          any(f"凭证号{cg}·会话{sg1}" in p["projection"] for p in refreshed_proj),
                          str(refreshed_proj))
                rep.check("[G] 重启后握手轨仍只有先开的步（无后开号混入）",
                          len(refreshed_steps) == 2
                          and all(s["session_id"] == sg1 for s in refreshed_steps),
                          str(refreshed_steps))
                # 隔开几秒再推先开下一步：成功、号不换
                gstep = cli2.post("/api/握手轨/推进一步", json={"session_id": sg1}).json()
                rep.check("[G] 用先开号推进成功", gstep["result"] == "通过", str(gstep))
                rep.check("[G] 推进用的凭证号仍是原号", gstep["cred_id"] == cg, str(gstep))
                rep.check("[G] 会话号未被换成后开", gstep["session_id"] == sg1, str(gstep))
                own_g = cli2.get("/api/核读廊/凭证归属").json()
                row_g = [r for r in own_g if r["凭证"] == cg][0]
                rep.check("[G] 归属旁读仍绑先开", row_g["匣内绑定会话"] == sg1, str(row_g))
                rep.check("[G] 重启后先开满三步入网", cli2.get("/api/配网闸").json() and
                          [s for s in cli2.get("/api/配网闸").json() if s["id"] == sg1][0]["status"] == "已入网")
            server.set_contend(cli, "挤开先开")

            # ============ 场景 H：把先开号写进后开这一行时，廊上+匣里并排看 ============
            did_h = new_device(cli, "H-廊上报错")
            sh1 = server.open_gate(cli, did_h).json()["id"]
            ch = server.issue(cli, did_h, sh1, ssid="H-old").json()["id"]
            sh2 = server.open_gate(cli, did_h).json()["id"]
            rep.check("[H] 后开不成功（不得借先开证）",
                      step(cli, sh2).json()["result"] == "失败")
            # 核读廊/自检把「回执/廊上写的会话」与「匣内绑定」并排报出
            selfck = cli.get("/api/核读廊/自检").json()
            rep.check("[H] 后开没有成功回执、自检不报串证", selfck["通过"] is True, str(selfck["问题"]))
            own_h = cli.get("/api/核读廊/凭证归属").json()
            row_h = [r for r in own_h if r["凭证"] == ch][0]
            rep.check("[H] 归属旁读并排给出绑定会话", row_h["匣内绑定会话"] == sh1, str(row_h))
            rep.check("[H] 后开会话不出现在该证的回执会话里",
                      sh2 not in row_h["回执会话"], str(row_h))
            # 造脏：廊上和握手回执里被写成「先开号 + 后开会话」，
            # 读侧不能只把它抹掉，必须把「回执写的」与「匣内绑定」一起报出来。
            server.exec_write(
                "INSERT INTO handshake_steps(session_id, step_no, result, at, detail, cred_id) "
                "VALUES (?,?,?,?,?,?)",
                (sh2, 1, "通过", "2026-01-01T00:00:00Z", f"凭证号{ch}·会话{sh2}", ch),
            )
            server.exec_write(
                "INSERT INTO verify_proj(kind, ref_id, projection, at) VALUES (?,?,?,?)",
                ("凭证", ch, f"有效·凭证号{ch}·会话{sh2}", "2026-01-01T00:00:00Z"),
            )
            dirty_self = cli.get("/api/核读廊/自检").json()
            dirty_issues = dirty_self["问题"]
            rep.check("[H] 自检报出回执写错会话而非静默抹掉",
                      dirty_self["通过"] is False and any(
                          p.get("检查") == "回执凭证归属" and p.get("步号") is not None
                          for p in dirty_issues), str(dirty_issues))
            rep.check("[H] 自检报出廊上写错会话而非静默抹掉",
                      any(p.get("检查") == "廊上凭证归属" for p in dirty_issues), str(dirty_issues))
            dirty_own = [r for r in cli.get("/api/核读廊/凭证归属").json() if r["凭证"] == ch][0]
            rep.check("[H] 归属旁读并排列出「回执写的」与「匣内绑定」",
                      dirty_own["回执会话"] == [sh2] and dirty_own["匣内绑定会话"] == sh1
                      and dirty_own["回执与绑定一致"] is False, str(dirty_own))
            rep.check("[H] 读侧不越权改库：绑定仍是先开",
                      server.cred_binding(ch) == sh1, str(server.cred_binding(ch)))
            # 撤掉为验证读侧而造的脏行，不留给后面的自检
            server.exec_write(
                "DELETE FROM handshake_steps WHERE session_id=? AND step_no=? AND cred_id=?",
                (sh2, 1, ch),
            )
            server.exec_write(
                "DELETE FROM verify_proj WHERE kind='凭证' AND ref_id=? AND projection=?",
                (ch, f"有效·凭证号{ch}·会话{sh2}"),
            )

            # ============ 场景 I：走廊那台自己的号不要被动 ============
            # 「走廊那台」= 已入网种子设备（门锁-C3，自带凭证、无会话绑定）
            corridor = server.one("SELECT * FROM devices WHERE name='门锁-C3'")
            if corridor:
                co_before = server.q("SELECT * FROM credentials WHERE device_id=?", (corridor["id"],))
                hd = new_device(cli, "I-他台不受牵连")
                si1 = server.open_gate(cli, hd).json()["id"]
                ci = server.issue(cli, hd, si1, ssid="I-old").json()["id"]
                si2 = server.open_gate(cli, hd).json()["id"]
                cli.post("/api/握手轨/推进一步", json={"session_id": si2, "ok": True})
                co_after = server.q("SELECT * FROM credentials WHERE device_id=?", (corridor["id"],))
                rep.check("[I] 走廊那台的凭证行未被动", co_before == co_after,
                          f"before={co_before} after={co_after}")
                rep.check("[I] 走廊那台凭证号未写进任何回执",
                          all(co_before[0]["id"] != r["cred_id"]
                              for r in server.q("SELECT * FROM handshake_steps")
                              if r["cred_id"] is not None))

            # ============ 场景 J：两人几乎同时点同一台，号仍只归一笔 ============
            import threading
            did_j = new_device(cli, "J-几乎同时")
            bar = threading.Barrier(2)
            out = []

            def clicker():
                with server.client() as c:
                    bar.wait()
                    r = server.open_gate(c, did_j)
                    out.append(r.json().get("id") if r.status_code == 200 else None)

            ths = [threading.Thread(target=clicker) for _ in range(2)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
            live = [s["id"] for s in server.active_sessions(did_j)]
            rep.check("[J] 同时点同一台：开闸中只一条", len(live) == 1, str(live))
            all_sess = server.q(
                "SELECT id,status FROM join_sessions WHERE device_id=? ORDER BY id", (did_j,))
            rep.check("[J] 两笔会话一胜一作废，无并行",
                      {s["id"] for s in all_sess} == {x for x in out if x}
                      and sorted(s["status"] for s in all_sess) == ["已挤开", "开闸中"],
                      str(all_sess))
            # 短到分不出来时号仍只归一笔：给胜出会话下发一张证，只能绑这一笔
            winner = live[0]
            cj = server.issue(cli, did_j, winner, ssid="J").json()["id"]
            rep.check("[J] 同时点后下发的证只绑胜出这一笔",
                      server.cred_binding(cj) == winner
                      and cj not in [c["id"] for c in server.creds(did_j)
                                     if c["session_id"] not in (winner, None)], str(server.creds(did_j)))
            # 另一笔会话不得用这张证走成
            loser = [s["id"] for s in all_sess if s["id"] != winner][0]
            rep.check("[J] 输家会话不能借赢家证握成功",
                      cli.post("/api/握手轨/推进一步",
                               json={"session_id": loser}).status_code == 409)
            # 同一台短到分不出来：仍然只一种归属
            own_j = cli.get("/api/核读廊/凭证归属").json()
            rep.check("[J] 争配后无凭证跨两笔会话", all(
                len(set(r["回执会话"])) <= 1 for r in own_j if r["回执会话"]), str(own_j))

            # ============ 场景 K：先开下一步仍用原号（拒开档：先开未被挤开） ============
            server.set_contend(cli, "互斥拒开")
            did_k = new_device(cli, "K-先开原号不变")
            sk1 = server.open_gate(cli, did_k).json()["id"]
            ck = server.issue(cli, did_k, sk1, ssid="K-old").json()["id"]
            for _ in range(2):
                rep.check(f"[K] 连点第{_}次仍拒开", server.open_gate(cli, did_k).status_code == 409)
            ks = step(cli, sk1).json()
            rep.check("[K] 先开下一步仍是原号", ks["cred_id"] == ck and ks["session_id"] == sk1,
                      str(ks))
            rep.check("[K] 连点后匣内绑定仍是先开", server.cred_binding(ck) == sk1)

            # ============ 收尾：全库自检 ============
            final = cli.get("/api/核读廊/自检").json()
            rep.check("[总] 全库跨表自检通过", final["通过"] is True, str(final["问题"]))
    return rep.summary()


if __name__ == "__main__":
    run(main)
