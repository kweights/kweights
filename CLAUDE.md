# kweights

Load Hugging Face models into Kubernetes and OpenShift AI, verified and ready to serve.

kweights copies a model from Hugging Face into an S3 connection or a PVC of an OpenShift AI data
science project. It picks the right files, checks that the model is complete, records where it came
from, and shows what to choose in the dashboard's "Deploy model" dialog. It is a multi-user cluster
service: a web app (FastAPI + React), a `KWeight` custom resource and a Go operator, installed with
one Helm chart or from OperatorHub (the operator then installs the web app from a `KWeightsApp`). License: Apache-2.0.

## Layout

| Path | What |
| --- | --- |
| `backend/kweights/` | FastAPI app, import pipeline, importer command (`python -m kweights.importer`) |
| `backend/tests/` | pytest; `conftest.py` has `FakeKube` (projects, connections, PVCs, RBAC grants) and moto S3 |
| `frontend/src/` | React 19 + TypeScript + PatternFly 6, webpack; pages Import, Models, Activity |
| `operator/` | Go operator: `api/v1alpha1` (KWeight, KWeightsApp), `internal/controller` (imports), `internal/app` (web app from the embedded chart), `cmd`; controller-runtime |
| `operator/internal/app/chart/` | Copy of the Helm chart, made by `make generate`: never edit it, edit `deploy/helm/kweights` |
| `operator/olm/`, `operator/hack/bundle.py` | OLM bundle template and generator: `make bundle VERSION=0.3.0` writes `operator/bundle/` (git-ignored) |
| `deploy/helm/kweights/` | Helm chart; `files/` holds the generated CRD and operator role; `ci/` value sets |
| `docs/` | User and admin docs, published on kweights.github.io/docs (see `docs/README.md`); `docs/design/` and `docs/development.md` are for contributors only |
| `brand/` | Logo, icons, favicon, social preview; colours in `brand/README.md` |
| `Containerfile`, `operator/Containerfile` | Images `ghcr.io/kweights/kweights` and `ghcr.io/kweights/kweights-operator` |

`docs/concepts/architecture.md` explains how the parts fit together. `docs/development.md` has the setup.

## Commands

```bash
cd backend && .venv/bin/python -m pytest && .venv/bin/ruff check kweights tests
cd frontend && npm run typecheck && npm run lint && npm run build
cd operator && make test && make generate   # after changes in api/, kubebuilder markers or the chart
cd operator && make bundle VERSION=0.3.0 && operator-sdk bundle validate bundle/0.3.0 --select-optional suite=operatorframework
helm lint deploy/helm/kweights --strict
```

CI (`.github/workflows/ci.yaml`) runs the same checks, renders the chart with Helm 3 and 4, builds
and smoke-tests both images, and fails when `make generate` output is out of date.

## Design rules

- **Permissions are Kubernetes RBAC, whatever the sign-in.** The app asks SubjectAccessReview for
  the signed-in user and groups: `get secrets` in a project = may see its connections and import;
  `create rolebindings` = may delete models; `create kweights` = may import when the operator runs
  imports. `adminGroups` see every job but get no project access. Never bypass these checks.
- **Sign-in is pluggable** (`auth.mode`): `openshift` (oauth-proxy), `oidc` (any provider),
  `proxy` (trusted headers, only reachable from the proxy), `none` (development only).
- **Import runners** (`IMPORT_RUNNER`): `local` runs jobs in the web pod (SQLite, worker threads);
  `kweights` creates a `KWeight` and the operator runs a Job in the target project.
- **KWeight** (`kweights.github.io/v1alpha1`): source and target are immutable; one model per PVC;
  `deletionPolicy` defaults to `Retain`; tokens live in Secrets, never in the spec or logs.
- **KWeightsApp** (OperatorHub installs): its spec is the chart's values; the operator renders
  its embedded chart copy with Helm's engine and applies it server-side. It forces
  `operator.enabled=true` and `operator.external=true`. The controller runs only with
  `--app-controller` (on in the CSV, off in the chart); its RBAC is the separate
  `config/rbac/app/role.yaml`, merged into the CSV only. Any chart change needs `make generate`.
- **Not in scope:** OCI/ModelCar output and `hf://` URI deploys. Model Registry covers packaging;
  kweights does the steps before it (file selection, gated tokens, download once, verification).
- **Secrets:** S3 keys stay in connection Secrets and reach Jobs through `envFrom`. Hugging Face
  tokens are never written to disk by the web runner, never logged, never returned by the API.
- **Writes need the header `X-Kweights: 1`** (CSRF protection). Keep it on every new write route.

## OpenShift AI facts the code relies on

- Data science projects are namespaces labelled `opendatahub.io/dashboard=true`.
- An S3 connection is a Secret labelled `opendatahub.io/dashboard=true` with the annotation
  `opendatahub.io/connection-type-ref: s3` (newer) or `opendatahub.io/connection-type: s3` (older),
  and the keys `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_ENDPOINT`, `AWS_S3_BUCKET`,
  `AWS_DEFAULT_REGION`. Other dashboard Secrets carry the label but no connection type: filter on the
  annotation. Types `oci-v1` and `uri-v1` exist but are not supported.
- In-cluster S3 (ODF/NooBaa) needs path-style addressing and `request_checksum_calculation=when_required`.
- The dashboard offers a PVC as model storage when it has the annotations
  `dashboard.opendatahub.io/model-name` and `dashboard.opendatahub.io/model-path`.

## Conventions

- **Names:** "kweights", always lowercase. Never "Red Hat" or "OpenShift" in the name or logo;
  "for OpenShift AI" as a description is fine. No third-party logos.
- **Docs pages** (`docs/` except `design/` and `development.md`) are published on the website, which
  copies them in at build time. Keep them readable on GitHub too: front matter with `title` and
  `description`; links to other pages as relative `.md` paths (`../concepts/security.md`); notes
  as GitHub alerts (`> [!NOTE]`, first line `> **Title**` optional). Files outside `docs/` are
  linked with full `https://github.com/kweights/kweights/blob/main/...` URLs. A new page also needs
  an entry in the website's sidebar: say so in the commit message.
- **Docs style:** plain, short sentences; one idea per sentence; real file names and commands; no
  marketing tone.
- **Dependencies:** pin exact versions, at least two weeks old. Base images and GitHub Actions are
  pinned by digest or commit.
- **Commits:** signed off (`git commit -s`, DCO). Tests and docs change with the behaviour.
- **Compatibility promises in README.md:** Helm values `auth.mode`, `auth.oidc.issuer`,
  `auth.oidc.clientId`, `auth.oidc.existingSecret` (keys `OIDC_CLIENT_SECRET`, `SESSION_SECRET`),
  `auth.proxy.userHeader`, `auth.proxy.groupsHeader`, `adminGroups`; Route name `kweights`; chart path
  `deploy/helm/kweights`; provenance file `<folder>/.kweights.json` (the older
  `.model-hub.json` is still read); metrics `kweights_*`.
- **Never commit** secrets, kubeconfigs, `.env` files, venvs, `node_modules`, build output or data folders.

## Related projects

Be accurate and fair when comparing (README "Related projects"): odh-tec (single-user storage
browser and import tool), the OpenShift AI model catalog (public models via ModelCar), KServe
`hf://` URIs, and the Kubeflow Model Registry async upload Job. kweights complements them.
