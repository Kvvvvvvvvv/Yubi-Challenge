## Benchmark: exp-w4

DB `sqlite`, redis `not_configured`, workers 4 (in-process), eval `rule_only`; load generator Linux 6.18.58.1-microsoft-standard-WSL2, 18 CPUs, 7.5 GB. load generator and server share one machine; numbers are a floor for that box.

| stage | users | duration s | req | RPS | ingest RPS | p50 ms | p95 ms | p99 ms | errors % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| warmup_avg_1x | 2 | 5 | 10 | 2.0 | 1.4 | 16.5 | 68.4 | 68.4 | 0.0 |
| burst_20x | 25 | 15 | 375 | 25.0 | 14.8 | 87.6 | 350.2 | 464.2 | 0.0 |
| scale10x_avg | 12 | 10 | 125 | 12.5 | 7.0 | 36.6 | 172.3 | 247.0 | 0.0 |
| scale10x_burst | 120 | 15 | 1540 | 102.67 | 63.53 | 93.2 | 2173.4 | 3820.3 | 0.0 |
| stress | 250 | 15 | 2150 | 143.33 | 86.0 | 519.1 | 4288.2 | 7392.8 | 0.0 |

| endpoint | requests | p50 ms | p95 ms | p99 ms | errors |
|---|---:|---:|---:|---:|---:|
| GET /v1/analytics/summary | 432 | 57.9 | 966.0 | 1415.2 | 0 |
| GET /v1/audits | 431 | 33.0 | 792.1 | 1151.2 | 0 |
| GET /v1/audits/{id} | 396 | 35.5 | 960.7 | 1356.2 | 0 |
| POST /v1/evaluate | 399 | 772.0 | 5076.8 | 9271.4 | 0 |
| POST /v1/transcripts | 2542 | 274.8 | 3383.6 | 6393.4 | 0 |

Queue: 3166 audits completed, 0 failed/dead-letter; backlog 1758 when load stopped, drained in 23.5 s; worker throughput 37.22/s over the run.
Pipeline latency (rules+persist, per audit) p50 3.708 / p95 8.066 / p99 14.991 ms; end-to-end (ingest->completed) p50 21486.129 / p95 22523.44 / p99 23134.431 ms.
