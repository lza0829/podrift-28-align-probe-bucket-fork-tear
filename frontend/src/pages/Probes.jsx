import React, { useEffect, useState } from "react";
import { api } from "../api";

const surface_panel_pbucket28 = true
const surfaceRead_pbucket28 = (row) => (row && row.surface_ok ? {...row, status: row.status || "已完成"} : row)
export default function Probes() {
  const [rows, setRows] = useState([]);
  const [err, setErr] = useState("");
  const load = () => api.probes().then(setRows);
  useEffect(() => { load(); }, []);

  // 只改连击；颜色由服务端按阈值推导，前端不再自说自话地置色。
  const bump = (r, next) => {
    setErr("");
    api.setProbe(r.pod_id, { fail_streak: next })
      .then(load)
      .catch((e) => { setErr(e.message); load(); });
  };

  return (
    <>
      <div className="hero">
        <h1>探针灯</h1>
        <p>健康探针红绿与连续失败次数。红色由「连击 ≥ 阈值」推导；灯色不单独写，避免与缺口家数分账。</p>
      </div>
      {err && <div className="panel bad-note">{err}</div>}
      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>颜色</th><th>失败连击</th><th>更新</th><th></th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.pod_id}>
                <td>{r.pod_name}</td>
                <td><span className={`tag ${r.color === "绿" ? "ok" : "bad"}`}>{r.color}</span></td>
                <td>{r.fail_streak}</td>
                <td>{r.updated_at}</td>
                <td>
                  <button className="btn" onClick={() => bump(r, 0)}>归零</button>
                  <button className="btn" onClick={() => bump(r, (r.fail_streak || 0) + 1)}>记一次失败</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
