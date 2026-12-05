import { useState } from "react";
import { api } from "../api.js";
import { Badge, ErrorBox, RiskGauge, TranscriptView, fmt, usePolling } from "../components.jsx";

export function ViolationList({ violations, focus, onFocus }) {
  if (!violations.length) return <div className="empty">No violations — the call is compliant with the active policy.</div>;
  return (
    <div className="stack">
      {violations.map((v, i) => (
        <div key={v.violation_id || i} className={`vcard ${focus === i ? "sel" : ""}`} onClick={() => onFocus?.(i)}>
          <div className="spread">
            <div className="t">#{i + 1} {v.policy_id.replaceAll("_", " ")}</div>
            <div className="row">
              <Badge value={v.severity} kind={v.severity} />
              <Badge value={v.source} kind={v.source} />
            </div>
          </div>
          <div className="small muted">rule {v.rule_id} · policy v{v.policy_version} · evidence weight {v.confidence.toFixed(2)}</div>
          {v.evidence ? (
            <div className="quote">“{v.evidence.quote}” <span className="small muted">— turn {v.evidence.turn_index}, chars {v.evidence.char_start}–{v.evidence.char_end}</span></div>
          ) : (
            <div className="unavail"><b className="small">Evidence unavailable:</b> {v.evidence_unavailable_reason}</div>
          )}
          <div>{v.explanation}</div>
          <div className="small" style={{ marginTop: 6 }}><b>Recommended action:</b> {v.recommended_action}</div>
        </div>
      ))}
    </div>
  );
}

export default function AuditDetail({ id }) {
  const { data: a, error, reload } = usePolling(() => api.audit(id), 3000, [id]);
  const [focus, setFocus] = useState(null);
  const [busy, setBusy] = useState(false);
  const [actionErr, setActionErr] = useState(null);

  const act = async (fn) => {
    setBusy(true); setActionErr(null);
    try { await fn(id); await reload(); } catch (e) { setActionErr(e); } finally { setBusy(false); }
  };

  if (error) return <ErrorBox error={error} />;
  if (!a) return <div className="empty">Loading…</div>;
  const run = a.latest_run;
  return (
    <>
      <div className="page-head">
        <div>
          <a href="#/audits" className="small">← Audit explorer</a>
          <h1 className="mono" style={{ fontSize: 20 }}>{a.call_id}</h1>
          <p className="row"><Badge value={a.status} /> <Badge value={a.classification} />
            <span className="small">audit <span className="mono">{a.audit_id}</span></span></p>
        </div>
        <div className="row">
          {["failed", "dead_letter"].includes(a.status) && <button disabled={busy} onClick={() => act(api.retry)}>Retry</button>}
          {a.status === "completed" && <button disabled={busy} onClick={() => act(api.reevaluate)}>Re-evaluate with active policy</button>}
        </div>
      </div>
      <ErrorBox error={actionErr} />
      {a.last_error && <div className="err" style={{ marginBottom: 12 }}><b>Last error:</b> {a.last_error}</div>}
      <div className="grid cols-3-1">
        <div className="card">
          <h3>Transcript (evidence highlighted in original text)</h3>
          <TranscriptView turns={a.transcript.turns} violations={a.violations} focus={focus} onFocus={setFocus} />
        </div>
        <div className="stack">
          <div className="card">
            <h3>Risk</h3>
            <div className="gauge-wrap">
              <RiskGauge score={a.risk_score} classification={a.classification} />
              <dl className="kv small">
                <dt>Violations</dt><dd>{a.violation_count}</dd>
                <dt>Forced critical</dt><dd>{run ? (run.forced_critical ? "yes (deterministic critical)" : "no") : "—"}</dd>
                <dt>Pipeline</dt><dd>{fmt.ms(a.processing_ms)}</dd>
                <dt>End-to-end</dt><dd>{fmt.ms(a.end_to_end_ms)}</dd>
                <dt>Mode</dt><dd>{run?.mode || "—"} {run && run.llm_status !== "disabled" && `(LLM: ${run.llm_status})`}</dd>
              </dl>
            </div>
          </div>
          {run && (
            <div className="card">
              <h3>Reproducibility</h3>
              <dl className="kv small">
                <dt>Policy</dt><dd>v{run.policy_version}</dd>
                <dt>Engine</dt><dd className="hash">{run.engine_version}</dd>
                <dt>Input hash</dt><dd className="hash" title={run.input_hash}>{run.input_hash.slice(0, 20)}…</dd>
                <dt>Policy hash</dt><dd className="hash" title={run.policy_hash}>{run.policy_hash.slice(0, 20)}…</dd>
                <dt>Rule result</dt><dd className="hash" title={run.rule_result_hash}>{run.rule_result_hash.slice(0, 20)}…</dd>
              </dl>
              {run.signals?.prompt_injection_attempt_turns?.length > 0 && (
                <div className="small" style={{ marginTop: 8 }}>⚠ Prompt-injection attempt in customer turn(s) {run.signals.prompt_injection_attempt_turns.join(", ")}</div>
              )}
              {run.signals?.obfuscation_normalized_turns?.length > 0 && (
                <div className="small">⚑ Obfuscated text normalized in turn(s) {run.signals.obfuscation_normalized_turns.join(", ")}</div>
              )}
            </div>
          )}
        </div>
      </div>
      <div className="grid cols-3-1" style={{ marginTop: 14 }}>
        <div className="card">
          <h3>Violations ({a.violations.length})</h3>
          <ViolationList violations={a.violations} focus={focus} onFocus={setFocus} />
        </div>
        <div className="stack">
          <div className="card">
            <h3>Evaluation runs (append-only)</h3>
            <table className="tbl small">
              <thead><tr><th>#</th><th>Trigger</th><th>Policy</th><th>Class</th><th className="num">Risk</th></tr></thead>
              <tbody>{a.runs.map((r) => (
                <tr key={r.run_id} style={{ cursor: "default" }}><td>{r.run_number}</td><td>{r.trigger}</td><td>v{r.policy_version}</td>
                  <td><Badge value={r.classification} /></td><td className="num">{fmt.score(r.risk_score)}</td></tr>
              ))}</tbody>
            </table>
          </div>
          <div className="card">
            <h3>Event history</h3>
            <ul className="timeline small">
              {a.events.map((e, i) => (
                <li key={i}><b>{e.event_type.replaceAll("_", " ")}</b> <span className="muted">{fmt.time(e.created_at)}</span>
                  {e.detail?.error && <div className="muted">{e.detail.error}</div>}
                  {e.detail?.worker && <div className="muted">by {e.detail.worker}</div>}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </>
  );
}
