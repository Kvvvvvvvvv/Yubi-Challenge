import { api } from "../api.js";
import { Badge, ErrorBox, usePolling } from "../components.jsx";

const ORDER = ["api", "database", "queue", "worker", "redis", "ai_provider"];
const TITLES = { api: "API", database: "Database", queue: "Queue", worker: "Workers", redis: "Redis", ai_provider: "AI provider" };

function Detail({ value }) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") {
    return (
      <dl className="kv">
        {Object.entries(value).map(([k, v]) => <><dt key={`k${k}`}>{k}</dt><dd key={`v${k}`}>{typeof v === "object" ? JSON.stringify(v) : String(v)}</dd></>)}
      </dl>
    );
  }
  return String(value);
}

export default function Health() {
  const { data, error } = usePolling(api.health, 3000);
  return (
    <>
      <div className="page-head">
        <div><h1>System health</h1><p>Live status of every component (refreshes every 3 s).</p></div>
        {data && <Badge value={data.status} />}
      </div>
      <ErrorBox error={error} />
      <div className="grid cols-2">
        {ORDER.filter((k) => data?.components?.[k]).map((k) => {
          const { status, ...rest } = data.components[k];
          return (
            <div className="card" key={k}>
              <div className="spread"><h3 style={{ margin: 0 }}>{TITLES[k]}</h3><Badge value={status} /></div>
              <div className="small" style={{ marginTop: 10 }}>
                <dl className="kv">
                  {Object.entries(rest).map(([kk, v]) => (
                    <><dt key={`k${kk}`}>{kk.replaceAll("_", " ")}</dt><dd key={`v${kk}`}>{typeof v === "object" && v !== null ? <Detail value={v} /> : String(v)}</dd></>
                  ))}
                </dl>
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}
