<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-dark.svg">
    <img src="brand/logo.svg" alt="kweights" width="420">
  </picture>
</p>

<p align="center"><strong>Load Hugging Face models into Kubernetes and OpenShift AI, verified and ready to serve.</strong></p>

<p align="center">
  <a href="LICENSE"><img alt="Licence: Apache-2.0" src="https://img.shields.io/badge/licence-Apache--2.0-0E7C86"></a>
  <a href="https://github.com/kweights/kweights/actions/workflows/ci.yaml"><img alt="CI" src="https://github.com/kweights/kweights/actions/workflows/ci.yaml/badge.svg"></a>
  <a href="https://github.com/kweights/kweights/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/kweights/kweights?include_prereleases&color=0E7C86"></a>
  <a href="https://github.com/kweights/kweights/pkgs/container/kweights"><img alt="Container image" src="https://img.shields.io/badge/image-ghcr.io%2Fkweights%2Fkweights-14233C"></a>
</p>

> **Status: first release, [v0.2.0](https://github.com/kweights/kweights/releases/tag/v0.2.0).** The web
> app, the `KWeight` operator, S3 and PVC targets were tested on OpenShift AI 3.5. Early software:
> settings and the `v1alpha1` API may still change.

## Why

Getting a model from Hugging Face into OpenShift AI usually means: download it on a laptop or in a
notebook, upload it to S3, and hope that every shard arrived. Large models take hours, downloads
break, and a missing file only shows up when the model server fails to start.

kweights is a small web service that runs in the cluster. Users pick a model, kweights
downloads it in the background into one of their project's S3 connections or PVCs, checks that it
is complete, and shows what to choose in **Deploy model**. Who may import where is decided by the
cluster's own RBAC.

<p align="center">
  <img src="docs/images/kweights-demo.gif" alt="kweights web app: look up a GGUF model, one quantization ticked, import, verified, deploy settings" width="800">
  <br><sub>A real import on OpenShift AI 3.5: one GGUF quantization of Qwen3-0.6B into a project's S3 connection
  (the download is sped up).</sub>
</p>

## Background

kweights started as a tool for my own lab. Getting a model from Hugging Face into OpenShift AI by
hand took a workbench, a script and a lot of checking. Then I saw the same problem at customers.
Most of them serve models from S3, not from OCI images, and they move weights between laptops,
notebooks and buckets. kweights does those steps inside the cluster, for every project, with the
cluster's own permissions.

## How it works

```mermaid
flowchart LR
    HF["Hugging Face<br/>model repository"] -->|"pick files<br/>(token for gated models)"| ML["kweights<br/>download · upload · verify"]
    ML -->|"model folder +<br/>.kweights.json"| S3[("S3 connection or PVC<br/>in your project")]
    S3 -->|"connection or PVC + path"| DEP["OpenShift AI<br/>Deploy model"]
```

1. **Select.** Paste a Hugging Face URL or repository id. kweights reads the model card and ticks
   the files a model server needs.
2. **Download and verify.** A background job downloads each file, writes it to the S3 connection or
   PVC, compares sizes and checks the model folder.
3. **Deploy.** kweights shows the connection (or PVC) and the folder path to choose in OpenShift AI's
   **Deploy model** form.

### From the command line

With the operator (on by default), every import is a `KWeight` resource. The web app
creates them; you can also apply them with `oc` or `kubectl`, or from GitOps:

```yaml
apiVersion: kweights.github.io/v1alpha1
kind: KWeight
metadata:
  name: qwen3
spec:
  source:
    huggingFace:
      repo: Qwen/Qwen3-0.6B
  target:
    s3:                     # or: pvc: {claimName: models, path: qwen3-0.6b}
      connection: my-s3
      path: qwen3-0.6b
```

The operator runs the import as a Job in the project. `oc get kweights` shows the phase, and the
status holds the storage URI, the check result and the values for **Deploy model**.

<p align="center">
  <img src="docs/images/kweights-cli-s3.gif" alt="oc apply a KWeight, watch it download, then Ready with the deploy values" width="800">
</p>

## Features

- **Uses your OpenShift AI connections.** Lists the S3 connections of the data science projects you
  can edit, the same ones the OpenShift AI dashboard shows. Or one bucket set by the administrator.
- **Per-project permissions from Kubernetes RBAC.** Import needs edit rights in the project; deleting
  a model needs project admin rights. Checked with `SubjectAccessReview`, whatever the sign-in method.
- **Pluggable sign-in, chosen at install:** OpenShift login (oauth-proxy), any OpenID Connect provider
  (Keycloak, Microsoft Entra ID, Google, Okta, …), or a trusted reverse proxy.
- **Background imports that survive.** Jobs keep running when the browser is closed. Downloads resume
  after network errors. After a pod restart, stopped jobs can be resumed. Files already in the bucket
  with the right size are skipped.
- **Smart file selection.** Prefers `.safetensors` over duplicate `.bin` files and skips `original/`,
  ONNX, TensorFlow and Flax files. For GGUF repositories it ticks one quantization (Q4_K_M first)
  plus helper files such as `mmproj-*`. Every file can still be ticked by hand.
- **Completeness checks.** `config.json` readable, weight files present and not empty, every shard
  in the index present, safetensors files exactly as long as their header says, GGUF magic bytes and
  split parts, tokenizer files.
- **Provenance.** Each folder gets `.kweights.json`: repository, revision, who imported it and when.
- **Deploy hint.** The connection and path to enter in **Deploy model**.
- **Small staging volume.** Only the file being transferred is stored locally, not the whole model.
- **Gated and private models.** Hugging Face tokens are held in memory only, or (with the operator) in a
  Secret in the project that is deleted with the import.
- **Operations.** Prometheus metrics on a separate port, health and readiness probes, JSON logs.

## Quick start

Install from OperatorHub (OpenShift), or with the Helm chart. Both give the web app and the
`KWeight` operator. [The installation guide](docs/getting-started/installation.md) has all options.

**OperatorHub:** search for **kweights** in the console and install it into the namespace
`kweights`. Then create the web app:

```bash
oc apply -f - <<'EOF'
apiVersion: kweights.github.io/v1alpha1
kind: KWeightsApp
metadata:
  name: kweights
  namespace: kweights
spec: {}
EOF
oc get kwapp -n kweights   # PHASE Ready, and the URL
```

**Helm:** the chart and the images are on ghcr.io.

**OpenShift login** (default; users sign in with the cluster's own login page):

```bash
helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.3.0 \
  --namespace kweights --create-namespace \
  --set auth.mode=openshift \
  --set adminGroups='{ai-platform-admins}'
```

**OpenID Connect** (Keycloak, Entra ID, Google, Okta, …):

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
  --set auth.oidc.existingSecret=kweights-oidc
```

The user names and groups from the provider must match the names the cluster uses in its
RoleBindings. Claim names and prefixes are configurable.

**Trusted reverse proxy** (oauth2-proxy, an API gateway): kweights trusts the proxy's
headers, so only the proxy may reach it. Run the proxy as a sidecar, or name it in
`auth.proxy.allowedFrom`. The chart refuses an install that does neither.

```bash
helm install kweights oci://ghcr.io/kweights/charts/kweights --version 0.3.0 \
  --namespace kweights --create-namespace \
  -f proxy-values.yaml   # auth.mode=proxy, auth.proxy.userHeader, auth.proxy.groupsHeader, sidecar
```

[The installation guide](docs/getting-started/installation.md) has a complete `proxy-values.yaml`, the values
table, and options: limit to some namespaces, one shared bucket, certificates, metrics.

Then open the route: `oc get route kweights -n kweights`.

## Configuration

Every setting is an environment variable that the Helm chart sets from its values.
See [the configuration reference](docs/reference/configuration.md).

## Documentation

The documentation is in [docs/](docs/README.md) and on the website,
[kweights.github.io/docs](https://kweights.github.io/docs/), which is built from the same files.

| Page | What |
| --- | --- |
| [Installation](docs/getting-started/installation.md) | Install with Helm, upgrade, uninstall |
| [First import](docs/getting-started/first-import.md) | Import a model and deploy it |
| [User guides](docs/user-guides/import.md) | Import, Models, Activity, Deploy model |
| [Administration](docs/administration/authentication.md) | Sign-in, access, storage, operations |
| [Concepts](docs/concepts/architecture.md) | Architecture, security, the `KWeight` resource |
| [Reference](docs/reference/configuration.md) | Settings, Helm values, metrics |
| [development.md](docs/development.md) | Build, run and test locally |
| [design/kweight-crd.md](docs/design/kweight-crd.md) | The `KWeight` resource and the operator |
| [CHANGELOG.md](CHANGELOG.md) | Changes per release |

## Security model

- **No stored credentials.** S3 keys stay in the connection Secrets. kweights reads them when a job
  runs and never sends them to the browser. Import jobs store the project, connection name and user,
  not keys.
- **Hugging Face tokens** are kept in memory for the duration of a job and are never saved.
- **RBAC decides access.** The service account asks the API server (`SubjectAccessReview`) whether
  the signed-in user may `get secrets` (import) or `create rolebindings` (delete) in the project.
  Access is checked again when a queued job starts.
- **Least privilege.** The service account lists namespaces, reads Secrets and creates
  SubjectAccessReviews. Nothing else.
- **Jobs are private.** Users see their own import jobs. Members of `ADMIN_GROUPS` see all jobs.
- **Web hardening.** Content Security Policy, CSRF header on every write, no cross-origin requests.

Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## Roadmap

- First release (v0.2.0): published images and chart *(released 4 Dec 2026)*
- `KWeight` resource and operator (`oc get kweights`): each import runs as a Job in its project,
  into an S3 connection or a PVC *(done in v0.2, tested on OpenShift AI 3.5)*
- v0.3: the operator on OperatorHub (community catalog); it installs the web app from a
  `KWeightsApp`. The operator is on by default in the chart.
- Register imported models in the OpenShift AI **Model Registry** (its own tools can then package them as an OCI ModelCar)

## Related projects

kweights is one of several ways to get models into OpenShift AI. Pick the one that fits.

- **[ODH Tools & Extensions Companion (odh-tec)](https://github.com/rh-aiservices-bu/odh-tec)**, by Red Hat's
  AI Services team. A personal workbench tool: an S3 and PVC browser, Hugging Face import to S3 or PVC
  with streaming, and a VRAM estimator. kweights is a shared cluster service instead: per-project
  RBAC on OpenShift AI connections, sign-in, background jobs that survive restarts, file selection and
  completeness checks. The two work well side by side.
- **OpenShift AI model catalog** (OpenShift AI 3.3 and later). Deploys public, non-gated Hugging Face
  models directly, as OCI images (ModelCar), when the cluster has internet access. kweights covers
  gated and private models, clusters with slow or restricted internet (download once into in-cluster
  S3), GGUF models for llama.cpp, and checks before deploy.
- **KServe `hf://` storage URI.** Pulls the model from Hugging Face every time the model server starts.
  Simple, but each start depends on Hugging Face being reachable.
- **Command-line tools** such as `hf download` plus `aws s3 sync`, or mirror scripts. Fine for one
  person; no permissions, checks or history.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the development set-up,
tests and style. Please open an issue before a large change.

## Licence

Apache License 2.0. See [LICENSE](LICENSE).

---

<sub>OpenShift and Red Hat are trademarks of Red Hat, Inc. This project is not affiliated with or endorsed by Red Hat.</sub>
