import { api } from "../api.js";
import { navigate } from "../App.jsx";
import { Badge, CLASS_COLORS, Donut, ErrorBox, Kpi, SeverityBars, fmt, usePolling } from "../components.jsx";

export default function Dashboard() {
  const { data: s, error } = usePolling(api.summary, 4000);
  const { data: v } = usePolling(api.violations, 8000);
  const { data: recent } = usePolling(() => api.audits({ classification: "critical", limit: 8 }), 6000);

  const lat = s?.latency_ms || {};
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Compliance overview</h1>
          <p>Live audit results for autonomous voice-agent calls. Auto-refreshes every few seconds.</p>
        </div>
        <button onClick={() => navigate("evaluate")} className="primary">Evaluate a transcript</button>
      </div>
      <ErrorBox error={error} />
      <div className="grid kpis">
        <Kpi label="Total analyzed" value={fmt.num(s?.total_analyzed)} sub={`${fmt.num(s?.total_received)} received`} />
        <Kpi label="Compliant" value={fmt.num(s?.compliant)} tone="ok" />
        <Kpi label="Flagged" value={fmt.num(s?.flagged)} sub={`${fmt.num(s?.warning)} warning`} tone="warn" />
        <Kpi label="Critical" value={fmt.num(s?.critical)} tone="crit" />
        <Kpi label="Compliance rate" value={fmt.pct(s?.compliance_rate_pct)} />
        <Kpi label="Avg pipeline latency" value={fmt.ms(lat.pipeline_avg)} sub={`p95 ${fmt.ms(lat.pipeline_p95)}`} />
        <Kpi label="End-to-end p95" value={fmt.ms(lat.end_to_end_p95)} sub="ingest → audited" />
      </div>
      <div className="grid cols-3-1">
        <div className="card">
          <h3>Violations by category (latest run per audit)</h3>
          <SeverityBars rows={(v?.by_category || []).map((c) => ({ label: c.category, total: c.total, parts: c.by_severity }))} />
        </div>
        <div className="card">
          <h3>Classification</h3>
          <div className="row" style={{ justifyContent: "center" }}>
            <Donut parts={["compliant", "warning", "critical"].map((k) => ({ label: k, value: s?.[k] || 0, color: CLASS_COLORS[k] }))} />
          </div>
          <div className="legend" style={{ justifyContent: "center", marginTop: 8 }}>
            {Object.entries(CLASS_COLORS).map(([k, c]) => <span key={k}><i style={{ background: c }} />{k} ({s?.[k] ?? 0})</span>)}
          </div>
          <div className="small muted" style={{ marginTop: 10 }}>
            Queue: {Object.entries(s?.status_counts || {}).filter(([, n]) => n).map(([k, n]) => `${k} ${n}`).join(" · ") || "empty"}
          </div>
        </div>
      </div>
      <div className="card" style={{ marginTop: 14 }}>
        <div className="spread"><h3>Latest critical audits</h3><a href="#/audits?classification=critical">View all →</a></div>
        <table className="tbl">
          <thead><tr><th>Call ID</th><th>Class</th><th className="num">Risk</th><th className="num">Violations</th><th>Policy v</th><th>Created</th></tr></thead>
          <tbody>
            {(recent?.items || []).map((a) => (
              <tr key={a.audit_id} onClick={() => navigate(`audits/${a.audit_id}`)}>
                <td className="mono">{a.call_id}</td><td><Badge value={a.classification} /></td>
                <td className="num">{fmt.score(a.risk_score)}</td><td className="num">{a.violation_count}</td>
                <td>v{a.policy_version}</td><td className="small muted">{fmt.time(a.created_at)}</td>
              </tr>
            ))}
            {recent && !recent.items.length && <tr><td colSpan="6" className="empty">No critical audits</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
