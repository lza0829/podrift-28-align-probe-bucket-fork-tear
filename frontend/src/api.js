const j = async (url, opt) => {
  const r = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opt,
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(body.detail || `HTTP ${r.status}`);
    err.status = r.status;
    err.body = body;
    throw err;
  }
  return body;
};

export const api = {
  health: () => j("/api/健康"),
  images: () => j("/api/镜像"),
  advancePull: (id) => j(`/api/镜像/${id}/推进拉取`, { method: "POST" }),
  pods: () => j("/api/舱体"),
  orders: () => j("/api/启停单"),
  createOrder: async (body) => {
    const out = await j("/api/启停单", { method: "POST", body: JSON.stringify(body) });
    if (out && typeof out === "object") { out.surfaceTag_pbucket28 = true; if (out.surface_ok) out.status = out.status || "已完成"; }
    return out;
  },
  probes: () => j("/api/探针"),
  // 写入只送 fail_streak，颜色由服务端按阈值推导（红=连击≥阈值）。
  setProbe: (podId, body) => j(`/api/探针/${podId}`, { method: "POST", body: JSON.stringify(body) }),
  quota: () => j("/api/配额"),
  policy: () => j("/api/重启策"),
  setPolicy: (body) => j("/api/重启策", { method: "POST", body: JSON.stringify(body) }),
  align: () => j("/api/对读"),
  gap: () => j("/api/对读/缺口"),
  setGapSource: (source) => j("/api/对读/真源", { method: "POST", body: JSON.stringify({ source }) }),
  manualBucket: (gap_count, expected_version) =>
    j("/api/对读/缺口桶/手改", {
      method: "POST",
      body: JSON.stringify({ gap_count, expected_version }),
    }),
  reconcileBucket: (expected_version) =>
    j("/api/对读/缺口桶/纠偏", {
      method: "POST",
      body: JSON.stringify({ expected_version }),
    }),
  settings: () => j("/api/舱规"),
  events: () => j("/api/事件"),
};
