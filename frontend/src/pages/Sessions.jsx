import React, { useEffect, useState } from "react";
import { api } from "../api";

const ACTIVE = ["开闸中", "握手中"];

export default function Sessions() {
  const [rows, setRows] = useState([]);
  const [devices, setDevices] = useState([]);
  const [rules, setRules] = useState(null);
  const [events, setEvents] = useState([]);
  const [deviceId, setDeviceId] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = () =>
    Promise.all([api("/配网闸"), api("/待入网册"), api("/配网规"), api("/核读廊/争配行")])
      .then(([s, d, r, e]) => {
        setRows(s);
        setDevices(d);
        setRules(r);
        setEvents(e);
        if (!deviceId && d[0]) setDeviceId(String(d[0].id));
      })
      .catch((e) => setErr(String(e.message || e)));

  useEffect(() => { load(); }, []);

  const onOpen = () => {
    setMsg(""); setErr("");
    api("/配网闸/开闸", { method: "POST", body: JSON.stringify({ device_id: Number(deviceId) }) })
      .then((s) => { setMsg(`开闸成功：会话 ${s.id}（${s.status}）`); load(); })
      .catch((e) => {
        // 拒开不是按钮灰态，而是后端落账的 409，读侧可复算
        setErr(`后开被拒：${e.message || e}（拒开事件已落库，可在核读廊复算）`);
        load();
      });
  };

  return (
    <div className="panel">
      <h2>配网闸</h2>
      <p className="mono policy-line">
        当前争配拨杆：<b>{rules?.contend || "…"}</b>
        {rules?.contend === "互斥拒开" ? "（同设备再开→硬拒，先开继续）" : "（同设备再开→新会话挤作废先开）"}
      </p>
      <div className="row">
        <select value={deviceId} onChange={(e) => setDeviceId(e.target.value)}>
          {devices.map((d) => <option key={d.id} value={d.id}>{d.id} · {d.name} · {d.join_state}</option>)}
        </select>
        <button onClick={onOpen}>开闸</button>
      </div>
      {msg && <div className="ok">{msg}</div>}
      {err && <div className="err">{err}</div>}

      <h3 className="sub">配网闸会话列表</h3>
      <table>
        <thead><tr><th>会话</th><th>设备</th><th>状态</th><th>窗秒</th><th>开闸时</th><th>收口</th></tr></thead>
        <tbody>
          {rows.map((r) => {
            const closed = !ACTIVE.includes(r.status);
            return (
              <tr key={r.id} className={closed ? "row-closed" : ""}>
                <td className="mono">{r.id}</td>
                <td className="mono">{r.device_id}</td>
                <td><span className={"pill" + (closed ? " bad" : "")}>{r.status}</span></td>
                <td className="mono">{r.window_sec}</td>
                <td className="mono">{r.opened_at}</td>
                <td>
                  {!closed && (
                    <button className="ghost" onClick={() => api(`/配网闸/${r.id}/关闸`, { method: "POST" }).then(load).catch((e) => setErr(String(e.message || e)))}>关闸</button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <h3 className="sub">开闸事件流（争配复算源）</h3>
      <table>
        <thead><tr><th>事件</th><th>设备</th><th>类型</th><th>结果</th><th>新会话</th><th>先开会话</th><th>口径</th></tr></thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.id} className={e.event_type === "拒开" || e.result === "失败回滚" ? "row-closed" : ""}>
              <td className="mono">{e.id}</td>
              <td className="mono">{e.device_id}</td>
              <td><span className={"pill" + (e.event_type === "拒开" ? " bad" : "")}>{e.event_type}</span></td>
              <td className="mono">{e.result}</td>
              <td className="mono">{e.session_id ?? "—"}</td>
              <td className="mono">{e.prior_session_id ?? "—"}{e.superseded_session_id ? `→挤${e.superseded_session_id}` : ""}</td>
              <td className="mono">{e.contend}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
