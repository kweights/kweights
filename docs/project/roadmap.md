---
title: Roadmap
description: What is done, what comes next, and what is not planned.
---

kweights v0.2 is done and tested on OpenShift AI 3.5. There is no release yet.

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
- Off by default in the chart. Turn it on with `operator.enabled=true`.

Tested on OpenShift AI 3.5.3 (OpenShift 4.22) with `operator.enabled=true`:

- an import into an S3 connection, with a passed completeness check;
- an import into a PVC; the PVC got the dashboard annotations, so **Deploy model** offers it;
- a second KWeight on the same folder is refused (`Conflict`);
- retry with the annotation `kweights.github.io/retry`;
- `deletionPolicy: Delete` removes the files;
- a clear message for a repository that does not exist;
- OpenShift sign-in.

Not tested yet: the web UI in a browser together with the operator.

## Next

- The first release, v0.2.0: a version tag, published images and the chart on ghcr.io.
- Install the operator through OperatorHub (OLM).
- Register imported models in the Model Registry (`spec.register`). Its tools can then build
  an OCI image (ModelCar).

## Later

- An `oc` / `kubectl` plugin and plain-Kubernetes guides, when users ask for them.

## Not planned

- OCI or ModelCar output: the OpenShift AI model catalog and Model Registry cover packaging.
- Deploying models: kweights hands over to OpenShift AI's **Deploy model**.
- `hf://` URI deploys: KServe does that.

Ideas and votes are welcome in the [issues](https://github.com/kweights/kweights/issues).
