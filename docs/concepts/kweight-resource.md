---
title: The KWeight resource
description: One Kubernetes resource per model import, into an S3 connection or a PVC, run by the kweights operator.
---

> [!NOTE]
> **Tested on OpenShift AI 3.5**
> The `KWeight` resource and the operator were tested on OpenShift AI 3.5.3 (OpenShift 4.22):
> imports into an S3 connection and into a PVC, conflict detection, retry and
> `deletionPolicy: Delete`. The chart installs them only with `operator.enabled=true`. The API
> version is `v1alpha1`: fields may change before 1.0.

## Goal

One Kubernetes resource describes one model import:
"put these Hugging Face files, verified, at this place in this project".

```bash
oc apply -f qwen-27b-gguf.yaml
oc get kweights -n team-a
NAME            REPO                       TARGET                          FORMAT        SIZE       PHASE     AGE
qwen-27b-gguf   unsloth/Qwen3.8-27B-GGUF   s3:my-s3/qwen-27b-gguf          gguf          15.4Gi     Ready     12m
glm-flash       zai-org/GLM-5.3-Flash      pvc:glm-models/glm-5.3-flash    safetensors   305.8Gi    Copying   2m
```

The short name is `kw`: `oc get kw`. The web UI creates KWeights too; that path has not been
tested in a browser yet.

## Turn it on

```bash
helm upgrade --install kweights oci://ghcr.io/kweights/charts/kweights --version 0.2.0 -n kweights --set operator.enabled=true
```

This installs the CRD, the operator and roles: project editors and admins may create
KWeights, viewers may read them. See [installation](../getting-started/installation.md).

## Example

```yaml
apiVersion: kweights.github.io/v1alpha1
kind: KWeight
metadata:
  name: qwen-27b-gguf
  namespace: team-a # the data science project
spec:
  source:
    huggingFace:
      repo: unsloth/Qwen3.8-27B-GGUF
      revision: main # branch, tag or commit; the commit is pinned in status
      quantization: Q4_K_M # GGUF only; default: one quantization chosen for you
      include: [] # optional globs; empty = the default selection
      exclude: []
      tokenSecretRef: # optional, for gated or private models
        name: hf-token
        key: token
  target: # exactly one of s3 or pvc
    s3:
      connection: my-s3 # an OpenShift AI S3 connection (Secret) in this namespace
      path: qwen-27b-gguf # up to 4 levels
    # pvc:
    #   claimName: models          # an existing PVC in this namespace; one model per PVC
    #   path: qwen-27b-gguf
    #   markAsModelStorage: true   # set the dashboard annotations (default true)
  verify: true # run the completeness check (default true)
  deletionPolicy: Retain # Retain (default) or Delete: delete the files with the KWeight
  suspend: false # true stops a running import; false starts it again
```

The source and the target cannot change once the KWeight exists. To import another revision,
create another KWeight.

## Status

```yaml
status:
  phase:
    Ready # Pending, Downloading, Copying, Verifying, Ready, Failed,
    # Suspended, Deleting
  message: Imported and verified
  resolvedRevision: 4af51b3542f7... # the commit that was imported
  format: gguf
  quantization: Q4_K_M
  files: { total: 3, done: 3 }
  bytes: { total: 16564270449, done: 16564270449 }
  check: { status: OK, issues: [] } # OK, WARN or FAIL
  target: s3:my-s3/qwen-27b-gguf
  size: 15.4Gi
  storageUri: s3://models-bucket/qwen-27b-gguf # or pvc://models/qwen-27b-gguf
  deploy: # what to pick in the dashboard's Deploy dialog
    connection: my-s3 # or clusterStorage: models
    path: qwen-27b-gguf
  jobName: qwen-27b-gguf-import
  conditions: # Ready, TargetAvailable, Conflict
    - type: Ready
      status: "True"
      reason: Imported
```

- `TargetAvailable=False`: the connection or PVC is missing, is not an S3 connection, or the
  PVC holds another model. The operator looks again every 30 seconds.
- `Conflict=True`: an older KWeight writes to the same folder or PVC. No Job starts.

## How it works

```
KWeight ──► operator ──► Job in the same namespace ──► importer
   ▲                                                      │
   └──────────── status (progress, check, deploy) ◄───────┘
```

1. The operator checks the target and looks for conflicts.
2. It starts a Job in the KWeight's namespace. The Job runs the kweights image
   (`python -m kweights.importer`). S3 keys come from the connection Secret with `envFrom`, the
   token from `tokenSecretRef`. They never leave the namespace.
3. The importer downloads each file, skips files that are already complete, writes them, and
   checks the model. It patches the KWeight's status as it goes. It runs as the
   ServiceAccount `kweights-importer`, which may only patch `kweights/status` there.
4. When the Job ends, the operator sets the phase, `storageUri` and `deploy`. For a PVC it adds
   the annotations `dashboard.opendatahub.io/model-name` and `dashboard.opendatahub.io/model-path`,
   so the dashboard offers the PVC under **Deploy model**.

## Everyday tasks

```bash
# Follow an import
oc get kw qwen-27b-gguf -n team-a -w
oc describe kw qwen-27b-gguf -n team-a

# Stop it, and start it again later
oc patch kw qwen-27b-gguf -n team-a --type merge -p '{"spec":{"suspend":true}}'
oc patch kw qwen-27b-gguf -n team-a --type merge -p '{"spec":{"suspend":false}}'

# Retry a failed import (any new value works)
oc annotate kw qwen-27b-gguf -n team-a kweights.github.io/retry="$(date +%s)" --overwrite

# Remove the KWeight; with deletionPolicy Retain the files stay
oc delete kw qwen-27b-gguf -n team-a
```

With `deletionPolicy: Delete`, a Job `<name>-delete` removes the folder before the KWeight goes
away. With `Retain`, the files and the PVC's dashboard annotations stay, so the model can still
be deployed.

## What kweights adds to Model Registry's upload Job

The Kubeflow Model Registry has an **async upload Job** (`kubeflow/hub`, `jobs/async-upload`).
It takes `hf://org/model`, `s3://` or `https://` sources and writes to S3 or to an OCI
registry as a ModelCar. It downloads the whole repository, then uploads it.

kweights does not repeat the OCI part. It adds what that Job does not do:

|                    | Model Registry async upload                              | kweights                                                        |
| ------------------ | -------------------------------------------------------- | --------------------------------------------------------------- |
| Files              | Whole repository (every format, every GGUF quantization) | Selected files: one format, one GGUF quantization, helper files |
| Disk needed        | The whole model                                          | The largest single file (S3 target)                             |
| Completeness check | No                                                       | safetensors headers, shards, GGUF magic and splits, tokenizer   |
| Resume             | Starts over                                              | Skips files already present and correct                         |
| PVC target         | No                                                       | Yes, marked as model storage for the dashboard                  |
| Who may import     | Model Registry users                                     | Kubernetes RBAC in the project                                  |
| OCI / ModelCar     | Yes                                                      | No: register in Model Registry and use its Job                  |

## Permissions

- The chart adds KWeights to the `edit` and `admin` roles (create, change, delete) and to
  `view` (read). Project members need no extra RoleBindings.
- Creating a KWeight lets its Job use the project's connections and token Secrets. The `edit`
  role can read those Secrets anyway. Do not give `create kweights` to someone who may not
  read the project's Secrets.
- The operator's rights are listed in [security](security.md).

## Not planned for v0.2

OCI output (use Model Registry). URI deploys. Registering in Model Registry (later:
`spec.register`). An `oc`/`kubectl` plugin. Adopting models that were copied without kweights.

The full design is in the main repository:
[docs/design/kweight-crd.md](https://github.com/kweights/kweights/blob/main/docs/design/kweight-crd.md).
