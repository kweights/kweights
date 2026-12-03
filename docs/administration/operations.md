---
title: Operations
description: Probes, metrics, logs, network policy, upgrades and restarts.
---

## Probes

The management port (`metrics.port`, default 9090) serves the probes. They work when the web
port listens on `127.0.0.1` behind a sign-in proxy. The port serves no user data.

| Path       | Fails (HTTP 503) when                                                                           |
| ---------- | ----------------------------------------------------------------------------------------------- |
| `/healthz` | The application's event loop does not answer within 5 seconds                                   |
| `/readyz`  | An import worker has stopped, `DATA_DIR` is not writable, or the Kubernetes API does not answer |

## Metrics

Port 9090 also serves `/metrics` in the Prometheus format. With user workload monitoring on, set
`metrics.serviceMonitor.enabled=true`. The metrics are listed in the
[metrics reference](../reference/metrics.md).

## Logs

kweights logs JSON lines by default (`logFormat: json`). Set `logFormat: text` for plain text and
`logLevel` to `DEBUG`, `INFO`, `WARNING` or `ERROR`.
S3 keys and Hugging Face tokens are never logged.

## Network policy

The chart allows traffic to the web port from the OpenShift router only, and to port 9090 from
the monitoring namespaces. Change this with `networkPolicy.webFrom` and
`networkPolicy.metricsFrom`, or turn it off with `networkPolicy.enabled=false`.

## Kubernetes without Routes

```bash
--set route.enabled=false --set ingress.enabled=true \
--set ingress.host=kweights.example.com
```

## Upgrades and restarts

An upgrade or a restart stops running imports. They are marked `interrupted`. Users resume them
on the Activity page; finished files are skipped. Gated models ask for the token again.

## Uninstall

```bash
helm uninstall kweights -n kweights
```

Models stay in the buckets. The data volume with the job list is deleted.
