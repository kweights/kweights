---
title: Roadmap
description: What is done, what comes next, and what is not planned.
---

kweights v0.2.0, the first release, is done and tested on OpenShift AI 3.5. v0.3 adds
OperatorHub.

## Done

### v0.1: web app and Helm chart

- The web app: Import, Models and Activity pages.
- Sign-in modes `openshift`, `oidc`, `proxy` and `none`; RBAC with `SubjectAccessReview`.
- File selection, completeness checks, provenance file, deploy hint.
- Background jobs that resume; Prometheus metrics; probes.
- The container image and the Helm chart, built and tested in CI.

### v0.2: KWeight resource, operator, PVC targets

- A namespaced `KWeight` custom resource per import: `oc get kweights`.
- A Go operator runs each import as a Job in the target project.
- PVC targets, marked as model storage for the OpenShift AI dashboard.
- The web UI creates KWeights, into an S3 connection or a PVC.
- Off by default in the chart in v0.2 (`operator.enabled=true` turned it on).

Tested on OpenShift AI 3.5.3 (OpenShift 4.22) with `operator.enabled=true`:

- an import into an S3 connection, with a passed completeness check;
- an import into a PVC; the PVC got the dashboard annotations, so **Deploy model** offers it;
- a second KWeight on the same folder is refused (`Conflict`);
- retry with the annotation `kweights.github.io/retry`;
- `deletionPolicy: Delete` removes the files;
- a clear message for a repository that does not exist;
- OpenShift sign-in;
- the web UI with the operator: an import started on the Import page runs as a `KWeight`.

### v0.3: OperatorHub

- The operator in the OperatorHub community catalog (OLM bundle, channel `alpha`).
- A `KWeightsApp` resource: the operator installs the web app from it, with the chart's
  settings in its spec.
- The operator is on by default in the Helm chart. `operator.external=true` installs only the
  web app, for an operator from somewhere else.
- The operator passes the cluster proxy on to import Jobs; every operator flag can be set
  with an environment variable.

## Next

- Register imported models in the Model Registry (`spec.register`). Its tools can then build
  an OCI image (ModelCar).

## Later

- An `oc` / `kubectl` plugin and plain-Kubernetes guides, when users ask for them.

## Not planned

- The certified operator catalog: the community catalog is enough for now.
- OCI or ModelCar output: the OpenShift AI model catalog and Model Registry cover packaging.
- Deploying models: kweights hands over to OpenShift AI's **Deploy model**.
- `hf://` URI deploys: KServe does that.

Ideas and votes are welcome in the [issues](https://github.com/kweights/kweights/issues).
