import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Handshake() {
  const [steps, setSteps] = useState([]);
  const [ownership, setOwnership] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [sessionId, setSessionId] = useState("");
  const [failNote, setFailNote] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const load = () => Promise.all([api("/握手轨"), api("/配网闸"), api("/核读廊/凭证归属")])
    .then(([h, s, o]) => { setSteps(h); setSessions(s); setOwnership(o); if (!sessionId && s[0]) setSessionId(String(s[0].id)); })
    .catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const custom = (ok) => {
    const detail = ok ? null : (failNote || "人为失败");
    api("/握手轨/推进一步", { method: "POST", body: JSON.stringify({ session_id: Number(sessionId), ok, detail }) })
      .then((step) => { setMsg(`${ok ? "通过" : "失败"}：会话${step.session_id} 第${step.step_no}步 ${step.result}${step.detail ? " · " + step.detail : ""}`); load(); })
      .catch((e) => setErr(String(e.message || e)));
  };
  const advance = (ok) => () => { setMsg(""); setErr(""); custom(ok); };
  return (
    <div className="panel">
      <h2>握手轨</h2>
      <div className="row">
        <select value={sessionId} onChange={(e) => setSessionId(e.target.value)}>
          {sessions.map((s) => <option key={s.id} value={s.id}>会话{s.id} · 设备{s.device_id} · {s.status}</option>)}
        </select>
        <button onClick={advance(true)}>推进一步</button>
        <button className="warn" onClick={advance(false)}>故意失败</button>
        <input value={failNote} onChange={(e) => setFailNote(e.target.value)} placeholder="失败说明（只写本会话）" />
      </div>
      {msg && <div className="ok">{msg}</div>}
      {err && <div className="err">{err}</div>}
      <table>
        <thead><tr><th>编号</th><th>会话</th><th>步号</th><th>结果</th><th>凭证</th><th>说明</th><th>时间</th></tr></thead>
        <tbody>
          {steps.map((r) => (
            <tr key={r.id}>
              <td className="mono">{r.id}</td>
              <td className="mono">{r.session_id}</td>
              <td className="mono">{r.step_no}</td>
              <td><span className={"pill" + (r.result === "失败" ? " bad" : "")}>{r.result}</span></td>
              <td className="mono">{r.cred_id ?? "—"}</td>
              <td>{r.detail || "—"}</td>
              <td className="mono">{r.at}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3 className="sub">凭证归属旁读（匣内绑定 vs 回执）</h3>
      <table>
        <thead><tr><th>凭证</th><th>设备</th><th>匣内绑定会话</th><th>绑定会话状态</th><th>回执会话</th><th>状态</th><th>是否一致</th></tr></thead>
        <tbody>
          {ownership.map((o) => (
            <tr key={o.凭证} className={o.回执与绑定一致 ? "" : "row-closed"}>
              <td className="mono">{o.凭证}</td>
              <td className="mono">{o.设备}</td>
              <td className="mono">{o.匣内绑定会话 ?? "—"}</td>
              <td className="mono">{o.绑定会话状态 ?? "—"}</td>
              <td className="mono">{o.回执会话.length ? o.回执会话.join(" / ") : "—"}</td>
              <td><span className={"pill" + (o.状态 !== "有效" ? " bad" : "")}>{o.状态}</span></td>
              <td>{o.回执与绑定一致 ? "一致" : "不一致（回执写的与匣内绑定并排看，不抹字）"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
