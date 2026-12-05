## Benchmark: full-postgres

DB `postgresql`, redis `ok`, workers 8 (external), eval `rule_only`; load generator Linux 6.18.58.1-microsoft-standard-WSL2, 18 CPUs, 7.5 GB. load generator and server share one machine; numbers are a floor for that box.

| stage | users | duration s | req | RPS | ingest RPS | p50 ms | p95 ms | p99 ms | errors % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| warmup_avg_1x | 2 | 20 | 40 | 2.0 | 0.95 | 13.6 | 44.7 | 108.6 | 0.0 |
| burst_20x | 25 | 60 | 1500 | 25.0 | 14.75 | 61.9 | 132.8 | 157.4 | 0.0 |
| scale10x_avg | 12 | 40 | 483 | 12.07 | 6.7 | 25.3 | 72.7 | 110.6 | 0.0 |
| scale10x_burst | 120 | 60 | 5395 | 89.92 | 52.6 | 662.3 | 2768.4 | 4057.5 | 0.0 |
| stress | 250 | 60 | 5015 | 83.58 | 50.07 | 2693.0 | 5581.5 | 7346.3 | 0.0 |

| endpoint | requests | p50 ms | p95 ms | p99 ms | errors |
|---|---:|---:|---:|---:|---:|
| GET /v1/analytics/summary | 1280 | 922.3 | 4056.7 | 5681.6 | 0 |
| GET /v1/audits | 1234 | 770.0 | 3832.6 | 5069.7 | 0 |
| GET /v1/audits/{id} | 1278 | 802.1 | 4037.9 | 5330.0 | 0 |
| POST /v1/evaluate | 1309 | 2162.3 | 6686.2 | 8492.5 | 0 |
| POST /v1/transcripts | 7332 | 1180.7 | 4295.0 | 5756.9 | 0 |

Queue: 8845 audits completed, 0 failed/dead-letter; backlog 2687 when load stopped, drained in 35.8 s; worker throughput 31.79/s over the run.
Pipeline latency (rules+persist, per audit) p50 5.777 / p95 32.014 / p99 77.651 ms; end-to-end (ingest->completed) p50 39662.583 / p95 51745.587 / p99 53522.722 ms.
