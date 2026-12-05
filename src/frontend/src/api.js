// Thin API client. All data shown in the UI comes from these endpoints — nothing is mocked.
async function request(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = { error: { message: text } };
  }
  if (!res.ok && res.status !== 207) {
    const err = new Error(body?.error?.message || `HTTP ${res.status}`);
    err.status = res.status;
    err.body = body;
    throw err;
  }
  return body;
}

const qs = (params) =>
  Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
    .join("&");

export const api = {
  summary: () => request("/v1/analytics/summary"),
  violations: () => request("/v1/analytics/violations"),
  trend: (bucket = "hour", days = 14) => request(`/v1/analytics/trend?${qs({ bucket, days })}`),
  health: () => request("/v1/health"),
  audits: (params) => request(`/v1/audits?${qs(params)}`),
  audit: (id) => request(`/v1/audits/${id}`),
  retry: (id) => request(`/v1/audits/${id}/retry`, { method: "POST" }),
  reevaluate: (id) => request(`/v1/audits/${id}/reevaluate`, { method: "POST" }),
  evaluate: (payload, key) =>
    request("/v1/evaluate", {
      method: "POST",
      body: JSON.stringify(payload),
      headers: key ? { "Idempotency-Key": key } : {},
    }),
  policies: () => request("/v1/policies"),
};
