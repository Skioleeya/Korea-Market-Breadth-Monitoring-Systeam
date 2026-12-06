export async function fetchHealthInfo() {
  const resp = await fetch("/api/health", { cache: "no-store" });
  if (!resp.ok) {
    throw new Error(`GET /api/health failed with HTTP ${resp.status}`);
  }
  return resp.json();
}

export async function fetchArchiveDates() {
  const resp = await fetch("/api/archives", { cache: "no-store" });
  if (!resp.ok) {
    throw new Error(`GET /api/archives failed with HTTP ${resp.status}`);
  }
  const body = await resp.json();
  return body.dates || [];
}

export async function fetchArchivedDay(tradeDate, tier) {
  const encodedDate = encodeURIComponent(tradeDate);
  const encodedTier = encodeURIComponent(String(tier));
  const resp = await fetch(`/api/archive/${encodedDate}?tier=${encodedTier}`, {
    cache: "no-store",
  });
  if (!resp.ok) {
    const errBody = await resp.json().catch(() => ({}));
    throw new Error(errBody.detail || `HTTP ${resp.status}`);
  }
  return resp.json();
}
