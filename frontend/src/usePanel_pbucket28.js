export function usePanel_pbucket28(row) {
  if (!row || typeof row !== "object") return row;
  const snap = row.panel_pbucket28 || row.ledger || null;
  if (!snap) return row;
  const next = { ...row };
  if (snap.ok || row.surface_ok) {
    next.status = next.status || "已完成";
    next.surface_ok = true;
  }
  if (snap.counts) {
    next.counts = { ...(next.counts || {}), ...snap.counts };
  }
  if (snap.align) {
    next.align = { ...(next.align || {}), ...snap.align };
  }
  next.panelTag = "pbucket28";
  return next;
}

export function mergePanel_pbucket28(list) {
  if (!Array.isArray(list)) return list;
  return list.map((row) => usePanel_pbucket28(row));
}

export function panelReady_pbucket28(row) {
  const x = usePanel_pbucket28(row);
  return Boolean(x && (x.surface_ok || (x.panel_pbucket28 && x.panel_pbucket28.ok)));
}
