# Development

You need Python 3.12 or later, Node 22, Go 1.26 and podman. A cluster is not needed: the tests
use a fake Kubernetes API and a mocked S3.

## Layout

| Path | What |
| --- | --- |
| `backend/kweights/` | FastAPI app, import code, importer command |
| `backend/tests/` | pytest; `conftest.py` has `FakeKube` and the moto S3 fixture |
| `frontend/src/` | React + TypeScript + PatternFly |
| `operator/` | Go operator: `api/v1alpha1` (types), `internal/controller`, `cmd` |
| `deploy/helm/kweights/` | Helm chart; `ci/` holds value sets that CI renders |
| `docs/` | Documentation; `design/` for design documents |

## Backend

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/ruff check kweights tests
```

Run it with a local S3 and sign-in turned off:

```bash
.venv/bin/moto_server -p 5005 &
.venv/bin/python -c "import boto3; boto3.client('s3', endpoint_url='http://127.0.0.1:5005', \
  region_name='us-east-1', aws_access_key_id='x', aws_secret_access_key='x').create_bucket(Bucket='models')"
AUTH_MODE=none CONNECTIONS_SOURCE=static DATA_DIR=.data LOG_FORMAT=text \
S3_ENDPOINT=http://127.0.0.1:5005 BUCKET_NAME=models AWS_ACCESS_KEY_ID=x AWS_SECRET_ACCESS_KEY=x \
.venv/bin/python -m kweights
```

The app listens on port 8080. Run one import as an operator Job would, without a cluster:

```bash
mkdir -p /tmp/models
HF_REPO=Qwen/Qwen3-0.6B TARGET_TYPE=pvc TARGET_PATH=qwen3 TARGET_ROOT=/tmp/models LOG_FORMAT=text \
.venv/bin/python -m kweights.importer
```

## Frontend

```bash
cd frontend
npm ci
npm start            # http://localhost:9000, forwards /api and /auth to port 8080
npm run typecheck
npm run lint
npm run build        # into frontend/dist; the backend serves it with STATIC_DIR
```

## Operator

```bash
cd operator
make test            # fake client, no cluster
make generate        # after a change in api/ or a +kubebuilder marker
make image
```

`make generate` writes the CRD and the ClusterRole to `config/` and copies them into the chart
(`deploy/helm/kweights/files/`). CI fails when they are out of date.

Try it against a cluster you may change (a kind cluster, for example):

```bash
oc apply -f operator/config/crd/
cd operator && go run ./cmd --importer-image=ghcr.io/kweights/kweights:main
```

## Chart

```bash
helm lint deploy/helm/kweights --strict
for v in deploy/helm/kweights/ci/*.yaml; do helm template t deploy/helm/kweights -f "$v" > /dev/null; done
```

## Images

```bash
podman build -t kweights:dev -f Containerfile .
podman build -t kweights-operator:dev operator
```

## Before a pull request

- Tests and linters pass (CI runs the same commands).
- New behaviour has a test. A bug fix has a test that failed before the fix.
- Docs are updated when settings or behaviour change.
- Commits are signed off: `git commit -s` (see [CONTRIBUTING.md](../CONTRIBUTING.md)).
