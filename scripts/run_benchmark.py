"""Benchmark runner: drives the Locust burst workload against a running VoiceGuard and records
only measured numbers.

    python scripts/run_benchmark.py --host http://localhost:8000 [--quick] [--label sqlite]

Writes ``load_tests/results/<label>.json`` and ``<label>.md`` containing:
  * environment (host CPU / RAM / OS, DB dialect, worker count from /v1/health)
  * per-stage offered users, achieved RPS, p50/p95/p99, error rate (HTTP side, from Locust)
  * queue side: audits completed during the run, time to drain the backlog after the load
    stopped, worker throughput, and pipeline / end-to-end latency percentiles from the API
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def get(host: str, path: str) -> dict:
    with urllib.request.urlopen(host + path, timeout=30) as r:  # noqa: S310 - local benchmark target
        return json.loads(r.read())


def wait_healthy(host: str, timeout: float = 120) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            h = get(host, "/v1/health")
            if h.get("status") in ("ok", "degraded"):
                return h
        except Exception:  # noqa: BLE001 - still starting
            pass
        time.sleep(1)
    sys.exit(f"{host} not healthy after {timeout}s")


def depth(h: dict) -> dict:
    return h["components"]["queue"]["depth"]


def environment(h: dict) -> dict:
    mem_gb = None
    try:
        import psutil

        mem_gb = round(psutil.virtual_memory().total / 2**30, 1)
    except ImportError:
        pass
    comp = h["components"]
    return {
        "load_generator_os": f"{platform.system()} {platform.release()}",
        "load_generator_cpus": os.cpu_count(),
        "load_generator_mem_gb": mem_gb,
        "python": platform.python_version(),
        "db": comp["database"].get("dialect"),
        "redis": comp["redis"]["status"],
        "worker_mode": comp["worker"].get("mode"),
        "workers": comp["worker"].get("workers"),
        "eval_mode": comp["ai_provider"].get("mode"),
        "note": "load generator and server share one machine; numbers are a floor for that box",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="http://localhost:8000")
    ap.add_argument("--label", default="benchmark")
    ap.add_argument("--quick", action="store_true", help="quarter-length stages (smoke run)")
    ap.add_argument("--out-dir", type=Path, default=ROOT / "load_tests" / "results")
    args = ap.parse_args()

    h0 = wait_healthy(args.host)
    env_info = environment(h0)
    before = depth(h0)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stage_json = args.out_dir / f"{args.label}.stages.tmp"
    env = {**os.environ, "VG_BENCH_OUT": str(stage_json)}
    if args.quick:
        env["VG_BENCH_QUICK"] = "1"

    t_start = time.time()
    proc = subprocess.run(
        [sys.executable, "-m", "locust", "-f", str(ROOT / "load_tests" / "locustfile.py"), "--headless",
         "--host", args.host, "--only-summary", "--loglevel", "WARNING"],
        env=env, cwd=ROOT, check=False,
    )
    t_load_end = time.time()
    if proc.returncode not in (0, 1) or not stage_json.exists():  # locust exits 1 when any request failed
        sys.exit(f"locust did not complete (exit {proc.returncode}); no results written")

    # drain: wait until nothing is queued or processing (cap 10 min)
    backlog_at_end = None
    while True:
        d = depth(get(args.host, "/v1/health"))
        if backlog_at_end is None:
            backlog_at_end = d["queued"] + d["processing"]
        if d["queued"] + d["processing"] == 0 or time.time() - t_load_end > 600:
            break
        time.sleep(1)
    t_drained = time.time()
    after = d
    completed = after["completed"] - before["completed"]
    summary = get(args.host, "/v1/analytics/summary")

    result = {
        "label": args.label,
        "environment": env_info,
        "locust_exit_code": proc.returncode,
        "http": json.loads(stage_json.read_text()) if stage_json.exists() else None,
        "queue": {
            "load_duration_s": round(t_load_end - t_start, 1),
            "backlog_when_load_stopped": backlog_at_end,
            "drain_after_load_s": round(t_drained - t_load_end, 1),
            "audits_completed": completed,
            "failed_or_dead_letter": (after["failed"] - before["failed"]) + (after["dead_letter"] - before["dead_letter"]),
            "worker_throughput_per_s": round(completed / max(t_drained - t_start, 1e-9), 2),
            "latency_ms_recent_audits": summary.get("latency_ms"),
        },
    }
    stage_json.unlink(missing_ok=True)
    (args.out_dir / f"{args.label}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (args.out_dir / f"{args.label}.md").write_text(render_md(result), encoding="utf-8")
    print(render_md(result))


def render_md(r: dict) -> str:
    e = r["environment"]
    lines = [f"## Benchmark: {r['label']}", "",
             f"DB `{e['db']}`, redis `{e['redis']}`, workers {e['workers']} ({e['worker_mode']}), "
             f"eval `{e['eval_mode']}`; load generator {e['load_generator_os']}, {e['load_generator_cpus']} CPUs, "
             f"{e['load_generator_mem_gb']} GB. {e['note']}.", "",
             "| stage | users | duration s | req | RPS | ingest RPS | p50 ms | p95 ms | p99 ms | errors % |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for s in (r["http"] or {}).get("stages", []):
        lines.append(f"| {s['stage']} | {s['users']} | {s['duration_s']} | {s['requests']} | {s['rps']} | "
                     f"{s['ingest_rps']} | {s['p50_ms']} | {s['p95_ms']} | {s['p99_ms']} | {s['error_rate_pct']} |")
    lines += ["", "| endpoint | requests | p50 ms | p95 ms | p99 ms | errors |", "|---|---:|---:|---:|---:|---:|"]
    for ep, s in (r["http"] or {}).get("by_endpoint", {}).items():
        lines.append(f"| {ep} | {s['requests']} | {s['p50_ms']} | {s['p95_ms']} | {s['p99_ms']} | {s['errors']} |")
    q = r["queue"]
    lat = q.get("latency_ms_recent_audits") or {}
    lines += ["", f"Queue: {q['audits_completed']} audits completed, {q['failed_or_dead_letter']} failed/dead-letter; "
              f"backlog {q['backlog_when_load_stopped']} when load stopped, drained in {q['drain_after_load_s']} s; "
              f"worker throughput {q['worker_throughput_per_s']}/s over the run.",
              f"Pipeline latency (rules+persist, per audit) p50 {lat.get('pipeline_p50')} / p95 {lat.get('pipeline_p95')} / "
              f"p99 {lat.get('pipeline_p99')} ms; end-to-end (ingest->completed) p50 {lat.get('end_to_end_p50')} / "
              f"p95 {lat.get('end_to_end_p95')} / p99 {lat.get('end_to_end_p99')} ms.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
