---
title: Helm values
description: The main values of the kweights Helm chart.
---

The chart is `oci://ghcr.io/kweights/charts/kweights` (source: `deploy/helm/kweights`). Set values with `--set`, `--set-json` or `-f values.yaml`.

| Value                                                    | Default                                       | Meaning                                                                                    |
| -------------------------------------------------------- | --------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `image.repository`, `.tag`, `.digest`                    | `ghcr.io/kweights/kweights`, chart appVersion | Image. A digest wins over the tag                                                          |
| `auth.mode`                                              | `openshift`                                   | `openshift`, `oidc`, `proxy` or `none`                                                     |
| `auth.openshift.image`                                   | `ose-oauth-proxy-rhel9:v4.18`, pinned digest  | oauth-proxy image                                                                          |
| `auth.openshift.sar`                                     | empty                                         | Extra check at sign-in, e.g. `{"namespace":"kweights","resource":"services","verb":"get"}` |
| `auth.oidc.issuer`, `.clientId`, `.existingSecret`       | empty                                         | Required with `oidc`. The Secret holds `OIDC_CLIENT_SECRET` and `SESSION_SECRET`           |
| `auth.oidc.usernameClaim`, `.groupsClaim`                | `preferred_username`, `groups`                | Claims                                                                                     |
| `auth.oidc.usernamePrefix`, `.groupsPrefix`              | empty                                         | Prefixes added to match the cluster's names                                                |
| `auth.proxy.userHeader`, `.emailHeader`, `.groupsHeader` | `X-Forwarded-User`, `-Email`, `-Groups`       | Headers set by the proxy                                                                   |
| `auth.proxy.sidecar.*`                                   | off                                           | Proxy container in the pod                                                                 |
| `auth.proxy.allowedFrom`                                 | empty                                         | NetworkPolicy peers of an external proxy                                                   |
| `auth.none.allow`                                        | `false`                                       | Must be `true` for `auth.mode=none`                                                        |
| `allowedGroups`                                          | empty                                         | Groups that may sign in. Empty: everybody                                                  |
| `adminGroups`                                            | empty                                         | Groups that see and manage every import job                                                |
| `publicUrl`                                              | derived                                       | External URL                                                                               |
| `connections.source`                                     | `kubernetes`                                  | `kubernetes` or `static`                                                                   |
| `connections.namespaces`                                 | empty                                         | Limit to these namespaces                                                                  |
| `connections.projectSelector`                            | `opendatahub.io/dashboard=true`               | Label of data science projects                                                             |
| `connections.static.*`                                   | empty                                         | The shared bucket                                                                          |
| `imports.workers`                                        | `2`                                           | Imports at the same time                                                                   |
| `imports.hfEndpoint`                                     | `https://huggingface.co`                      | Hub URL or mirror                                                                          |
| `persistence.size`                                       | `100Gi`                                       | Data volume                                                                                |
| `persistence.storageClass`                               | cluster default                               | Storage class                                                                              |
| `persistence.existingClaim`                              | empty                                         | Use this PVC instead                                                                       |
| `trustedCA.clusterBundle`, `.serviceCA`                  | `true`                                        | OpenShift CA injection                                                                     |
| `route.enabled`, `.host`                                 | `true`, generated                             | Route                                                                                      |
| `ingress.*`                                              | off                                           | Ingress instead of a Route                                                                 |
| `metrics.port`                                           | `9090`                                        | Management port                                                                            |
| `metrics.serviceMonitor.enabled`                         | `false`                                       | Create a ServiceMonitor                                                                    |
| `networkPolicy.enabled`                                  | `true`                                        | Create the NetworkPolicy                                                                   |
| `resources`                                              | 100m CPU, 512Mi to 2Gi memory                 | App container resources                                                                    |
| `extraEnv`, `extraVolumes`, `extraVolumeMounts`          | empty                                         | Anything else                                                                              |
| `operator.enabled`                                       | `true`                                        | The operator and the KWeight CRD. `false`: the web app imports itself, S3 only             |
| `operator.external`                                      | `false`                                       | The operator comes from elsewhere (OperatorHub): install only the web app                  |
| `operator.webImports`                                    | `true`                                        | The web page creates KWeights                                                              |
| `operator.installCRD`, `.aggregateRoles`                 | `true`                                        | CRD, and KWeight rights in the edit, admin and view roles                                  |
| `operator.importer.stagingSize`                          | `100Gi`                                       | Staging volume of S3 imports (largest file)                                                |
| `operator.importer.stagingStorageClass`                  | empty                                         | A PVC per import instead of an emptyDir                                                    |
| `operator.openshiftCA`                                   | `true`                                        | Trust OpenShift's CA bundle and service CA in importers                                    |

Every value, with comments, is in [values.yaml](https://github.com/kweights/kweights/blob/main/deploy/helm/kweights/values.yaml).
The environment variables behind them are in the [configuration reference](configuration.md).
