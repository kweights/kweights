---
title: Install with Helm
description: Install kweights in its own namespace with the Helm chart, with OpenShift login, OpenID Connect or a trusted proxy.
sidebar:
  label: Installation
---

kweights installs with a Helm chart, in its own namespace.
The chart is published at `oci://ghcr.io/kweights/charts/kweights`; its source is `deploy/helm/kweights`
in the [main repository](https://github.com/kweights/kweights).

## Before you start

- OpenShift 4.14 or later with OpenShift AI (or Open Data Hub). Data science projects, their
  S3 connections and their cluster storage (PVCs) come from the OpenShift AI dashboard.
  kweights v0.2 was tested on OpenShift AI 3.5.3 with OpenShift 4.22.
- Helm 3 or Helm 4. CI tests the chart with Helm 3.22 and 4.3.
- Cluster admin rights for the install. The chart creates a ClusterRole and ClusterRoleBindings
  (or RoleBindings in the namespaces you list).
- A storage class for a `ReadWriteOnce` volume. Its size must hold the largest single file of
  each import that runs at the same time (default: 2 imports, 100 GiB).
- Egress to `huggingface.co` and its file hosts, or a Hub mirror (`imports.hfEndpoint`).

## Images

The chart pulls `ghcr.io/kweights/kweights` and `ghcr.io/kweights/kweights-operator` with the tag of
its own version (`0.2.0`). The `main` tag follows the main branch. For a disconnected cluster or
your own registry, build the images and push them there:

```bash
git clone https://github.com/kweights/kweights.git
cd kweights
podman build -t <registry>/kweights:0.2.0 -f Containerfile .
podman push <registry>/kweights:0.2.0
# Only for the operator (operator.enabled=true):
podman build -t <registry>/kweights-operator:0.2.0 operator/
podman push <registry>/kweights-operator:0.2.0
```

Then add `--set image.repository=<registry>/kweights` to the commands below, and
`--set operator.image.repository=<registry>/kweights-operator` with the operator.

## Pick a sign-in mode

The administrator picks one mode with the Helm value `auth.mode`.
In every mode, permissions come from Kubernetes RBAC.
[Authentication](../administration/authentication.md) explains each mode.

### OpenShift login (default)

Users sign in with the cluster's login page. An oauth-proxy sidecar runs in front of the app.

```bash
helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.2.0 \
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

helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.2.0 \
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
helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.2.0 \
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

kweights asks the cluster what each user may do in each project.
Users with the `edit` role in a project may import into its connections (and, with the
operator, its PVCs). Users with the `admin` role may also delete models.
See [access and permissions](../administration/access.md).

## The operator and PVC targets

The operator is off by default. Turn it on with one value, at install or later:

```bash
helm upgrade --install kweights oci://ghcr.io/kweights/charts/kweights --version 0.2.0 -n kweights --reuse-values \
  --set operator.enabled=true
```

This installs:

- the `KWeight` CustomResourceDefinition (`oc get kweights`). It stays when the chart is
  uninstalled, so the KWeights are not lost;
- the operator (`ghcr.io/kweights/kweights-operator`). It runs each import as a Job in the
  KWeight's project, with the kweights image as the importer;
- roles: project editors and admins may create KWeights, viewers may read them.

The web page then creates KWeights instead of downloading in its own pod
(`operator.webImports=true`). The Import page can then store a model on a PVC too. The web
app's service account may then also create and patch Secrets, for tokens typed in the page.

The operator works in every namespace, also when `connections.namespaces` limits the web page.
It creates a ServiceAccount, Role and RoleBinding `kweights-importer` in each project that
runs an import. On plain Kubernetes, set `operator.openshiftCA=false`.

The operator and PVC imports were tested on OpenShift AI 3.5. See
[the KWeight resource](../concepts/kweight-resource.md).

## Upgrade and uninstall

```bash
helm upgrade kweights oci://ghcr.io/kweights/charts/kweights --version <new version> -n kweights --reuse-values
helm uninstall kweights -n kweights
```

An upgrade restarts the pod. Running imports are marked "interrupted"; resume them on the
Activity page. Uninstall keeps the models in the buckets and on the PVCs. It deletes the data
volume with the job list.

Uninstall keeps the KWeight CRD and the KWeights. To remove them too, run
`oc delete kweights --all -A` before `helm uninstall`: the operator must still run to remove
their finalizers. Then, after the uninstall, run `oc delete crd kweights.kweights.github.io`.

## Next steps

- [Import your first model](first-import.md).
- Choose [where models are stored](../administration/storage.md): project connections, PVCs or
  one shared bucket.
- See every [Helm value](../reference/helm-values.md).
