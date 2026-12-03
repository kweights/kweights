---
title: Install kweights
description: Install kweights from OperatorHub or with the Helm chart, with OpenShift login, OpenID Connect or a trusted proxy.
sidebar:
  label: Installation
---

kweights installs in one of two ways. Both give the same web app and the same `KWeight` operator.
Pick one; do not install both on a cluster.

| Way | For | What you do |
| --- | --- | --- |
| [OperatorHub](#install-from-operatorhub) | OpenShift | Install the operator, then create a `KWeightsApp` |
| [Helm](#install-with-helm) | OpenShift and Kubernetes | `helm install` |

## Before you start

- OpenShift with OpenShift AI (or Open Data Hub). Data science projects, their S3 connections and
  their cluster storage (PVCs) come from the OpenShift AI dashboard. OperatorHub installs need
  OpenShift 4.18 or later. kweights was tested on OpenShift AI 3.5.3 with OpenShift 4.22.
- Cluster admin rights for the install. kweights creates a CustomResourceDefinition, ClusterRoles
  and ClusterRoleBindings.
- A storage class for `ReadWriteOnce` volumes: the web app's data volume, and the staging volume
  of each S3 import, which holds the largest single file of the model (default limit 100 GiB).
- Egress to `huggingface.co` and its file hosts, or a Hub mirror.

## Install from OperatorHub

> [!NOTE]
> **Community catalog**
> kweights is submitted to the community catalog of OperatorHub. Until it is listed there,
> install the same bundle with `operator-sdk run bundle ghcr.io/kweights/kweights-operator-bundle:0.3.0 -n kweights`.

### 1. Install the operator

In the OpenShift console, open OperatorHub (in newer versions it is called the software
catalog), search for **kweights** and install it. Keep the suggested
namespace `kweights` and the mode **All namespaces on the cluster**.

Or with `oc`:

```bash
oc create namespace kweights
oc apply -f - <<'EOF'
apiVersion: operators.coreos.com/v1
kind: OperatorGroup
metadata:
  name: kweights
  namespace: kweights
spec: {}
---
apiVersion: operators.coreos.com/v1alpha1
kind: Subscription
metadata:
  name: kweights
  namespace: kweights
spec:
  channel: alpha
  name: kweights
  source: community-operators
  sourceNamespace: openshift-marketplace
EOF
oc get csv -n kweights   # wait for PHASE Succeeded
```

The operator can now run imports: `oc get kweights -A` works, and so does `oc apply` of a
[KWeight](../concepts/kweight-resource.md).

### 2. Create the web app

The web app is a `KWeightsApp` in the namespace `kweights`. After the install, the console
offers to create one. Or:

```bash
oc apply -f - <<'EOF'
apiVersion: kweights.github.io/v1alpha1
kind: KWeightsApp
metadata:
  name: kweights
  namespace: kweights
spec:
  adminGroups: [ai-platform-admins]   # may see every import; optional
EOF
oc get kwapp -n kweights   # PHASE Ready, and the URL
```

Users sign in with the cluster's login page. The spec takes the same settings as the
[Helm values](../reference/helm-values.md): other sign-in modes, limits to some projects,
certificates and more. [The KWeightsApp resource](../concepts/kweightsapp-resource.md) explains
how it works.

For example, with OpenID Connect (create the Secret first, as in
[OpenID Connect](#openid-connect) below):

```yaml
apiVersion: kweights.github.io/v1alpha1
kind: KWeightsApp
metadata:
  name: kweights
  namespace: kweights
spec:
  auth:
    mode: oidc
    oidc:
      issuer: https://keycloak.example.com/realms/ai
      clientId: kweights
      existingSecret: kweights-oidc
  route:
    host: kweights.apps.example.com
```

### Operator settings

Set environment variables in the Subscription, for example a Hugging Face mirror or a storage
class for the staging volumes:

```bash
oc patch subscription kweights -n kweights --type merge -p \
  '{"spec":{"config":{"env":[{"name":"KWEIGHTS_HF_ENDPOINT","value":"https://hf-mirror.example.com"},
  {"name":"KWEIGHTS_STAGING_STORAGE_CLASS","value":"fast-ssd"}]}}}'
```

Every setting is in [Configuration](../reference/configuration.md#operator). The cluster-wide
proxy is passed on to every import.

## Install with Helm

The chart is `oci://ghcr.io/kweights/charts/kweights`; its source is `deploy/helm/kweights` in
the [main repository](https://github.com/kweights/kweights). It installs the web app and the
operator. Helm 3 or Helm 4; CI tests the chart with Helm 3.22 and 4.3.

The administrator picks a sign-in mode with the value `auth.mode`. In every mode, permissions
come from Kubernetes RBAC. [Authentication](../administration/authentication.md) explains each
mode.

### OpenShift login (default)

Users sign in with the cluster's login page. An oauth-proxy sidecar runs in front of the app.

```bash
helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.3.0 \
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

helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.3.0 \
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
              name: oauth2-proxy # OAUTH2_PROXY_CLIENT_ID, _CLIENT_SECRET, _COOKIE_SECRET
        ports:
          - name: proxy
            containerPort: 4180
```

```bash
helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.3.0 \
  --namespace kweights --create-namespace -f proxy-values.yaml
```

The proxy must replace these headers on every request, so a client cannot send its own.
Check which header carries the user name that the cluster uses: oauth2-proxy sends the
provider's user ID in `X-Forwarded-User` and the user name in `X-Forwarded-Preferred-Username`.

The same settings work in the spec of a `KWeightsApp`.

### Development without sign-in

`auth.mode=none` gives every visitor the same user. The chart needs `auth.none.allow=true` for it.
Use it only on a cluster nobody else can reach.

### What the chart installs

- The web app: Deployment, Service, Route, a data volume, and roles to read the projects'
  connections and ask the API server what each user may do.
- The `KWeight` CustomResourceDefinition (`oc get kweights`). It stays when the chart is
  uninstalled, so the KWeights are not lost.
- The operator (`ghcr.io/kweights/kweights-operator`). It runs each import as a Job in the
  KWeight's project, with the kweights image as the importer. It creates a ServiceAccount, Role
  and RoleBinding `kweights-importer` in each project that runs an import.
- Roles: project editors and admins may create KWeights, viewers may read them.

The operator works in every namespace, also when `connections.namespaces` limits the web page.
On plain Kubernetes, set `operator.openshiftCA=false`.

Two values change this:

- `operator.enabled=false`: no operator and no CRD. The web app then downloads in its own pod,
  into S3 connections only. This was the default before v0.3.
- `operator.external=true`: only the web app, for an operator that was installed some other way.

### Your own registry

The chart pulls `ghcr.io/kweights/kweights` and `ghcr.io/kweights/kweights-operator` with the tag
of its own version (`0.3.0`). The `main` tag follows the main branch. For a disconnected cluster
or your own registry, build the images and push them there:

```bash
git clone https://github.com/kweights/kweights.git
cd kweights
podman build -t <registry>/kweights:0.3.0 -f Containerfile .
podman push <registry>/kweights:0.3.0
podman build -t <registry>/kweights-operator:0.3.0 operator/
podman push <registry>/kweights-operator:0.3.0
```

Then add `--set image.repository=<registry>/kweights` and
`--set operator.image.repository=<registry>/kweights-operator`.

## Open it

```bash
oc get kwapp -n kweights                                                  # OperatorHub
oc get route kweights -n kweights -o jsonpath='https://{.spec.host}{"\n"}'   # Helm
```

## Give people access

kweights asks the cluster what each user may do in each project.
Users with the `edit` role in a project may import into its connections and PVCs. Users with
the `admin` role may also delete models.
See [access and permissions](../administration/access.md).

## Upgrade and uninstall

**OperatorHub.** OLM upgrades the operator when a new version is in the channel (automatically
or after your approval, as set in the Subscription). The operator then updates each
`KWeightsApp` to its own version. To uninstall:

```bash
oc delete kweightsapp --all -n kweights    # removes the web app
oc delete kweights --all -A                # optional: removes the KWeights (and their finalizers)
csv=$(oc get subscription kweights -n kweights -o jsonpath='{.status.installedCSV}')
oc delete subscription kweights -n kweights
oc delete csv "$csv" -n kweights
```

OLM keeps the CRDs. To remove them too:
`oc delete crd kweights.kweights.github.io kweightsapps.kweights.github.io`.

**Helm.**

```bash
helm upgrade kweights oci://ghcr.io/kweights/charts/kweights --version <new version> -n kweights --reuse-values
helm uninstall kweights -n kweights
```

An upgrade from v0.2 turns the operator on, unless you set `operator.enabled=false` before.
Imports that the web app ran itself stay on the Activity page.

In both ways, uninstalling keeps the models in the buckets and on the PVCs. It deletes the web
app's data volume. Helm keeps the KWeight CRD and the KWeights. To remove them too, run
`oc delete kweights --all -A` first, while the operator still runs to remove their finalizers.
Then, after the uninstall, run `oc delete crd kweights.kweights.github.io`.

## Next steps

- [Import your first model](first-import.md).
- Choose [where models are stored](../administration/storage.md): project connections, PVCs or
  one shared bucket.
- See every [Helm value](../reference/helm-values.md).
