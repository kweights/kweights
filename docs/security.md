# Security

This page describes what kweights may do, and why. To report a vulnerability, see
[SECURITY.md](../SECURITY.md).

## Who may do what

kweights uses Kubernetes RBAC for every decision, whatever the sign-in. Its service account
asks the API server (SubjectAccessReview) about the signed-in user and groups:

| Question | Grants in kweights |
| --- | --- |
| may `get secrets` in the project? | see its S3 connections, browse them, import (the `edit` role) |
| may `create rolebindings` in the project? | delete models (the `admin` role) |
| may `create kweights` in the project? | import, when the operator runs imports |

- A user sees only projects where the first answer is yes. Answers are cached per user for
  `ACCESS_CACHE_SECONDS` (60 by default).
- `adminGroups` see and manage every import job. They get no access to projects.
- `allowedGroups` limits who may use kweights at all.
- With one shared bucket (`connections.source=static`) there are no projects: every allowed
  user may import, and `adminGroups` may delete.

The rule for imports is "may read the project's Secrets". A user with that right can already
read the S3 keys. So kweights never gives a user access to a bucket they could not reach
themselves.

## What the service accounts may do

Web app (`deploy/helm/kweights/templates/rbac.yaml`):

- `namespaces`: get, list. `subjectaccessreviews`: create.
- `secrets`: get, list, cluster-wide, or only in `connections.namespaces`.
- With the operator: `kweights` get, list, watch, create, patch, delete; `secrets` create and
  patch (a token typed in the page); `persistentvolumeclaims` get, list.

Operator (`operator/config/rbac/role.yaml`, generated from the code):

- `kweights`, `kweights/status`, `kweights/finalizers`; `jobs`: create, delete, watch.
- `secrets`, `persistentvolumeclaims`, `pods`: read; PVCs also patch (dashboard annotations).
- `serviceaccounts`, `configmaps`, `roles`, `rolebindings`: create. In each project that runs an
  import, it creates `kweights-importer`, which may only get and patch `kweights/status`.

Importer Jobs run with the `restricted` security context: non-root, read-only root file system,
no capabilities, seccomp `RuntimeDefault`.

### KWeights and Secrets

A KWeight's Job reads the connection Secret and the token Secret that the KWeight names. The
chart gives `create kweights` to the `edit` and `admin` roles, which can read those Secrets
anyway. Do not give `create kweights` to someone who may not read the project's Secrets.

## Secrets and tokens

- S3 keys stay in the connection Secrets. The web app reads them when it opens a bucket. Import
  Jobs get them with `envFrom` in the same project.
- Hugging Face tokens: with the web app runner, they live in memory for one job and are never
  written to disk. With the operator, a token typed in the page goes into a Secret
  `<kweight>-hf-token` in the project, owned by the KWeight; deleting the KWeight deletes it.
  Tokens are never logged and never returned by the API.
- OIDC: the session cookie is signed with `SESSION_SECRET` and holds only the user name,
  display name, e-mail and groups.

## Web protections

- Writes need the header `X-Kweights: 1`. A browser cannot send it cross-site without a CORS
  pre-flight, which kweights never allows. This blocks cross-site request forgery.
- Content-Security-Policy, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and HSTS
  when the public URL is HTTPS.
- Model cards from Hugging Face are rendered to HTML on the server and cleaned with nh3. Only
  safe tags and attributes remain.
- File paths from Hugging Face and folder names from users are checked. No `..`, no absolute
  paths, up to 4 folder levels.
- With a sign-in proxy in the pod, the app listens on `127.0.0.1` only. NetworkPolicies limit
  who may reach the web and metrics ports.

## Supply chain

- Base images and GitHub Actions are pinned by digest or commit.
- Dependencies are pinned. New versions must be at least two weeks old.
- Every commit is signed off (DCO).
