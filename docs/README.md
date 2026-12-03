---
title: Overview
description: What kweights is, what it does today, and what is planned.
---

kweights loads Hugging Face models into Kubernetes and OpenShift AI, verified and ready to serve.

> [!NOTE]
> **Status: v0.2.0, the first release**
> kweights v0.2 is a web app, a Helm chart, the `KWeight` resource and its operator. The operator
> and imports into S3 connections and PVCs were tested on OpenShift AI 3.5. The
> [installation guide](getting-started/installation.md) shows how to install it.

## The problem

Getting a model from Hugging Face into OpenShift AI usually means: start a workbench, download
the model in a notebook, upload it to S3 with a script, and hope that every shard arrived.
Large models take hours. Downloads break. Tokens and S3 keys end up in notebooks.
A missing file only shows up when the model server fails to start.

## What kweights does

kweights is a small web service that runs in the cluster.

1. **Select.** You paste a Hugging Face repository id or link. kweights reads the model card
   and ticks the files a model server needs. You pick a project, a target in it, and a folder.
   The target is one of the project's S3 connections, or a PVC (cluster storage).
2. **Download.** A background job downloads each file. It uploads it to the connection's
   bucket, or writes it to the PVC. It keeps running when you close the browser.
3. **Verify.** kweights checks that the model folder is complete and records where it came from.
4. **Serve.** kweights shows what to enter in OpenShift AI's **Deploy model** form: the
   connection and path, or the PVC and path. A PVC is marked as model storage, so the form
   offers it.

Who may import where is decided by the cluster's own RBAC.

## Done and planned

| Feature                                                                    | Status                           |
| -------------------------------------------------------------------------- | -------------------------------- |
| Web app: Import, Models and Activity pages                                 | v0.1                             |
| S3 connections of OpenShift AI data science projects, or one shared bucket | v0.1                             |
| Kubernetes RBAC per project, checked with `SubjectAccessReview`            | v0.1                             |
| Sign-in: OpenShift login, OpenID Connect, trusted proxy                    | v0.1                             |
| File selection, completeness checks, provenance file, deploy hint          | v0.1                             |
| Background jobs that survive browser close and restarts                    | v0.1                             |
| Helm chart, Prometheus metrics                                             | v0.1                             |
| `KWeight` custom resource and operator (`oc get kweights`)                 | v0.2, tested on OpenShift AI 3.5 |
| PVC targets, marked as model storage for the dashboard                     | v0.2, tested on OpenShift AI 3.5 |
| First release (v0.2.0): published images and chart                         | v0.2.0, 4 Dec 2026               |
| Operator on by default in the chart; `operator.external`                   | v0.3                             |
| Install from OperatorHub, web app from a `KWeightsApp`                     | v0.3, community catalog          |
| Register imported models in Model Registry                                 | Planned                          |

## Where to go next

- [Install kweights](getting-started/installation.md) from OperatorHub or with Helm.
- [Import your first model](getting-started/first-import.md).
- Read the [architecture](concepts/architecture.md) and the
  [security model](concepts/security.md).
- See [related projects](project/related-projects.md) to choose the right tool.
