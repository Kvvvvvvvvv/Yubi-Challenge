import { useState } from "react";
import { api } from "../api.js";
import { CLASS_COLORS, ErrorBox, LineChart, SeverityBars, fmt, usePolling } from "../components.jsx";

export default function Analytics() {
  const [bucket, setBucket] = useState("hour");
  const { data: t, error } = usePolling(() => api.trend(bucket, 14), 10000, [bucket]);
  const { data: v } = usePolling(api.violations, 10000);
  const { data: s } = usePolling(api.summary, 10000);
  const series = t?.series || [];
  const labels = series.map((p) => (bucket === "hour" ? p.bucket.slice(5) : p.bucket.slice(5)));
  const lat = s?.latency_ms || {};
  return (
    <>
      <div className="page-head">
        <div><h1>Analytics</h1><p>Violation distribution, compliance trend and pipeline latency (completed audits).</p></div>
        <select value={bucket} onChange={(e) => setBucket(e.target.value)}>
          <option value="hour">Hourly</option><option value="day">Daily</option>
        </select>
      </div>
      <ErrorBox error={error} />
      <div className="grid cols-2">
        <div className="card">
          <h3>Audits per {bucket} by class</h3>
          <LineChart labels={labels} series={["compliant", "warning", "critical"].map((k) => ({
            label: k, color: CLASS_COLORS[k], values: series.map((p) => p[k]) }))} />
          <div className="legend">{Object.entries(CLASS_COLORS).map(([k, c]) => <span key={k}><i style={{ background: c }} />{k}</span>)}</div>
        </div>
        <div className="card">
          <h3>Compliance rate trend</h3>
          <LineChart labels={labels} yMax={100} yFormat={(x) => `${Math.round(x)}%`}
            series={[{ label: "compliance", color: "#0ea5e9", values: series.map((p) => p.compliance_rate_pct) }]} />
        </div>
        <div className="card">
          <h3>Average latency per {bucket}</h3>
          <LineChart labels={labels} yFormat={(x) => `${x.toFixed(x < 10 ? 1 : 0)}ms`} series={[
            { label: "pipeline", color: "#4338ca", values: series.map((p) => p.avg_pipeline_ms) },
            { label: "end-to-end", color: "#0ea5e9", values: series.map((p) => p.avg_end_to_end_ms) }]} />
          <div className="legend"><span><i style={{ background: "#4338ca" }} />pipeline (rules + scoring)</span><span><i style={{ background: "#0ea5e9" }} />end-to-end (queue wait incl.)</span></div>
          <dl className="kv small" style={{ marginTop: 10 }}>
            <dt>Pipeline p50 / p95 / p99</dt><dd>{fmt.ms(lat.pipeline_p50)} / {fmt.ms(lat.pipeline_p95)} / {fmt.ms(lat.pipeline_p99)}</dd>
            <dt>End-to-end p50 / p95 / p99</dt><dd>{fmt.ms(lat.end_to_end_p50)} / {fmt.ms(lat.end_to_end_p95)} / {fmt.ms(lat.end_to_end_p99)}</dd>
            <dt>Sample</dt><dd>last {lat.sample_size ?? 0} completed audits</dd>
          </dl>
        </div>
        <div className="card">
          <h3>Category statistics</h3>
          <SeverityBars rows={(v?.by_category || []).map((c) => ({ label: c.category, total: c.total, parts: c.by_severity }))} />
          <table className="tbl small" style={{ marginTop: 12 }}>
            <thead><tr><th>Policy</th><th className="num">Violations</th><th className="num">Audits affected</th></tr></thead>
            <tbody>{(v?.by_policy || []).map((p) => (
              <tr key={p.policy_id} style={{ cursor: "default" }}><td>{p.policy_id}</td><td className="num">{p.violations}</td><td className="num">{p.audits}</td></tr>
            ))}</tbody>
          </table>
          <div className="small muted" style={{ marginTop: 8 }}>
            Sources: {Object.entries(v?.by_source || {}).map(([k, n]) => `${k} ${n}`).join(" · ") || "—"}
          </div>
        </div>
      </div>
    </>
  );
}
