import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Verify() {
  const [rows, setRows] = useState([]);
  const [sum, setSum] = useState(null);
  const [check, setCheck] = useState(null);
  const [devices, setDevices] = useState([]);
  const [ownership, setOwnership] = useState([]);
  const [deviceId, setDeviceId] = useState("");
  const [recon, setRecon] = useState(null);
  const [diff, setDiff] = useState(null);
  const [err, setErr] = useState("");

  const load = () =>
    Promise.all([api("/核读廊"), api("/核读廊/摘要"), api("/核读廊/自检"), api("/待入网册"), api("/核读廊/凭证归属")])
      .then(([r, s, c, d, o]) => { setRows(r); setSum(s); setCheck(c); setDevices(d); setOwnership(o); if (!deviceId && d[0]) setDeviceId(String(d[0].id)); })
      .catch((e) => setErr(String(e.message || e)));

  const reconLoad = (id) =>
    Promise.all([api(`/核读廊/争配/${id}`), api(`/核读廊/争配/${id}/对拍`)])
      .then(([r, f]) => { setRecon(r); setDiff(f); })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => { load(); }, []);
  useEffect(() => { if (deviceId) reconLoad(deviceId); }, [deviceId]);

  return (
    <div className="panel">
      <h2>核读廊</h2>
      {sum && (
        <div className="stats">
          {Object.entries(sum).map(([k, v]) => (
            <div className="stat" key={k}><span>{k}</span><b>{v}</b></div>
          ))}
        </div>
      )}

      {check && (
        <div className={check.通过 ? "check-ok" : "check-bad"}>
          跨表互证（配网闸/凭证匣/事件流/核读廊）：{check.通过 ? "通过，无并行账" : `发现 ${check.问题.length} 处对不上`}
          {!check.通过 && <pre className="mono">{JSON.stringify(check.问题, null, 2)}</pre>}
        </div>
      )}

      <h3 className="sub">争配结论（从 gate_events 事件流复算）</h3>
      <div className="row">
        <select value={deviceId} onChange={(e) => setDeviceId(e.target.value)}>
          {devices.map((d) => <option key={d.id} value={d.id}>{d.id} · {d.name}</option>)}
        </select>
        {diff && <span className={"pill " + (diff.一致 ? "ok-pill" : "bad")}>事件流对拍核读廊：{diff.一致 ? "一致" : "不一致"}</span>}
        {recon && <span className="mono">开闸中条数：{recon.开闸中条数}</span>}
      </div>
      {recon && (
        <table>
          <thead><tr><th>事件</th><th>口径</th><th>后开</th><th>后开会话</th><th>先开会话</th><th>先开命运</th></tr></thead>
          <tbody>
            {recon.争配行.length === 0 && <tr><td colSpan="6" className="mono muted">无争配（空闲开闸不写幽灵行）</td></tr>}
            {recon.争配行.map((r) => (
              <tr key={r.gate_event_id}>
                <td className="mono">{r.gate_event_id}</td>
                <td className="mono">{r.口径}</td>
                <td><span className={"pill " + (r.后开 === "硬拒" ? "bad" : "ok-pill")}>{r.后开}</span></td>
                <td className="mono">{r.后开会话 ?? "—"}</td>
                <td className="mono">{r.先开会话 ?? "—"}</td>
                <td className="mono">{r.先开命运}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {err && <div className="err">{err}</div>}
      <h3 className="sub">凭证归属（匣内绑定 vs 回执/廊上，按绑定核对）</h3>
      <table>
        <thead><tr><th>凭证</th><th>设备</th><th>匣内绑定会话</th><th>绑定会话状态</th><th>回执会话</th><th>状态</th><th>是否一致</th></tr></thead>
        <tbody>
          {ownership.length === 0 && <tr><td colSpan="7" className="mono muted">尚无可核对的已下发凭证</td></tr>}
          {ownership.map((o) => (
            <tr key={o.凭证} className={o.回执与绑定一致 ? "" : "row-closed"}>
              <td className="mono">{o.凭证}</td>
              <td className="mono">{o.设备}</td>
              <td className="mono">{o.匣内绑定会话 ?? "—"}</td>
              <td className="mono">{o.绑定会话状态 ?? "—"}</td>
              <td className="mono">{o.回执会话.length ? o.回执会话.join(" / ") : "—"}</td>
              <td><span className={"pill" + (o.状态 !== "有效" ? " bad" : "")}>{o.状态}</span></td>
              <td>{o.回执与绑定一致 ? "一致" : "不一致（廊上写的与匣内绑定并排看，不抹字）"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3 className="sub">核读廊投影流</h3>
      <table>
        <thead><tr><th>编号</th><th>种类</th><th>引用</th><th>投影</th><th>时间</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className={r.kind === "争配" ? "row-contend" : ""}>
              <td className="mono">{r.id}</td>
              <td><span className={"pill" + (r.kind === "争配" ? " ok-pill" : "")}>{r.kind}</span></td>
              <td className="mono">{r.ref_id}</td>
              <td>{r.projection}</td>
              <td className="mono">{r.at}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
