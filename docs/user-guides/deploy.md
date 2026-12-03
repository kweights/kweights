---
title: Deploy an imported model
description: Point OpenShift AI's Deploy model form at the imported folder, in an S3 connection or on a PVC.
---

kweights does not deploy models. It tells you what to enter in OpenShift AI's
**Deploy model** form. That is a pair: the connection and the path, or the PVC and the path.

## From an S3 connection

### Find the deploy hint

1. Open the **Models** page and pick the project and connection.
2. Expand the folder. Its status should be `OK`.
3. The box **Deploy in OpenShift AI** shows the **Project**, the **Connection** and the **Path**.
   Copy the path.

### Deploy in OpenShift AI

1. In the OpenShift AI dashboard, open the same project.
2. Choose **Deploy model**.
3. For the model location, choose the existing connection that kweights showed.
4. Enter the path.
5. Pick a serving runtime that fits the format:
   a vLLM runtime for safetensors folders, a llama.cpp runtime for GGUF folders.

## From a PVC

When an import into a PVC is done, kweights sets two annotations on the PVC:
`dashboard.opendatahub.io/model-name` and `dashboard.opendatahub.io/model-path`.
The dashboard then treats the PVC as model storage.

1. In the OpenShift AI dashboard, open the project.
2. Choose **Deploy model**.
3. For the model location, pick the PVC under cluster storage.
4. The path is the folder you chose on the Import page. Enter it if the form asks for it.
5. Pick a serving runtime that fits the format, as above.

The [Models](models.md) page browses S3 connections only. For a PVC, the pair
is also in the KWeight's status (below).

## GGUF folders with more than one model

If a folder holds several GGUF models, the runtime cannot guess which one to load.
Set `MODEL_FILE` in the deployment, or import each quantization into its own folder (the default).

## The pair in the KWeight status

With the operator, each import is a [KWeight](../concepts/kweight-resource.md). The pair is
in its `status.deploy`:

```bash
oc get kw qwen-27b-gguf -n team-a -o jsonpath='{.status.deploy}'
```

For an S3 target it holds `connection` and `path`. For a PVC it holds `clusterStorage` (the
PVC) and `path`.
