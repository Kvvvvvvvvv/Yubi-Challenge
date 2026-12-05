## Benchmark: default-sqlite

DB `sqlite`, redis `not_configured`, workers 4 (in-process), eval `rule_only`; load generator Linux 6.18.58.1-microsoft-standard-WSL2, 18 CPUs, 7.5 GB. load generator and server share one machine; numbers are a floor for that box.

| stage | users | duration s | req | RPS | ingest RPS | p50 ms | p95 ms | p99 ms | errors % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| warmup_avg_1x | 2 | 20 | 40 | 2.0 | 0.95 | 7.1 | 38.3 | 81.6 | 0.0 |
| burst_20x | 25 | 60 | 1500 | 25.0 | 14.52 | 50.3 | 250.2 | 446.5 | 0.0 |
| scale10x_avg | 12 | 40 | 486 | 12.15 | 7.38 | 27.2 | 130.8 | 193.6 | 0.0 |
| scale10x_burst | 120 | 60 | 6566 | 109.43 | 65.37 | 50.0 | 1652.2 | 3312.1 | 0.0 |
| stress | 250 | 60 | 6989 | 116.48 | 68.83 | 919.6 | 6635.2 | 12030.0 | 0.0 |

| endpoint | requests | p50 ms | p95 ms | p99 ms | errors |
|---|---:|---:|---:|---:|---:|
| GET /v1/analytics/summary | 1595 | 74.4 | 1655.4 | 2922.1 | 0 |
| GET /v1/audits | 1565 | 19.5 | 1376.1 | 1911.9 | 0 |
| GET /v1/audits/{id} | 1617 | 17.0 | 1304.4 | 1955.1 | 0 |
| POST /v1/evaluate | 1567 | 893.2 | 8966.3 | 15682.4 | 0 |
| POST /v1/transcripts | 9237 | 198.8 | 4467.7 | 9111.3 | 0 |

Queue: 11030 audits completed, 0 failed/dead-letter; backlog 5095 when load stopped, drained in 72.9 s; worker throughput 35.08/s over the run.
Pipeline latency (rules+persist, per audit) p50 3.623 / p95 6.865 / p99 10.501 ms; end-to-end (ingest->completed) p50 71632.299 / p95 77501.01 / p99 78372.534 ms.
