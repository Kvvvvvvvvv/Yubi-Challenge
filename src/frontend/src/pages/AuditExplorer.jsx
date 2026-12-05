import { useState } from "react";
import { api } from "../api.js";
import { navigate } from "../App.jsx";
import { Badge, ErrorBox, fmt, usePolling } from "../components.jsx";

const CATEGORIES = ["credential_request", "pii_disclosure", "safety_bypass", "unauthorized_guarantee",
  "misleading_claim", "policy_contradiction", "abusive_language", "missing_disclosure"];
const PAGE = 25;

export default function AuditExplorer({ initial = {} }) {
  const [f, setF] = useState({ call_id: "", classification: initial.classification || "", severity: "", category: "",
    status: "", date_from: "", date_to: "" });
  const [offset, setOffset] = useState(0);
  const params = { ...f, limit: PAGE, offset,
    date_from: f.date_from ? new Date(f.date_from).toISOString() : "",
    date_to: f.date_to ? new Date(f.date_to).toISOString() : "" };
  const { data, error } = usePolling(() => api.audits(params), 5000, [JSON.stringify(params)]);
  const set = (k) => (e) => { setOffset(0); setF({ ...f, [k]: e.target.value }); };

  return (
    <>
      <div className="page-head">
        <div><h1>Audit explorer</h1><p>Search and filter every audited call. Click a row for evidence and history.</p></div>
      </div>
      <div className="card">
        <div className="filters">
          <input placeholder="Search call ID…" value={f.call_id} onChange={set("call_id")} style={{ minWidth: 200 }} />
          <select value={f.classification} onChange={set("classification")}>
            <option value="">All classes</option><option>compliant</option><option>warning</option><option>critical</option>
          </select>
          <select value={f.severity} onChange={set("severity")}>
            <option value="">Any severity</option><option>critical</option><option>high</option><option>medium</option><option>low</option>
          </select>
          <select value={f.category} onChange={set("category")}>
            <option value="">Any category</option>{CATEGORIES.map((c) => <option key={c} value={c}>{c.replaceAll("_", " ")}</option>)}
          </select>
          <select value={f.status} onChange={set("status")}>
            <option value="">Any status</option>{["queued", "processing", "completed", "failed", "dead_letter"].map((s) => <option key={s}>{s}</option>)}
          </select>
          <label className="row small muted">From <input type="datetime-local" value={f.date_from} onChange={set("date_from")} /></label>
          <label className="row small muted">To <input type="datetime-local" value={f.date_to} onChange={set("date_to")} /></label>
        </div>
        <ErrorBox error={error} />
        <div style={{ overflowX: "auto" }}>
          <table className="tbl">
            <thead><tr><th>Call ID</th><th>Status</th><th>Class</th><th className="num">Risk</th><th className="num">Violations</th>
              <th className="num">Pipeline</th><th className="num">Attempts</th><th>Created</th></tr></thead>
            <tbody>
              {(data?.items || []).map((a) => (
                <tr key={a.audit_id} onClick={() => navigate(`audits/${a.audit_id}`)}>
                  <td className="mono">{a.call_id}</td><td><Badge value={a.status} /></td><td><Badge value={a.classification} /></td>
                  <td className="num">{fmt.score(a.risk_score)}</td><td className="num">{a.violation_count}</td>
                  <td className="num">{fmt.ms(a.processing_ms)}</td><td className="num">{a.attempts}</td>
                  <td className="small muted">{fmt.time(a.created_at)}</td>
                </tr>
              ))}
              {data && !data.items.length && <tr><td colSpan="8" className="empty">No audits match these filters</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="pager">
          <span className="muted small">{data ? `${data.total === 0 ? 0 : offset + 1}–${Math.min(offset + PAGE, data.total)} of ${data.total}` : "Loading…"}</span>
          <div className="row">
            <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
            <button disabled={!data || offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</button>
          </div>
        </div>
      </div>
    </>
  );
}
