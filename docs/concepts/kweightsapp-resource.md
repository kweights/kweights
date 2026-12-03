---
title: The KWeightsApp resource
description: How the operator installs the kweights web app from a KWeightsApp, for OperatorHub installs.
---

A `KWeightsApp` installs the kweights web app in its namespace. It is used when kweights comes
from OperatorHub, where OLM installs only the operator. With the Helm chart you do not need it.

```bash
oc get kwapp -n kweights
NAME       PHASE   VERSION   URL                                              AGE
kweights   Ready   0.3.0     https://kweights-kweights.apps.example.com       2m
```

## Settings

The spec takes the values of the kweights Helm chart
([Helm values](../reference/helm-values.md)), in YAML instead of `--set`. An empty spec installs
the defaults: OpenShift login, the S3 connections and PVCs of every data science project.

```yaml
apiVersion: kweights.github.io/v1alpha1
kind: KWeightsApp
metadata:
  name: kweights
  namespace: kweights
spec:
  adminGroups: [ai-platform-admins]
  connections:
    namespaces: [team-a, team-b]   # only these projects
  persistence:
    size: 200Gi
```

The operator checks the spec against the chart's schema. A wrong value gives phase `Failed` and
the error in `status.message`; nothing changes until the spec is fixed.

Some values are set by the operator and cannot be changed:

- `operator.enabled` and `operator.external` are `true`: the web app creates KWeights, and this
  operator runs them. The KWeightsApp never installs a second operator or the CRD.
- `image`: the kweights image of the operator's own version. Set `image.repository` (and `tag`
  or `digest`) to use a mirror.

## How it works

The operator carries the kweights Helm chart of its own version. For each KWeightsApp it renders
the chart with the spec as values, the KWeightsApp's name as the release name and its namespace,
and applies the result with server-side apply. Every object gets the labels
`kweights.github.io/app-name` and `kweights.github.io/app-namespace`. Objects in the KWeightsApp's
namespace are owned by it.

The operator applies the chart again when the spec changes, every 10 minutes (to put back changes
made by hand), and after an operator upgrade. Objects that a new spec no longer renders are
deleted, except volumes: they hold data.

The name of the KWeightsApp names the objects, as the release name does with Helm: `kweights`
gives the Deployment, Service and Route `kweights`. Names are at most 53 characters. Several
KWeightsApps in different namespaces are possible, for example one per team with
`connections.namespaces`.

## Status

| Field                | Meaning                                                           |
| -------------------- | ----------------------------------------------------------------- |
| `phase`              | `Installing`, `Ready`, `Failed` or `Deleting`                     |
| `url`                | Where to open the web app (from the Route or Ingress)             |
| `version`            | The installed kweights version                                    |
| `message`            | What is happening, or the error                                   |
| `conditions`         | `Ready`                                                           |
| `observedGeneration` | The spec generation the status is about                           |

`Ready` means the web app's Deployment is available.

## Delete

`oc delete kweightsapp kweights -n kweights` removes the web app: its Deployment, Service, Route,
data volume and roles, also the cluster-wide ones (a finalizer does this). Objects with the
annotation `helm.sh/resource-policy: keep` stay, as with `helm uninstall`. The KWeights, the
models in the buckets and on the PVCs, and the operator stay.

## Permissions

Kubernetes lets the operator give the web app only rights it holds itself. So an operator from
OperatorHub has, besides the rights of the [KWeight](kweight-resource.md) controller:

- create, change and delete the web app's objects: Deployments, Services, Routes, Ingresses,
  NetworkPolicies, ServiceMonitors, ServiceAccounts, ConfigMaps, Secrets, PVCs, and ClusterRoles,
  ClusterRoleBindings and RoleBindings;
- the web app's own rights: list namespaces, read Secrets and PVCs in all projects, create
  SubjectAccessReviews, and manage KWeights.

The web app shows a project's connections only to users who may read its Secrets themselves.
See [security](security.md).
