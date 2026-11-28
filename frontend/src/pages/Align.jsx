import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Align() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [manual, setManual] = useState("");
  const load = () => api.align().then(setData);

  useEffect(() => { load(); }, []);
  if (!data) return null;

  const gap = data["缺口"];
  const run = (p) => {
    setErr("");
    p.then(load).catch((e) => { setErr(e.message); load(); });
  };
  const onManual = () => {
    const n = parseInt(manual, 10);
    if (Number.isNaN(n)) { setErr("请输入整数"); return; }
    run(api.manualBucket(n, gap["桶版本"]));
  };

  return (
    <>
      <div className="hero">
        <h1>对读屏</h1>
        <p>启停结果、探针色、镜像拉取态同屏投影。缺口家数按选定真源重放，桶为缓存。</p>
      </div>

      {err && <div className="panel bad-note">{err}</div>}

      <div className={`panel ${gap["健康齐"] ? "ok-note" : "bad-note"}`}>
        <div className="panel-head">
          <strong>
            健康齐：
            <span className={`tag ${gap["健康齐"] ? "ok" : "bad"}`}>
              {gap["健康齐"] ? "可宣称" : "冻结"}
            </span>
          </strong>
          <span className="muted">
            审计：
            <span className={`tag ${gap["审计"]["可核"] ? "ok" : "bad"}`}>
              {gap["审计"]["可核"] ? "可核" : "断裂"}
            </span>
            {" · "}流水 {gap["审计"]["流水条数"]} 条 / 桶版本 {gap["审计"]["桶版本"]}
          </span>
        </div>
        {!gap["健康齐"] && (
          <ul className="blocker-list">
            {(gap["齐绿阻断"] || []).map((b, i) => <li key={i}>{b}</li>)}
          </ul>
        )}
        {!gap["审计"]["可核"] && (
          <ul className="blocker-list">
            {(gap["审计"]["问题"] || []).map((b, i) => <li key={i}>审计：{b}</li>)}
          </ul>
        )}
      </div>

      <div className="panel">
        <div className="panel-head">
          <strong>缺口家数</strong>
          <span className="muted">真源：<span className="tag warn">{gap["真源"] === "streak" ? "连击重放" : "物化桶"}</span> · 阈值 {gap["阈值"]}</span>
        </div>
        <div className="stat-strip">
          <div className="stat">
            <div className="k">缺口家数（权威）</div>
            <div className="v">{gap["缺口家数"]}</div>
          </div>
          <div className="stat">
            <div className="k">跟连击（重放）</div>
            <div className="v">{gap["跟连击"]}</div>
          </div>
          <div className="stat">
            <div className="k">跟桶（缓存）</div>
            <div className="v">{gap["跟桶"]}</div>
          </div>
          <div className="stat">
            <div className="k">启停红灯张数</div>
            <div className="v">{gap["启停红灯缺口张数"]}</div>
          </div>
        </div>
        <p className="muted">
          差额（桶−连击）：<strong className={gap["差额"] === 0 ? "ok-text" : "bad-text"}>{gap["差额"]}</strong>
          {" · "}互证：<span className={`tag ${gap["互证"] ? "ok" : "bad"}`}>{gap["互证"] ? "一致" : "有差"}</span>
          {" · "}灯色自洽：<span className={`tag ${gap["灯色自洽"] ? "ok" : "bad"}`}>{gap["灯色自洽"] ? "一致" : "漂移"}</span>
          {" · "}桶版本 {gap["桶版本"]} · {gap["桶刷新人"] || "—"} @ {gap["桶刷新于"] || "—"}
        </p>
        <div className="row-actions">
          <button className="btn" onClick={() => run(api.reconcileBucket(gap["桶版本"]))}>纠偏（按连击重放重算桶）</button>
          <button className="btn" onClick={() => run(api.setGapSource("streak"))}>真源=连击重放</button>
          <button className="btn" onClick={() => run(api.setGapSource("bucket"))}>真源=物化桶</button>
        </div>
        <div className="row-actions">
          <input
            className="inp"
            type="number"
            min="0"
            placeholder="手改桶为…"
            value={manual}
            onChange={(e) => setManual(e.target.value)}
          />
          <button className="btn" onClick={onManual}>手改缺口桶（核验用）</button>
        </div>
      </div>

      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>运行</th><th>探针</th><th>镜像</th><th>最近启停</th></tr>
          </thead>
          <tbody>
            {data["舱体投影"].map((r) => (
              <tr key={r.id}>
                <td>{r.name}</td>
                <td>{r.run_state}</td>
                <td>{r.probe_color} · {r.fail_streak}</td>
                <td>{r.pull_state}</td>
                <td>{r.last_order_status || "—"} {r.last_order_note || ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <table>
          <thead>
            <tr><th>舱</th><th>连击</th><th>入缺</th><th>应色</th><th>实色</th><th>色一致</th></tr>
          </thead>
          <tbody>
            {gap["明细"].map((d) => (
              <tr key={d.pod_id}>
                <td>{d.name} #{d.pod_id}</td>
                <td>{d.fail_streak}</td>
                <td><span className={`tag ${d["入缺"] ? "bad" : "ok"}`}>{d["入缺"] ? "是" : "否"}</span></td>
                <td>{d["应色"]}</td>
                <td>{d.color}</td>
                <td><span className={`tag ${d["色一致"] ? "ok" : "bad"}`}>{d["色一致"] ? "一致" : "漂移"}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
