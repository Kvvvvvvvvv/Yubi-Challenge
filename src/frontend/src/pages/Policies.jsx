import { useState } from "react";
import { api } from "../api.js";
import { Badge, ErrorBox, fmt, usePolling } from "../components.jsx";

export default function Policies() {
  const { data, error } = usePolling(api.policies, 15000);
  const [showJson, setShowJson] = useState(false);
  const pack = data?.content;
  return (
    <>
      <div className="page-head">
        <div><h1>Policies</h1><p>Versioned, data-driven policy packs. Publish a new version with <code>PUT /v1/policies</code>; past audits keep their version.</p></div>
        {data && <span className="badge b-rule">active v{data.active_version}</span>}
      </div>
      <ErrorBox error={error} />
      {pack && (
        <div className="grid cols-3-1">
          <div className="card">
            <h3>{pack.name} · {pack.version_label}</h3>
            <table className="tbl">
              <thead><tr><th>Policy</th><th>Category</th><th>Rules</th><th>Description</th></tr></thead>
              <tbody>{pack.policies.map((p) => (
                <tr key={p.id} style={{ cursor: "default" }}>
                  <td className="mono">{p.id}</td><td>{p.category.replaceAll("_", " ")}</td>
                  <td>{p.rules.map((r) => <div key={r.id} className="small"><Badge value={r.severity} kind={r.severity} /> <span className="mono">{r.id}</span></div>)}</td>
                  <td className="small">{p.description}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <div className="stack">
            <div className="card">
              <h3>Scoring</h3>
              <dl className="kv small">
                {Object.entries(pack.scoring.severity_weights).map(([k, w]) => <><dt key={`k${k}`}>{k} weight</dt><dd key={`v${k}`}>{w}</dd></>)}
                <dt>Warning ≥</dt><dd>{pack.scoring.thresholds.warning}</dd>
                <dt>Critical ≥</dt><dd>{pack.scoring.thresholds.critical}</dd>
                <dt>LLM finding weight</dt><dd>{pack.scoring.llm_finding_weight}</dd>
              </dl>
              <p className="small muted">score = 100 · (1 − ∏(1 − wᵢ·cᵢ/100)); any deterministic critical finding forces Critical.</p>
            </div>
            <div className="card">
              <h3>Configured product facts</h3>
              <dl className="kv small">{pack.product_facts.map((f) => (
                <><dt key={`k${f.id}`}>{f.label}</dt><dd key={`v${f.id}`}>{f.unit === "claim" ? "claim check" : `${f.min} – ${f.max}${f.unit === "percent" ? "%" : " INR"}`}</dd></>
              ))}</dl>
            </div>
            <div className="card">
              <h3>Version history</h3>
              <table className="tbl small">
                <thead><tr><th>v</th><th>Source</th><th>Created</th><th></th></tr></thead>
                <tbody>{data.versions.map((v) => (
                  <tr key={v.version} style={{ cursor: "default" }}><td>v{v.version}</td><td>{v.source}</td>
                    <td className="muted">{fmt.time(v.created_at)}</td><td>{v.is_active && <Badge value="active" kind="ok" />}</td></tr>
                ))}</tbody>
              </table>
            </div>
          </div>
        </div>
      )}
      {pack && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="spread"><h3 style={{ margin: 0 }}>Raw policy pack</h3><button onClick={() => setShowJson(!showJson)}>{showJson ? "Hide" : "Show"} JSON</button></div>
          {showJson && <pre className="json">{JSON.stringify(pack, null, 2)}</pre>}
        </div>
      )}
    </>
  );
}
