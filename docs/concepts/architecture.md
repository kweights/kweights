---
title: Architecture
description: The parts of kweights v0.2 and how an import flows through them, with and without the operator.
---

kweights has three parts. They ship in two images.

| Part                                                                   | Code                           | Image                                |
| ---------------------------------------------------------------------- | ------------------------------ | ------------------------------------ |
| Web app: page, API, sign-in, bucket browser, checks                    | `backend/`, `frontend/`        | `ghcr.io/kweights/kweights`          |
| Importer: runs one import                                              | `backend/kweights/importer.py` | `ghcr.io/kweights/kweights`          |
| Operator: turns [KWeights](kweight-resource.md) into Jobs | `operator/`                    | `ghcr.io/kweights/kweights-operator` |

The web app is a Python (FastAPI) service that also serves the web UI (React, TypeScript and
PatternFly). In `openshift` mode an oauth-proxy sidecar runs next to it.

The operator comes with every install: from OperatorHub, where it also installs the web app
from a [KWeightsApp](kweightsapp-resource.md), or from the Helm chart. With it, each import is a
Job in its project, into an S3 connection or a PVC. The chart can leave it out
(`operator.enabled=false`): the web app then runs imports in its own pod, into S3 connections.

## Without the operator

```
browser ──► sign-in (oauth-proxy, OIDC or a proxy) ──► web app (FastAPI)
                                                          │
                     Kubernetes API ◄─────────────────────┤  projects, connection Secrets,
                     (SubjectAccessReview)                │  "may this user ...?"
                                                          │
                     Hugging Face ──► staging volume ──► S3 bucket of the connection
```

- The web app lists the OpenShift AI projects and their S3 connections. A connection is a
  Secret with the label `opendatahub.io/dashboard=true` and the annotation
  `opendatahub.io/connection-type-ref: s3`.
- For every request it asks the API server what the signed-in user may do.
  See [security](security.md).
- An import is a job in a SQLite database (`DATA_DIR/kweights.db`), without keys or tokens.
  Worker threads (`imports.workers`) download one file at a time to the staging volume, upload
  it, and delete it. The staging volume only holds the largest file.
- A restart marks running jobs `interrupted`. **Resume** skips the files already in the bucket.
  Tokens do not survive a restart: they are only in memory.

## With the operator

```
web page or oc apply ──► KWeight (namespaced) ──► operator ──► Job in the same project
                                ▲                                   │
                                └──── status: progress, check ◄─────┘ importer
```

- The web app creates a KWeight instead of a job (`IMPORT_RUNNER=kweights`). Users can also
  write KWeights by hand.
- The operator checks the target: an S3 connection Secret or a PVC. It refuses a second KWeight
  on the same folder or PVC. It then starts a Job in the KWeight's project.
- The Job runs `python -m kweights.importer`. It gets the S3 keys from the connection Secret
  (`envFrom`) and the token from `spec.source.huggingFace.tokenSecretRef`. The keys never leave
  the project.
- For an S3 target the Job uses a staging volume for the largest file. For a PVC target it
  mounts the PVC and writes the files in place.
- The importer patches the KWeight's status with its progress. It runs as the ServiceAccount
  `kweights-importer`, which may only patch `kweights/status` in its project.
- When the Job ends, the operator sets the phase (`Ready` or `Failed`), `storageUri` and the
  deploy pair. For a PVC it sets the dashboard's model storage annotations.

## The import, step by step

Both ways use the same code (`hf.py`, `storage.py`, `catalog.py`):

1. Resolve the revision to a commit. Every file is downloaded from that commit.
2. Choose the files: the user's selection, or the default selection. The default takes one
   weight format (safetensors before `.bin`), one GGUF quantization, and the files the runtime
   needs (config, tokenizer).
3. For each file: skip it if the target has it with the same size. Otherwise download it
   (resuming a partial file), upload it or write it in place, and compare the sizes.
4. Write the provenance file `<folder>/.kweights.json`: repository, commit, who, when.
5. Check the folder: safetensors headers, all shards present, GGUF magic and split files,
   tokenizer files. The result is `OK`, `WARN` or `FAIL`.

## Where things are stored

| What                | Where                                                              |
| ------------------- | ------------------------------------------------------------------ |
| Models              | the S3 bucket of a connection, or a PVC, in the user's project     |
| Jobs of the web app | SQLite on the web app's volume                                     |
| KWeights            | the Kubernetes API (etcd)                                          |
| Hugging Face tokens | memory only (web app), or a Secret owned by the KWeight (operator) |
| Sessions (OIDC)     | a signed cookie; no provider tokens are kept                       |

## Management port

Port 9090 serves `/metrics`, `/healthz` and `/readyz`, outside the sign-in proxy.
See [metrics](../reference/metrics.md).
