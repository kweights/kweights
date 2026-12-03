---
title: Metrics
description: The Prometheus metrics kweights exports on its management port.
---

kweights serves Prometheus metrics at `/metrics` on the management port (`metrics.port`,
default 9090). Set `metrics.serviceMonitor.enabled=true` to create a ServiceMonitor.

| Metric                          | Type    | Labels                                                 | Meaning                                                |
| ------------------------------- | ------- | ------------------------------------------------------ | ------------------------------------------------------ |
| `kweights_jobs`                 | gauge   | `state` (`queued`, `running`)                          | Import jobs waiting or running now                     |
| `kweights_jobs_finished_total`  | counter | `state` (`done`, `failed`, `cancelled`, `interrupted`) | Import jobs that ended, by how they ended              |
| `kweights_files_total`          | counter | `result` (`uploaded`, `skipped`)                       | Files uploaded, or skipped because the bucket had them |
| `kweights_imported_bytes_total` | counter | —                                                      | Bytes uploaded to buckets                              |

## Example queries

```text
# Imports that failed in the last day
increase(kweights_jobs_finished_total{state="failed"}[1d])

# Upload rate, in bytes per second
rate(kweights_imported_bytes_total[5m])
```
