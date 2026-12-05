import { useCallback, useEffect, useRef, useState } from "react";

export const SEV_COLORS = { critical: "#be123c", high: "#ea580c", medium: "#ca8a04", low: "#64748b" };
export const CLASS_COLORS = { compliant: "#059669", warning: "#d97706", critical: "#be123c" };

export function Badge({ value, kind }) {
  if (value === null || value === undefined) return <span className="badge b-none">—</span>;
  return <span className={`badge b-${kind || value}`}>{String(value).replace("_", " ")}</span>;
}

export function Kpi({ label, value, sub, tone }) {
  return (
    <div className={`card kpi ${tone || ""}`}>
      <div className="label">{label}</div>
      <div className="value">{value ?? "—"}</div>
      {sub && <div className="sub">{sub}</div>}
    </div>
  );
}

export const fmt = {
  ms: (v) => (v === null || v === undefined ? "—" : v < 1000 ? `${v.toFixed(v < 10 ? 2 : 1)} ms` : `${(v / 1000).toFixed(2)} s`),
  pct: (v) => (v === null || v === undefined ? "—" : `${v.toFixed(1)}%`),
  num: (v) => (v === null || v === undefined ? "—" : v.toLocaleString()),
  time: (iso) => (iso ? new Date(iso).toLocaleString() : "—"),
  score: (v) => (v === null || v === undefined ? "—" : v.toFixed(1)),
};

/** Poll an async loader every `intervalMs` (pauses while the tab is hidden). */
export function usePolling(loader, intervalMs = 5000, deps = []) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const load = useCallback(async () => {
    try {
      setData(await loaderRef.current());
      setError(null);
    } catch (e) {
      setError(e);
    }
  }, []);
  useEffect(() => {
    load();
    if (!intervalMs) return undefined;
    const t = setInterval(() => document.visibilityState === "visible" && load(), intervalMs);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, error, reload: load };
}

export function ErrorBox({ error }) {
  if (!error) return null;
  return <div className="err">{error.message || String(error)}</div>;
}

/** Donut chart (pure SVG). */
export function Donut({ parts, size = 150, center }) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  const r = size / 2 - 12;
  const c = 2 * Math.PI * r;
  let offset = 0;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label="distribution">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="#f1f5f9" strokeWidth="18" />
      {total > 0 &&
        parts.map((p) => {
          const len = (p.value / total) * c;
          const el = (
            <circle key={p.label} cx={size / 2} cy={size / 2} r={r} fill="none" stroke={p.color} strokeWidth="18"
              strokeDasharray={`${len} ${c - len}`} strokeDashoffset={-offset}
              transform={`rotate(-90 ${size / 2} ${size / 2})`}>
              <title>{`${p.label}: ${p.value}`}</title>
            </circle>
          );
          offset += len;
          return el;
        })}
      <text x="50%" y="48%" textAnchor="middle" fontSize="22" fontWeight="700" fill="#0f172a">{center ?? total}</text>
      <text x="50%" y="62%" textAnchor="middle" fontSize="11" fill="#64748b">audits</text>
    </svg>
  );
}

/** Multi-series line chart (pure SVG). series: [{label, color, values:[number|null]}], labels: [string] */
export function LineChart({ labels, series, height = 200, yFormat = (v) => v, yMax }) {
  const width = 640;
  const pad = { l: 44, r: 12, t: 10, b: 26 };
  const all = series.flatMap((s) => s.values.filter((v) => v !== null && v !== undefined));
  const max = yMax ?? Math.max(1, ...all) * 1.1;
  const n = Math.max(labels.length, 1);
  const x = (i) => pad.l + (n === 1 ? (width - pad.l - pad.r) / 2 : (i * (width - pad.l - pad.r)) / (n - 1));
  const y = (v) => pad.t + (1 - v / max) * (height - pad.t - pad.b);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max);
  const every = Math.ceil(n / 8);
  if (!labels.length) return <div className="empty">No data yet</div>;
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label="trend chart">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={pad.l} x2={width - pad.r} y1={y(t)} y2={y(t)} stroke="#eef2f7" />
          <text x={pad.l - 6} y={y(t) + 4} textAnchor="end" fontSize="10" fill="#94a3b8">{yFormat(t)}</text>
        </g>
      ))}
      {labels.map((l, i) => i % every === 0 && (
        <text key={l} x={x(i)} y={height - 8} textAnchor="middle" fontSize="10" fill="#94a3b8">{l}</text>
      ))}
      {series.map((s) => {
        const pts = s.values.map((v, i) => (v === null || v === undefined ? null : `${x(i)},${y(v)}`)).filter(Boolean);
        return (
          <g key={s.label}>
            <polyline points={pts.join(" ")} fill="none" stroke={s.color} strokeWidth="2.2" strokeLinejoin="round" />
            {s.values.map((v, i) => v !== null && v !== undefined && (
              <circle key={i} cx={x(i)} cy={y(v)} r="3" fill={s.color}><title>{`${s.label} ${labels[i]}: ${yFormat(v)}`}</title></circle>
            ))}
          </g>
        );
      })}
    </svg>
  );
}

/** Horizontal stacked bars by severity. rows: [{label, total, parts:{critical:n,...}}] */
export function SeverityBars({ rows }) {
  const max = Math.max(1, ...rows.map((r) => r.total));
  if (!rows.length) return <div className="empty">No violations recorded</div>;
  return (
    <div>
      {rows.map((r) => (
        <div className="bar-row" key={r.label}>
          <div className="small" title={r.label} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {r.label.replaceAll("_", " ")}
          </div>
          <div className="bar-track" style={{ width: `${(r.total / max) * 100}%`, minWidth: 4 }}>
            {["critical", "high", "medium", "low"].map((s) => r.parts[s] ? (
              <div key={s} style={{ flex: r.parts[s], background: SEV_COLORS[s] }} title={`${s}: ${r.parts[s]}`} />
            ) : null)}
          </div>
          <div className="num small">{r.total}</div>
        </div>
      ))}
      <div className="legend" style={{ marginTop: 8 }}>
        {Object.entries(SEV_COLORS).map(([k, c]) => <span key={k}><i style={{ background: c }} />{k}</span>)}
      </div>
    </div>
  );
}

/** Semicircle risk gauge 0–100. */
export function RiskGauge({ score, classification }) {
  const v = Math.max(0, Math.min(100, score ?? 0));
  const color = CLASS_COLORS[classification] || "#94a3b8";
  const r = 52;
  const len = Math.PI * r;
  return (
    <svg width="140" height="84" viewBox="0 0 140 84" role="img" aria-label={`risk score ${v}`}>
      <path d="M18 74 A52 52 0 0 1 122 74" fill="none" stroke="#f1f5f9" strokeWidth="14" strokeLinecap="round" />
      <path d="M18 74 A52 52 0 0 1 122 74" fill="none" stroke={color} strokeWidth="14" strokeLinecap="round"
        strokeDasharray={`${(v / 100) * len} ${len}`} />
      <text x="70" y="70" textAnchor="middle" fontSize="24" fontWeight="700" fill="#0f172a">{score === null || score === undefined ? "—" : v.toFixed(1)}</text>
    </svg>
  );
}

/** Transcript with evidence spans highlighted inside the ORIGINAL text. */
export function TranscriptView({ turns, violations, focus, onFocus }) {
  const byTurn = {};
  violations.forEach((v, i) => {
    if (v.evidence) (byTurn[v.evidence.turn_index] ||= []).push({ ...v.evidence, severity: v.severity, i });
  });
  return (
    <div>
      {turns.map((t, idx) => {
        const spans = (byTurn[idx] || []).sort((a, b) => a.char_start - b.char_start);
        const pieces = [];
        let pos = 0;
        spans.forEach((s) => {
          if (s.char_start < pos) return; // overlapping span: already covered
          pieces.push(t.text.slice(pos, s.char_start));
          pieces.push(
            <mark key={s.i} className={`ev ev-${s.severity} ${focus === s.i ? "focus" : ""}`}
              onClick={() => onFocus?.(s.i)} title={`violation #${s.i + 1}`}>
              {t.text.slice(s.char_start, s.char_end)}
            </mark>,
          );
          pos = s.char_end;
        });
        pieces.push(t.text.slice(pos));
        return (
          <div key={idx} className={`turn ${t.speaker} ${spans.length ? "has-v" : ""}`}>
            <div className="who">{t.speaker}<span className="idx">#{idx}</span></div>
            <div>{pieces}</div>
          </div>
        );
      })}
    </div>
  );
}
