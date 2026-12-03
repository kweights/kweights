# Design: the `KWeight` resource and the kweights operator

Status: implemented in v0.2.

## Goal

One Kubernetes resource describes one model import:
"put these Hugging Face files, verified, at this place in this project".

```bash
oc apply -f qwen3.yaml
oc get kweights -n team-a
NAME       SOURCE                     TARGET                 FORMAT  SIZE    PHASE   AGE
qwen3-8b   Qwen/Qwen3-8B-GGUF@a1b2c3  s3: my-s3/qwen3-8b     gguf    4.7Gi   Ready   12m
llama-3b   meta-llama/Llama-3.2-3B    pvc: models/llama-3b   st      6.0Gi   Copying 2m
```

The web UI and any future CLI create KWeights. The operator does the work.

## What already exists, and what kweights adds

The Kubeflow Model Registry has an **async upload Job** (`kubeflow/hub`, `jobs/async-upload`).
It takes `hf://org/model`, `s3://` or `https://` sources and writes to S3 or to an OCI
registry as a ModelCar. It uses `snapshot_download`: the whole repository, then upload.

kweights does not repeat the OCI part. It adds what that Job does not do:

| | Model Registry async upload | kweights |
| --- | --- | --- |
| Files | Whole repository (every format, every GGUF quantization) | Selected files: one format, one GGUF quantization, helper files |
| Disk needed | The whole model | The largest single file (S3 target) |
| Completeness check | No | safetensors headers, shards, GGUF magic and splits, tokenizer |
| Resume | Starts over | Skips files already present and correct |
| PVC target | No | Yes, marked as model storage for the dashboard |
| Who may import | Model Registry users | Kubernetes RBAC in the project |
| OCI / ModelCar | Yes | No: register in Model Registry and use its Job |

## API

Group `kweights.github.io`, version `v1alpha1`. The GitHub org owns this name, so no domain is
needed. Changing the group is cheap only before the first public release.
Kind `KWeight`, plural `kweights`, short name `kw`. Namespaced.

```yaml
apiVersion: kweights.github.io/v1alpha1
kind: KWeight
metadata:
  name: qwen3-8b
  namespace: team-a                # the data science project
spec:
  source:
    huggingFace:
      repo: Qwen/Qwen3-8B-GGUF
      revision: main               # branch, tag or commit; the commit is pinned in status
      quantization: Q4_K_M         # GGUF only; default: the importer's choice (as today)
      include: []                  # optional globs; empty = default selection rules
      exclude: []
      tokenSecretRef:              # optional, for gated or private models
        name: hf-token
        key: token
  target:                          # exactly one of s3 or pvc
    s3:
      connection: my-s3            # an OpenShift AI S3 connection (Secret) in this namespace
      path: qwen3-8b               # up to 4 levels, as today
    # pvc:
    #   claimName: models          # an existing PVC in this namespace
    #   path: qwen3-8b
    #   markAsModelStorage: true   # set the dashboard annotations (default true)
    #                              # one model per PVC: a PVC that already holds another model is refused
  verify: true                     # run the completeness check after the copy
  deletionPolicy: Retain           # Retain (default) or Delete: delete the files with the KWeight
  suspend: false                   # true stops a running import; false starts it again
```

```yaml
status:
  phase: Ready                     # Pending, Downloading, Copying, Verifying, Ready, Failed, Suspended, Deleting
  observedGeneration: 1
  resolvedRevision: a1b2c3d4...    # the commit that was imported
  format: gguf                     # safetensors, gguf, ...
  quantization: Q4_K_M
  files: {total: 3, done: 3}
  bytes: {total: 5046586572, done: 5046586572}
  check: {status: OK, issues: []}   # OK, WARN or FAIL
  target: s3:my-s3/qwen3-8b
  size: 4.7Gi
  storageUri: s3://models-bucket/qwen3-8b          # or pvc://models/qwen3-8b
  deploy:                          # what to pick in the dashboard's Deploy dialog
    connection: my-s3              # or clusterStorage: models
    path: qwen3-8b
  jobName: qwen3-8b-import
  startTime: ...
  completionTime: ...
  conditions:                      # Ready, TargetAvailable, Conflict
    - type: Ready
      status: "True"
      reason: Imported
      message: imported, check OK
```

Printer columns: REPO, TARGET, FORMAT, SIZE, PHASE, AGE.

Spec changes after the import has started are refused (validation rule), except `suspend`.
To import another revision, create another KWeight.
To retry a failed import, set `suspend: true` and then `suspend: false`: this starts a new Job.
Files that are already complete are skipped.

## How it works

```
KWeight ──► operator ──► Job in the same namespace ──► importer (Python, today's code)
   ▲                                                      │
   └──────────── status (progress, check, deploy) ◄───────┘
```

1. **Validate.** The connection Secret exists and is an S3 connection; or the PVC exists.
   Another KWeight writing to the same place → condition `Conflict`, no Job.
2. **Run a Job** in the KWeight's namespace, owned by the KWeight:
   - image: the kweights image, entrypoint `python -m kweights.importer`;
   - S3 keys: `envFrom` the connection Secret (they never leave the namespace);
   - Hugging Face token: `secretKeyRef` to `tokenSecretRef`;
   - S3 target: a staging volume sized for the largest file (ephemeral volume);
   - PVC target: the PVC is mounted and files are written in place (temporary name, then rename);
   - restricted security context; `backoffLimit` retries skip finished files.
3. **Report progress.** The importer patches its own KWeight's status. It runs as a
   per-namespace ServiceAccount `kweights-importer` that may only patch `kweights/status`
   in that namespace. The operator creates it on first use.
4. **Finish.** Check result, `storageUri` and `deploy` go into status. For a PVC target with
   `markAsModelStorage`, the operator sets `dashboard.opendatahub.io/model-name` and
   `dashboard.opendatahub.io/model-path` on the PVC so the dashboard offers it as model storage.
5. **Delete.** Every KWeight carries the finalizer `kweights.github.io/cleanup`. It stops a
   running import and releases the PVC (removes `kweights.github.io/kweight`). `Retain`: the
   files and the dashboard annotations stay, so the model can still be deployed. `Delete`: a
   Job `<name>-delete` (`KWEIGHTS_ACTION=delete`) removes the folder first, then the PVC
   annotations. If the target is gone, or the delete Job fails, the KWeight is removed anyway
   and the operator logs it.

## Importer contract (milestone 1, done)

`python -m kweights.importer` (`backend/kweights/importer.py`) runs one import. The operator
sets its environment:

| Variable | From |
| --- | --- |
| `KWEIGHTS_ACTION` | `import`, or `delete` for the cleanup Job of `deletionPolicy: Delete` |
| `KWEIGHT_NAMESPACE`, `KWEIGHT_NAME`, `KWEIGHT_CREATED_BY` | the KWeight |
| `HF_REPO`, `HF_REVISION`, `HF_QUANTIZATION` | `spec.source.huggingFace` |
| `HF_INCLUDE`, `HF_EXCLUDE` | the glob lists, comma-separated |
| `HF_TOKEN` | `secretKeyRef` to `tokenSecretRef` |
| `TARGET_TYPE` (`s3`/`pvc`), `TARGET_PATH` | `spec.target` |
| `AWS_*` | `envFrom` the connection Secret (its keys are already named this way) |
| `TARGET_ROOT` | where the PVC is mounted (default `/target`) |
| `STAGING_DIR` | the staging volume, S3 only (default `/staging`) |
| `VERIFY`, `HF_ENDPOINT`, `CA_BUNDLE`, `LOG_LEVEL` | spec and operator settings |

Status fields are split so two writers never overwrite each other (both use merge patches):

- the importer writes `stage` (Resolving, Downloading, Copying, Verifying, Done, Failed,
  Stopped), `message`, `resolvedRevision`, `format`, `quantization`, `files`, `bytes`, `check`;
- the operator writes `phase`, `conditions`, `observedGeneration`, `jobName`, `storageUri`,
  `deploy`, `startTime`, `completionTime`, derived from the stage and the Job.

Exit codes: 0 imported (or deleted), 1 failed, 2 completeness check failed, 3 stopped (SIGTERM, or the
KWeight was deleted: the status patch returns 404). The final status is also written to
`/dev/termination-log`, in case a status patch was lost.

## Permissions

- The chart adds aggregated ClusterRoles: create/edit KWeights joins the `edit` and `admin`
  roles; read joins `view`. Project members get access without extra RoleBindings.
- Creating a KWeight lets its Job use the project's connections and token Secrets. The `edit`
  role can read those Secrets anyway. Granting KWeight creation alone to someone who may not
  read Secrets would hand them that access: the docs say so. A validating webhook that checks
  `get secrets` for the creator can come later.
- The operator needs, cluster-wide (`operator/config/rbac/role.yaml`, generated from markers):
  KWeights (get, list, watch, update, patch), Jobs (create, delete, watch), Pods (get, list:
  the importer's termination message),
  Secrets (get: only to check that a connection exists and is S3), PVCs (get, patch for the
  annotations), ServiceAccounts, Roles and RoleBindings (create, for `kweights-importer`).
  Like today, `namespaces` in the chart can limit it to listed namespaces.

## The web UI in v0.2

The web app keeps sign-in, bucket browsing and delete. "Import" creates a KWeight. It checks,
as today, that the user may create KWeights in the project (SubjectAccessReview), creates it
with its own service account, and records the user in the annotation
`kweights.github.io/created-by`. A token typed in the UI goes into a Secret owned by the
KWeight and deleted with it. The Activity page lists KWeights. The Import page can
choose a PVC of the project as the target (`GET /api/projects/{ns}/pvcs`).
The SQLite job store goes away.

## Not in v0.2

OCI output (use Model Registry). URI deploys. Registering in Model Registry (v0.3:
`spec.register`). An oc/kubectl plugin. Adopting models that were copied without kweights.

## Code layout

```
operator/            Go, controller-runtime: API types, controller, tests (fake client)
backend/kweights/    + importer.py: runs one import from env and reports to the KWeight status
deploy/helm/kweights + CRD, operator Deployment, aggregated roles
```

## Milestones

1. Importer entrypoint in Python, using the current code; unit tests with moto and a fake API.
2. Operator: types, CRD, reconcile Job and status, conflict check, finalizer; tests with the
   controller-runtime fake client (done). envtest tests later.
3. Chart: CRD, operator, roles. Web UI creates KWeights (done: `operator.enabled`,
   `IMPORT_RUNNER=kweights`, retry annotation `kweights.github.io/retry`).
4. PVC target with the dashboard annotations. Test on the lab cluster.
5. OperatorHub (v0.3): OLM bundle for the community catalog. The operator also installs the
   web app from a `KWeightsApp` (spec = chart values; the chart is embedded in the operator and
   rendered with Helm's engine). The operator is on by default in the chart.

## Decisions (3 Dec 2026)

1. API group `kweights.github.io` (no domain purchase; revisit before the first release).
2. Hugging Face tokens live in a Secret: the user's own (`tokenSecretRef`), or one the web UI
   creates, owned by the KWeight and deleted when the import ends.
3. One model per PVC. `markAsModelStorage` is on by default. A second KWeight on the same
   PVC gets the condition `Conflict`. A PVC that already holds another model (another
   `dashboard.opendatahub.io/model-path`, or another KWeight's `kweights.github.io/kweight`)
   gets `TargetAvailable=False` with reason `PVCInUse`. Neither starts a Job.
4. `deletionPolicy: Retain` is the default.

## Decisions (4 Dec 2026, v0.3)

1. OperatorHub through the community catalog only. The certified catalog is not planned now.
2. OLM installs only the operator, so the operator installs the web app from a `KWeightsApp`.
   Its spec is free-form (the chart's values, checked against `values.schema.json`). The
   operator embeds a copy of the chart (`make generate` copies it to `internal/app/chart`) and
   renders it with Helm's engine, so Helm and OperatorHub installs stay the same objects.
3. Kubernetes escalation prevention means the operator must hold every right it grants the web
   app. These rights are in a separate role (`config/rbac/app/role.yaml`), used only in the CSV;
   the Helm-installed operator keeps its narrow role and runs without `--app-controller`.
4. Server-side apply with field owner `kweights-operator`. Objects carry
   `kweights.github.io/app-name` and `-namespace` labels. Pruning skips PVCs; a finalizer removes
   cluster-wide objects, which cannot have a namespaced owner.
5. `operator.enabled` defaults to `true` in the chart. `operator.external=true` installs only
   the web app.
