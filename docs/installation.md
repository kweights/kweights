# Installation

kweights installs with a Helm chart, in its own namespace.
The chart is in `deploy/helm/kweights`.

## Before you start

- OpenShift 4.14 or later with OpenShift AI (or Open Data Hub). Data science projects and
  their S3 connections come from the OpenShift AI dashboard.
- Helm 3 or Helm 4. CI tests the chart with Helm 3.22 and 4.3.
- Cluster admin rights for the install. The chart creates a ClusterRole and ClusterRoleBindings
  (or RoleBindings in the namespaces you list).
- A storage class for a `ReadWriteOnce` volume. Its size must hold the largest single file of
  each import that runs at the same time (default: 2 imports, 100 GiB).
- Egress to `huggingface.co` and its file hosts, or a Hub mirror (`imports.hfEndpoint`).

CI publishes the images `ghcr.io/kweights/kweights` and `ghcr.io/kweights/kweights-operator`
with the tag `main` (and `sha-<commit>`). Releases add a version tag. While the repository is
private, the images are private too: give the cluster a pull secret, or build the image and
push it to a registry the cluster can pull from:

```bash
podman build -t <registry>/kweights:0.1.0 -f Containerfile .
podman push <registry>/kweights:0.1.0
```

Then add `--set image.repository=<registry>/kweights` to the commands below.

## Install

### OpenShift login (default)

Users sign in with the cluster's login page. An oauth-proxy sidecar runs in front of the app.

```bash
helm install kweights deploy/helm/kweights \
  --namespace kweights --create-namespace \
  --set adminGroups='{ai-platform-admins}'
```

### OpenID Connect

Register a confidential client at your provider with the redirect URI
`https://<host>/auth/callback`. Then:

```bash
oc create namespace kweights
oc create secret generic kweights-oidc -n kweights \
  --from-literal=OIDC_CLIENT_SECRET='<client secret>' \
  --from-literal=SESSION_SECRET="$(openssl rand -base64 48)"

helm install kweights deploy/helm/kweights \
  --namespace kweights \
  --set auth.mode=oidc \
  --set auth.oidc.issuer=https://keycloak.example.com/realms/ai \
  --set auth.oidc.clientId=kweights \
  --set auth.oidc.existingSecret=kweights-oidc \
  --set route.host=kweights.apps.example.com
```

Without `route.host` or `publicUrl`, the chart asks the cluster for its apps domain. That works
with `helm install` and `helm upgrade`, not with `helm template`.

User names and groups from the provider must match the names in the cluster's RoleBindings.
If the cluster adds a prefix to them (for example `oidc:`), set `auth.oidc.usernamePrefix` and
`auth.oidc.groupsPrefix` to the same prefix.

### Trusted reverse proxy

kweights trusts the user and group headers. So only the proxy may reach it.
The chart refuses to install unless one of these is true:

1. The proxy runs in the kweights pod (`auth.proxy.sidecar`). kweights listens on
   `127.0.0.1:8080` only, and the Service and Route point to the proxy.
2. The proxy runs elsewhere and is listed in `auth.proxy.allowedFrom`. A NetworkPolicy lets only
   that proxy connect. No Route is created: expose the proxy instead.

Example with an oauth2-proxy sidecar (`proxy-values.yaml`):

```yaml
auth:
  mode: proxy
  proxy:
    # The header with the user name the cluster's RoleBindings use.
    userHeader: X-Forwarded-Preferred-Username
    groupsHeader: X-Forwarded-Groups
    sidecar:
      enabled: true
      port: 4180
      container:
        name: oauth2-proxy
        image: quay.io/oauth2-proxy/oauth2-proxy:<version>
        args:
          - --http-address=0.0.0.0:4180
          - --upstream=http://127.0.0.1:8080
          - --provider=oidc
          - --oidc-issuer-url=https://login.example.com
          - --pass-user-headers=true
          - --email-domain=*
        envFrom:
          - secretRef:
              name: oauth2-proxy   # OAUTH2_PROXY_CLIENT_ID, _CLIENT_SECRET, _COOKIE_SECRET
        ports:
          - name: proxy
            containerPort: 4180
```

```bash
helm install kweights deploy/helm/kweights \
  --namespace kweights --create-namespace -f proxy-values.yaml
```

The proxy must replace these headers on every request, so a client cannot send its own.
Check which header carries the user name that the cluster uses: oauth2-proxy sends the
provider's user ID in `X-Forwarded-User` and the user name in `X-Forwarded-Preferred-Username`.

### Development without sign-in

`auth.mode=none` gives every visitor the same user. The chart needs `auth.none.allow=true` for it.
Use it only on a cluster nobody else can reach.

## Open it

```bash
oc get route kweights -n kweights -o jsonpath='https://{.spec.host}{"\n"}'
```

## Give people access

kweights asks the cluster what each user may do in each project:

| The user may... | in kweights |
| --- | --- |
| `get secrets` (the `edit` or `admin` role) | see the project's S3 connections, import, check models |
| `create rolebindings` (the `admin` role) | also delete models |

Members of `adminGroups` also see and manage every import job. They get no extra project access.
To limit who may sign in at all, set `allowedGroups`.

## Choices

### Limit kweights to some projects

By default the service account may read secrets in every namespace. It reads them only for
users who may read them too. To give it less, list the namespaces:

```bash
--set-json 'connections.namespaces=["team-a","team-b"]'
```

The chart then creates RoleBindings in these namespaces only, and kweights offers only
these projects. Add a namespace with `helm upgrade`.

### One shared bucket instead of project connections

```bash
--set connections.source=static \
--set connections.static.objectBucketClaim=models
```

The ObjectBucketClaim must be in the release namespace. Without one, set
`connections.static.endpoint`, `connections.static.bucket` and `connections.static.existingSecret`
(a Secret with `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`).
Everybody may import. Members of `adminGroups` may delete models.

### Certificates

By default the pod trusts:

- the cluster's trusted CA bundle (system CAs plus the CAs of the cluster-wide proxy), injected
  by OpenShift into the ConfigMap `kweights-trusted-ca`;
- the OpenShift service CA, for in-cluster S3 such as `https://s3.openshift-storage.svc`.

The pod waits until OpenShift has filled both ConfigMaps. On Kubernetes without these
OpenShift features, set `trustedCA.clusterBundle=false` and `trustedCA.serviceCA=false`.
For another CA, put it in a ConfigMap and set `trustedCA.configMap.name` and `.key`.

### Cluster-wide proxy

Set the proxy variables with `extraEnv`. `NO_PROXY` must include the Kubernetes API and
in-cluster S3:

```yaml
extraEnv:
  - name: HTTPS_PROXY
    value: http://proxy.example.com:3128
  - name: NO_PROXY
    value: .svc,.cluster.local,172.30.0.1,s3.example.com
```

### Metrics

Port 9090 serves `/metrics`, `/healthz` and `/readyz`. With user workload monitoring on, set
`metrics.serviceMonitor.enabled=true`. The metrics are listed in
[configuration.md](configuration.md#metrics).

### Network policy

The chart allows traffic to the web port from the OpenShift router only, and to port 9090 from
the monitoring namespaces. Change this with `networkPolicy.webFrom` and
`networkPolicy.metricsFrom`, or turn it off with `networkPolicy.enabled=false`.

### Operator and KWeights (preview)

```bash
--set operator.enabled=true
```

This installs:

- the `KWeight` CustomResourceDefinition (`oc get kweights`). It stays when the chart is
  uninstalled, so the KWeights are not lost;
- the operator (`ghcr.io/kweights/kweights-operator`). It runs each import as a Job in the
  KWeight's project, with the kweights image as the importer;
- roles: project editors and admins may create KWeights, viewers may read them.

The web page then creates KWeights instead of downloading in its own pod
(`operator.webImports=true`). Its service account may then also create and patch Secrets, for
tokens typed in the page.

The operator works in every namespace, also when `connections.namespaces` limits the web page.
It creates a ServiceAccount, Role and RoleBinding `kweights-importer` in each project that
runs an import. On plain Kubernetes, set `operator.openshiftCA=false`.

The operator has not been tested on a cluster yet. The design is in
[design/kweight-crd.md](design/kweight-crd.md).

### Kubernetes without Routes

```bash
--set route.enabled=false --set ingress.enabled=true \
--set ingress.host=kweights.example.com
```

## Values

| Value | Default | Meaning |
| --- | --- | --- |
| `image.repository`, `.tag`, `.digest` | `ghcr.io/kweights/kweights`, chart appVersion | Image. A digest wins over the tag |
| `auth.mode` | `openshift` | `openshift`, `oidc`, `proxy` or `none` |
| `auth.openshift.image` | `ose-oauth-proxy-rhel9:v4.18`, pinned digest | oauth-proxy image |
| `auth.openshift.sar` | empty | Extra check at sign-in, e.g. `{"namespace":"kweights","resource":"services","verb":"get"}` |
| `auth.oidc.issuer`, `.clientId`, `.existingSecret` | empty | Required with `oidc`. The Secret holds `OIDC_CLIENT_SECRET` and `SESSION_SECRET` |
| `auth.oidc.usernameClaim`, `.groupsClaim` | `preferred_username`, `groups` | Claims |
| `auth.oidc.usernamePrefix`, `.groupsPrefix` | empty | Prefixes added to match the cluster's names |
| `auth.proxy.userHeader`, `.emailHeader`, `.groupsHeader` | `X-Forwarded-User`, `-Email`, `-Groups` | Headers set by the proxy |
| `auth.proxy.sidecar.*` | off | Proxy container in the pod |
| `auth.proxy.allowedFrom` | empty | NetworkPolicy peers of an external proxy |
| `auth.none.allow` | `false` | Must be `true` for `auth.mode=none` |
| `allowedGroups` | empty | Groups that may sign in. Empty: everybody |
| `adminGroups` | empty | Groups that see and manage every import job |
| `publicUrl` | derived | External URL |
| `connections.source` | `kubernetes` | `kubernetes` or `static` |
| `connections.namespaces` | empty | Limit to these namespaces |
| `connections.projectSelector` | `opendatahub.io/dashboard=true` | Label of data science projects |
| `connections.static.*` | empty | The shared bucket |
| `imports.workers` | `2` | Imports at the same time |
| `imports.hfEndpoint` | `https://huggingface.co` | Hub URL or mirror |
| `persistence.size` | `100Gi` | Data volume |
| `persistence.storageClass` | cluster default | Storage class |
| `persistence.existingClaim` | empty | Use this PVC instead |
| `trustedCA.clusterBundle`, `.serviceCA` | `true` | OpenShift CA injection |
| `route.enabled`, `.host` | `true`, generated | Route |
| `ingress.*` | off | Ingress instead of a Route |
| `metrics.port` | `9090` | Management port |
| `metrics.serviceMonitor.enabled` | `false` | Create a ServiceMonitor |
| `networkPolicy.enabled` | `true` | Create the NetworkPolicy |
| `resources` | 100m CPU, 512Mi to 2Gi memory | App container resources |
| `operator.enabled` | `false` | Install the operator and the KWeight CRD |
| `operator.webImports` | `true` | The web page creates KWeights |
| `operator.installCRD`, `.aggregateRoles` | `true` | CRD, and KWeight rights in the edit, admin and view roles |
| `operator.importer.stagingSize` | `100Gi` | Staging volume of S3 imports (largest file) |
| `operator.importer.stagingStorageClass` | empty | A PVC per import instead of an emptyDir |
| `operator.openshiftCA` | `true` | Trust OpenShift's CA bundle and service CA in importers |
| `extraEnv`, `extraVolumes`, `extraVolumeMounts` | empty | Anything else |

Every value, with comments, is in [values.yaml](../deploy/helm/kweights/values.yaml).
The environment variables behind them are in [configuration.md](configuration.md).

## Upgrade and uninstall

```bash
helm upgrade kweights deploy/helm/kweights -n kweights --reuse-values
helm uninstall kweights -n kweights
```

An upgrade restarts the pod. Running imports are marked "interrupted"; resume them on the
Activity page. Uninstall keeps the models in the buckets. It deletes the data volume with the
job list. It keeps the KWeight CRD and the KWeights. To remove them too, run
`oc delete kweights --all -A` before `helm uninstall`: the operator must still run to remove
their finalizers. Then, after the uninstall, `oc delete crd kweights.kweights.github.io`.
