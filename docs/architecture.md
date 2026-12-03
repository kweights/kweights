# Architecture

kweights has three parts. They ship in two images.

| Part | Code | Image |
| --- | --- | --- |
| Web app: page, API, sign-in, bucket browser, checks | `backend/`, `frontend/` | `ghcr.io/kweights/kweights` |
| Importer: runs one import | `backend/kweights/importer.py` | `ghcr.io/kweights/kweights` |
| Operator: turns KWeights into Jobs | `operator/` | `ghcr.io/kweights/kweights-operator` |

The operator is optional (`operator.enabled` in the chart). Without it, the web app runs
imports in its own pod.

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
- For every request it asks the API server what the signed-in user may do
  (`backend/kweights/access.py`). See [security.md](security.md).
- An import is a job in a SQLite database (`DATA_DIR/kweights.db`). Worker threads
  (`JOB_WORKERS`) download one file at a time to the staging volume, upload it, and delete it.
  The staging volume only holds the largest file.
- A restart marks running jobs "interrupted". Resume skips the files already in the bucket.

## With the operator

```
web page or oc apply ──► KWeight (namespaced) ──► operator ──► Job in the same project
                                ▲                                   │
                                └──── status: progress, check ◄─────┘ importer
```

- The web app creates a KWeight instead of a job (`IMPORT_RUNNER=kweights`,
  `backend/kweights/runners.py`). Users can also write KWeights by hand.
- The operator checks the target (connection Secret or PVC). It refuses a second KWeight on the
  same folder or PVC. It then starts a Job in the KWeight's project.
- The Job runs `python -m kweights.importer`. It gets the S3 keys from the connection Secret
  (`envFrom`) and the token from `spec.source.huggingFace.tokenSecretRef`. The keys never leave
  the project.
- The importer patches the KWeight's status with its progress. It runs as the ServiceAccount
  `kweights-importer`, which may only patch `kweights/status` in its project.
- When the Job ends, the operator sets the phase (`Ready` or `Failed`), `storageUri` and the
  deploy hint. For a PVC it sets the dashboard's model storage annotations.

The full design, with every field, is in [design/kweight-crd.md](design/kweight-crd.md).

## The import, step by step

Both runners use the same code (`hf.py`, `storage.py`, `catalog.py`):

1. Resolve the revision to a commit. Every file is downloaded from that commit.
2. Choose the files: the user's selection, or the default selection. The default takes one
   weight format (safetensors before `.bin`), one GGUF quantization, and the files the runtime
   needs (config, tokenizer, `mmproj-*`, `mtp-*`).
3. For each file: skip it if the target has it with the same size. Otherwise download it
   (resuming a partial file), upload it or write it in place, and compare the sizes.
4. Write the provenance file `<folder>/.kweights.json`: repository, commit, who, when.
5. Check the folder: safetensors headers, all shards present, GGUF magic and split files,
   tokenizer files. The result is `OK`, `WARN` or `FAIL`.

## Where things are stored

| What | Where |
| --- | --- |
| Models | the S3 bucket of a connection, or a PVC, in the user's project |
| Jobs of the web app | SQLite on the web app's volume |
| KWeights | the Kubernetes API (etcd) |
| Hugging Face tokens | memory only (web app runner), or a Secret owned by the KWeight |
| Sessions (OIDC) | a signed cookie; no provider tokens are kept |
