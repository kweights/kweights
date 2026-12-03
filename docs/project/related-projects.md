---
title: Related projects
description: Other ways to get models into OpenShift AI, and how kweights differs.
---

kweights is one of several ways to get models into OpenShift AI. Pick the one that fits.

## ODH Tools & Extensions Companion (odh-tec)

[odh-tec](https://github.com/rh-aiservices-bu/odh-tec), by Red Hat's AI Services team.
A personal workbench tool: an S3 and PVC browser, Hugging Face import to S3 or PVC with
streaming, and a VRAM estimator.

kweights is a shared cluster service instead: per-project RBAC on OpenShift AI connections,
sign-in, background jobs that survive restarts, file selection and completeness checks.
The two work well side by side.

## OpenShift AI model catalog

OpenShift AI 3.3 and later. Deploys public, non-gated Hugging Face models directly, as OCI
images (ModelCar), when the cluster has internet access.

kweights covers gated and private models, clusters with slow or restricted internet (download
once into in-cluster S3), GGUF models for llama.cpp, and checks before deploy.

## Kubeflow Model Registry async upload job

The Model Registry has an async upload Job (`kubeflow/hub`, `jobs/async-upload`). It takes
`hf://`, `s3://` or `https://` sources and writes to S3, or to an OCI registry as a ModelCar.
It downloads the whole repository, then uploads it.

|                    | Model Registry async upload                              | kweights                                                        |
| ------------------ | -------------------------------------------------------- | --------------------------------------------------------------- |
| Files              | Whole repository (every format, every GGUF quantization) | Selected files: one format, one GGUF quantization, helper files |
| Disk needed        | The whole model                                          | The largest single file (S3 target)                             |
| Completeness check | No                                                       | safetensors headers, shards, GGUF magic and splits, tokenizer   |
| Resume             | Starts over                                              | Skips files already present and correct                         |
| PVC target         | No                                                       | Yes, marked as model storage for the dashboard                  |
| Who may import     | Model Registry users                                     | Kubernetes RBAC in the project                                  |
| OCI / ModelCar     | Yes                                                      | No: register in Model Registry and use its Job                  |

kweights does not repeat the OCI part. Registering imported models in Model Registry is on the
[roadmap](roadmap.md).

## KServe `hf://` storage URI

Pulls the model from Hugging Face every time the model server starts. Simple, but each start
depends on Hugging Face being reachable.

## Command-line tools

`hf download` plus `aws s3 sync`, or mirror scripts. Fine for one person. No permissions, checks
or history.
