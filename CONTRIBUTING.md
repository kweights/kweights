# Contributing to kweights

Thank you for helping. Bug reports, documentation fixes and code are all welcome.
For a large change, please open an issue first so we can agree on the approach.

## Layout

| Path | What |
| --- | --- |
| `backend/` | Python (FastAPI) service: API, import jobs, checks |
| `frontend/` | React + TypeScript + PatternFly web UI |
| `operator/` | Go operator for the `KWeight` resource (controller-runtime) |
| `deploy/helm/kweights/` | Helm chart |
| `docs/` | Documentation |
| `brand/` | Logo, icons and colours |
| `docs/design/` | Design documents (for example the `KWeight` resource) |

## Backend

```
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/ruff check kweights tests
```

Tests use [moto](https://github.com/getmoto/moto) for S3 and a fake Kubernetes API
(`tests/conftest.py`), so no cluster is needed.

Run the service locally with a fake S3 and sign-in turned off:

```
.venv/bin/moto_server -p 5005 &
.venv/bin/python -c "import boto3; boto3.client('s3', endpoint_url='http://127.0.0.1:5005', region_name='us-east-1', aws_access_key_id='x', aws_secret_access_key='x').create_bucket(Bucket='models')"
AUTH_MODE=none CONNECTIONS_SOURCE=static DATA_DIR=.data LOG_FORMAT=text \
S3_ENDPOINT=http://127.0.0.1:5005 BUCKET_NAME=models AWS_ACCESS_KEY_ID=x AWS_SECRET_ACCESS_KEY=x \
.venv/bin/python -m kweights
```

## Operator

```
cd operator
make test        # go test ./... (fake Kubernetes client, no cluster needed)
make generate    # after changing api/ or a +kubebuilder marker: CRD, ClusterRole, deepcopy
make image       # podman build
```

`make generate` writes `config/crd/` and `config/rbac/`. Commit them: CI fails when they are
out of date.

## Rules

- Pin dependency versions. Choose releases that are at least two weeks old.
- Never commit secrets, kubeconfigs, `.env` files or data folders.
- Add a test for each bug fix and each feature.
- Write documentation in plain, short sentences, with real file names and commands.

The website and its documentation are in a separate repository:
[kweights/kweights.github.io](https://github.com/kweights/kweights.github.io).

## Sign your commits (DCO)

Every commit must be signed off under the
[Developer Certificate of Origin](https://developercertificate.org/) (DCO). By signing off you
state that you wrote the change, or have the right to submit it, under the project's licence.
This is the same rule as in Kubeflow and other CNCF projects.

Add the sign-off with `-s`:

```
git commit -s -m "Explain the change"
```

This adds a line with your name and e-mail address from your git settings:

```
Signed-off-by: Your Name <you@example.com>
```

Forgot it? Fix the last commit with `git commit --amend -s --no-edit`, or several commits with
`git rebase --signoff main`. Pull requests with unsigned commits are not merged.

## Commits and pull requests

- One topic per pull request. Explain what changes and why.
- Every commit is signed off (see above).
- CI must pass: tests, lint, frontend build, `helm lint`.
- By contributing you agree that your work is licensed under the Apache License 2.0.
