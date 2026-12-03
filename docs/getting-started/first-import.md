---
title: Your first import
description: Import a small public model into an S3 connection or a PVC, and deploy it.
---

This walk-through imports a small public model. It takes a few minutes.

## Before you start

- kweights is [installed](installation.md) and you can open its route.
- You have a data science project in OpenShift AI with a place for the model:
  - an S3 connection. Add one in the dashboard: open the project, then **Connections**, then
    **Add connection**, type **S3 compatible object storage**;
  - or, when the [operator](../concepts/kweight-resource.md) is on, an empty PVC. Add one in
    the dashboard: open the project, then **Cluster storage**, then **Add cluster storage**.
    Give it more space than the model needs.
- You have the `edit` or `admin` role in that project.

## 1. Sign in

Open the kweights route and sign in. The masthead shows your user name.
If the project picker is empty, you have no project where you may import. Ask a project admin.

## 2. Look up the model

1. On the **Import** page, type `Qwen/Qwen3-0.6B` in **Hugging Face model**.
2. Choose **Look up**.

kweights reads the model card. It shows the parameters, the download size, and the files.
The files a model server needs are ticked: 9 of 10 files, 1.5 GB. Only `.gitattributes` is left
out.

## 3. Choose the target

1. Pick the **Project**.
2. With the operator, **Store in** offers **S3 connection** or **PVC**. Without it, kweights
   stores models in S3 connections only.
3. Pick the **S3 connection** or the **PVC**.
4. Keep the suggested folder, `qwen3-0.6b`, or type another one.
5. Choose **Import into** _your connection_ (or _PVC_).

The **Activity** page opens and shows the job.

## 4. Wait for the check

The job downloads each file, uploads it to the bucket or writes it to the PVC, and moves to the
next one. When all files are there, kweights checks the folder.
A finished job says **Check passed: the model is complete.**

## 5. Deploy

From an S3 connection:

1. Open the **Models** page and expand the folder.
2. The **Deploy in OpenShift AI** box shows the project, connection and path.
3. In the OpenShift AI dashboard, open the project, choose **Deploy model**, pick that
   connection and enter that path.

From a PVC:

1. kweights has marked the PVC as model storage.
2. In the OpenShift AI dashboard, open the project and choose **Deploy model**.
3. For the model location, pick the PVC under cluster storage. The path is the folder you chose.

[Deploy an imported model](../user-guides/deploy.md) has the details.

## Next steps

- [Import a gated model](../user-guides/import.md#gated-and-private-models) with a token.
- [Import a GGUF model](../user-guides/import.md#gguf-repositories) for llama.cpp.
