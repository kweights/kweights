---
title: Where models are stored
description: Project S3 connections, PVCs, one shared bucket, certificates and proxies.
---

kweights writes models to an S3 bucket or, with the operator, to a PVC. Buckets come from two
sources: the projects' S3 connections, or one shared bucket.

## Project connections (default)

`connections.source=kubernetes`. kweights offers the S3 connections of OpenShift AI data science
projects, the same ones the dashboard shows.

- A data science project is a namespace with the label `opendatahub.io/dashboard=true`
  (`connections.projectSelector`).
- An S3 connection is a Secret in that namespace with the same label and the annotation
  `opendatahub.io/connection-type-ref: s3` (or the older `opendatahub.io/connection-type: s3`).
- kweights reads `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_ENDPOINT`,
  `AWS_S3_BUCKET` and `AWS_DEFAULT_REGION` from it when a job runs.

Other connection types (`oci-v1`, `uri-v1`) are not offered.

Users add connections in the dashboard: open the project, **Connections**, **Add connection**.

## One shared bucket

`connections.source=static`. Every user imports into one bucket set by the administrator.
kweights shows it as a single connection.

With an ObjectBucketClaim in the release namespace:

```bash
--set connections.source=static \
--set connections.static.objectBucketClaim=models
```

Without one, set `connections.static.endpoint`, `connections.static.bucket` and
`connections.static.existingSecret` (a Secret with `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`).

## In-cluster S3

kweights uses path-style addressing, as OpenShift Data Foundation (NooBaa) needs.

## Certificates

By default the pod trusts:

- the cluster's trusted CA bundle (system CAs plus the CAs of the cluster-wide proxy), injected
  by OpenShift into the ConfigMap `kweights-trusted-ca`;
- the OpenShift service CA, for in-cluster S3 such as `https://s3.openshift-storage.svc`.

The pod waits until OpenShift has filled both ConfigMaps. On Kubernetes without these
OpenShift features, set `trustedCA.clusterBundle=false` and `trustedCA.serviceCA=false`.
For another CA, put it in a ConfigMap and set `trustedCA.configMap.name` and `.key`.

## Cluster-wide proxy

Set the proxy variables with `extraEnv`. `NO_PROXY` must include the Kubernetes API and
in-cluster S3. The chart also gives them to the operator, which passes them on to each import
Job. An operator installed from OperatorHub gets them from OLM on clusters with a cluster-wide
proxy:

```yaml
extraEnv:
  - name: HTTPS_PROXY
    value: http://proxy.example.com:3128
  - name: NO_PROXY
    value: .svc,.cluster.local,172.30.0.1,s3.example.com
```

## Hugging Face mirror

`imports.hfEndpoint` (default `https://huggingface.co`) points kweights at a Hub mirror.

## The staging volume

The data volume (`persistence.size`, default 100 GiB) holds the job database and the staging
area. Only the file in transit is stored, so its size must hold the largest single file of each
import that runs at the same time (`imports.workers`, default 2).

## PVC targets

With the operator (`operator.enabled=true`), a model can also go to a PersistentVolumeClaim in
the project, what the OpenShift AI dashboard calls cluster storage. Choose **Store in: PVC** on
the Import page, or write a [KWeight](../concepts/kweight-resource.md) with `target.pvc`.

- One model per PVC. A PVC that holds another KWeight's model cannot be chosen.
- The import runs as a Job in the project that mounts the PVC and writes the files in place.
  No staging volume is needed.
- When it is done, the PVC gets the annotations `dashboard.opendatahub.io/model-name` and
  `dashboard.opendatahub.io/model-path`. The dashboard then offers it under **Deploy model**.
- A `ReadWriteOnce` PVC that a model server uses can only be mounted on the same node.
