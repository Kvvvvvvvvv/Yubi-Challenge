## Benchmark: exp-w1

DB `sqlite`, redis `not_configured`, workers 4 (in-process), eval `rule_only`; load generator Linux 6.18.58.1-microsoft-standard-WSL2, 18 CPUs, 7.5 GB. load generator and server share one machine; numbers are a floor for that box.

| stage | users | duration s | req | RPS | ingest RPS | p50 ms | p95 ms | p99 ms | errors % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| warmup_avg_1x | 2 | 5 | 10 | 2.0 | 1.2 | 11.2 | 50.3 | 50.3 | 0.0 |
| burst_20x | 25 | 15 | 375 | 25.0 | 15.07 | 175.3 | 492.9 | 663.3 | 0.0 |
| scale10x_avg | 12 | 10 | 121 | 12.1 | 8.2 | 91.8 | 227.2 | 353.4 | 0.0 |
| scale10x_burst | 120 | 15 | 1056 | 70.4 | 41.07 | 1365.3 | 3291.5 | 5429.6 | 0.0 |
| stress | 250 | 15 | 842 | 56.13 | 36.2 | 4029.2 | 6231.1 | 7697.6 | 0.0 |

| endpoint | requests | p50 ms | p95 ms | p99 ms | errors |
|---|---:|---:|---:|---:|---:|
| GET /v1/analytics/summary | 235 | 2244.7 | 6234.7 | 6347.6 | 0 |
| GET /v1/audits | 243 | 1363.9 | 4629.5 | 4826.3 | 0 |
| GET /v1/audits/{id} | 234 | 1190.8 | 4312.2 | 4448.0 | 0 |
| POST /v1/evaluate | 219 | 1747.4 | 6446.9 | 9851.7 | 0 |
| POST /v1/transcripts | 1473 | 1431.6 | 4834.3 | 6648.2 | 0 |

Queue: 1880 audits completed, 0 failed/dead-letter; backlog 1139 when load stopped, drained in 19.0 s; worker throughput 23.47/s over the run.
Pipeline latency (rules+persist, per audit) p50 3.455 / p95 7.008 / p99 11.408 ms; end-to-end (ingest->completed) p50 19205.41 / p95 30168.63 / p99 30539.854 ms.
