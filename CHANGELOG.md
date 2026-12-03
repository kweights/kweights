# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/). Before 1.0, a minor version may change settings
or the `KWeight` API (`v1alpha1`).

## [Unreleased]

### Operator

- OperatorHub: an OLM bundle for the community catalog (`ghcr.io/kweights/kweights-operator-bundle`,
  channel `alpha`, OpenShift 4.18 and later). `make bundle VERSION=` builds it; CI validates it
  with `operator-sdk bundle validate`.
- New `KWeightsApp` resource (short name `kwapp`): the operator installs the web app from it.
  The spec takes the Helm chart's values. Status shows the phase, the URL and the version.
  On with `--app-controller`, which the OperatorHub install sets.
- Every operator flag can also be set with an environment variable `KWEIGHTS_<FLAG>`.
- The operator passes `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` on to import Jobs.

### Chart

- `operator.enabled` is now `true` by default. An upgrade from 0.2 turns the operator on;
  set `operator.enabled=false` to keep the old behaviour.
- New `operator.external`: install only the web app, for an operator installed elsewhere.
- Proxy variables in `extraEnv` reach the operator too.

## [0.2.0] - 2026-12-04

First release (0.1 was the web app alone; 0.2 adds the operator). Tested on
OpenShift AI 3.5.3 (OpenShift 4.22): imports into an S3 connection and into a PVC, conflict
detection, retry, `deletionPolicy: Delete`, OpenShift sign-in redirect.

### Web app

- Import a Hugging Face model into an S3 connection of an OpenShift AI data science project.
  Default file selection: one weight format, one GGUF quantization, helper files.
- Resumable downloads; per file skip, download, upload, verify. The staging volume holds only
  the largest file.
- Completeness checks: safetensors headers, shards, GGUF magic and splits, tokenizer files.
  Provenance file `.kweights.json`.
- Models page: browse a connection, check a model, see where to point "Deploy model",
  delete (project admins).
- Activity page: jobs survive closing the browser; restarts mark them "interrupted" and
  Resume continues.
- Sign-in chosen at install: OpenShift (oauth-proxy), OpenID Connect, a trusted reverse proxy,
  or none for development.
- Permissions from Kubernetes RBAC through SubjectAccessReview, whatever the sign-in.
- Prometheus metrics, health and readiness probes on a management port, JSON logs.

### KWeight resource and operator

- `KWeight` (`kweights.github.io/v1alpha1`): one model from Hugging Face into an S3 connection
  or a PVC of the same namespace. `oc get kweights` shows repository, target, format, size and
  phase.
- Operator: runs each import as a Job in the KWeight's namespace, reports progress in the
  status, refuses a second KWeight on the same folder or PVC, marks PVCs as model storage for
  the OpenShift AI dashboard, `suspend`, retry with the annotation `kweights.github.io/retry`,
  `deletionPolicy: Retain | Delete`.
- Importer command `python -m kweights.importer` (in the kweights image).
- The web app can create KWeights (`IMPORT_RUNNER=kweights`), also into a PVC.

### Packaging

- Images `ghcr.io/kweights/kweights` and `ghcr.io/kweights/kweights-operator` (UBI 9, digests
  pinned, run as any non-root user with a read-only root file system).
- Helm chart `deploy/helm/kweights`, tested with Helm 3 and 4. The operator is off by default
  (`operator.enabled`).
- Documentation in `docs/`. Apache License 2.0. Commits signed off (DCO).
