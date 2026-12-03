---
title: Configuration
description: Every environment variable kweights reads, with defaults.
---

kweights reads all settings from environment variables when it starts. The Helm chart sets
them from its values. Unknown or invalid values stop the start with a clear message.

## Sign-in

| Variable         | Default                 | Meaning                                                                                                   |
| ---------------- | ----------------------- | --------------------------------------------------------------------------------------------------------- |
| `AUTH_MODE`      | `openshift`             | `openshift` (oauth-proxy sidecar), `oidc`, `proxy` or `none` (development only)                           |
| `ALLOWED_GROUPS` | empty                   | Comma-separated groups that may use kweights. Empty: every signed-in user                                 |
| `ADMIN_GROUPS`   | empty                   | Groups that see and manage every import job. With `CONNECTIONS_SOURCE=static` they may also delete models |
| `SESSION_SECRET` | random                  | Key that signs the session cookie. Required (32+ characters) with `AUTH_MODE=oidc`                        |
| `PUBLIC_URL`     | `http://localhost:8080` | External URL, used for the OIDC redirect and secure cookies                                               |

`ADMIN_GROUPS` does not give access to projects. Project access always comes from RBAC.

### `AUTH_MODE=oidc`

| Variable                 | Default                | Meaning                                                              |
| ------------------------ | ---------------------- | -------------------------------------------------------------------- |
| `OIDC_ISSUER`            | —                      | Issuer URL, e.g. `https://keycloak.example.com/realms/ai` (required) |
| `OIDC_CLIENT_ID`         | —                      | Client ID (required)                                                 |
| `OIDC_CLIENT_SECRET`     | —                      | Client secret (required; put it in a Secret)                         |
| `OIDC_SCOPES`            | `openid profile email` | Scopes to request                                                    |
| `OIDC_USERNAME_CLAIM`    | `preferred_username`   | Claim with the user name. Dots reach into nested claims              |
| `OIDC_GROUPS_CLAIM`      | `groups`               | Claim with the groups (list or space/comma-separated string)         |
| `OIDC_USERNAME_PREFIX`   | empty                  | Added before the user name, e.g. `oidc:`                             |
| `OIDC_GROUPS_PREFIX`     | empty                  | Added before each group                                              |
| `OIDC_STRIP_GROUP_SLASH` | `true`                 | Turn Keycloak full group paths (`/team`) into `team`                 |

The redirect URI to register at the provider is `<PUBLIC_URL>/auth/callback`.
User names and groups must match how the cluster names the same people in its RoleBindings.
If the cluster itself uses the provider with a claim prefix, set the same prefixes here.

### `AUTH_MODE=proxy` and `AUTH_MODE=openshift`

| Variable              | Default                    | Meaning                                                                                   |
| --------------------- | -------------------------- | ----------------------------------------------------------------------------------------- |
| `PROXY_USER_HEADER`   | `X-Forwarded-User`         | Header with the user name                                                                 |
| `PROXY_EMAIL_HEADER`  | `X-Forwarded-Email`        | Header with the e-mail address                                                            |
| `PROXY_GROUPS_HEADER` | `X-Forwarded-Groups`       | Header with comma-separated groups (`proxy` only)                                         |
| `PROXY_TOKEN_HEADER`  | `X-Forwarded-Access-Token` | Header with the user's OpenShift token (`openshift` only; used to read the user's groups) |
| `PROXY_LOGOUT_URL`    | `/oauth/sign_out`          | Where the Sign out link goes                                                              |

Only the proxy may reach kweights: bind it to `127.0.0.1` (`HOST`) in the same pod as the proxy.

### `AUTH_MODE=none`

| Variable     | Default           | Meaning                 |
| ------------ | ----------------- | ----------------------- |
| `DEV_USER`   | `developer`       | The fixed user          |
| `DEV_GROUPS` | `kweights-admins` | The fixed user's groups |

## Where models are stored

| Variable                          | Default                         | Meaning                                                                                                                                          |
| --------------------------------- | ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `CONNECTIONS_SOURCE`              | `kubernetes`                    | `kubernetes`: S3 connections of OpenShift AI projects. `static`: one bucket set below                                                            |
| `PROJECT_SELECTOR`                | `opendatahub.io/dashboard=true` | Label selector for data science projects                                                                                                         |
| `PROJECT_NAMESPACES`              | empty                           | Comma-separated namespaces. When set, only these projects are offered. Use it when the service account may read secrets in these namespaces only |
| `CONNECTION_TYPES`                | `s3`                            | Connection types treated as S3 (`opendatahub.io/connection-type-ref` annotation)                                                                 |
| `ACCESS_CACHE_SECONDS`            | `60`                            | How long RBAC answers are cached per user                                                                                                        |
| `KUBE_API`                        | in-cluster                      | Kubernetes API URL (set automatically inside a pod)                                                                                              |
| `KUBE_TOKEN_FILE`, `KUBE_CA_FILE` | service account files           | Token and CA for the Kubernetes API                                                                                                              |

With `CONNECTIONS_SOURCE=static`:

| Variable                                     | Default         | Meaning                                                                                |
| -------------------------------------------- | --------------- | -------------------------------------------------------------------------------------- |
| `S3_ENDPOINT`                                | —               | S3 endpoint URL. Falls back to `https://$BUCKET_HOST:$BUCKET_PORT` (ObjectBucketClaim) |
| `BUCKET_NAME` (or `AWS_S3_BUCKET`)           | —               | Bucket                                                                                 |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | —               | Keys (put them in a Secret)                                                            |
| `BUCKET_REGION` (or `AWS_DEFAULT_REGION`)    | `us-east-1`     | Region                                                                                 |
| `STATIC_CONNECTION_NAME`                     | `models`        | Connection name shown to users                                                         |
| `STATIC_CONNECTION_DISPLAY_NAME`             | `Models bucket` | Display name                                                                           |

## Imports

| Variable              | Default                  | Meaning                                                                                                                                                                      |
| --------------------- | ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `IMPORT_RUNNER`       | `local`                  | `local`: this app downloads and uploads. `kweights`: "Import" creates a KWeight, run by the operator as a Job in the project                                                 |
| `DATA_DIR`            | `/data`                  | Persistent volume: job database and staging area                                                                                                                             |
| `JOB_WORKERS`         | `2`                      | Imports that run at the same time                                                                                                                                            |
| `STAGING_HEADROOM_MB` | `512`                    | Space kept free on the staging volume                                                                                                                                        |
| `MAX_LISTED_OBJECTS`  | `100000`                 | Most objects listed per bucket on the Models page                                                                                                                            |
| `HF_ENDPOINT`         | `https://huggingface.co` | Hugging Face Hub URL, or a mirror                                                                                                                                            |
| `CA_BUNDLE`           | system CAs               | PEM files trusted for S3, the OIDC provider and the Hub, comma-separated (e.g. the cluster's trusted CA bundle and the service CA). Missing files are skipped with a warning |

The staging volume must hold the largest single file of each running import, not whole models.

## Server

| Variable              | Default     | Meaning                                                                                  |
| --------------------- | ----------- | ---------------------------------------------------------------------------------------- |
| `HOST`                | `0.0.0.0`   | Address to listen on (`127.0.0.1` behind a sidecar proxy)                                |
| `PORT`                | `8080`      | Port for the web page and API                                                            |
| `METRICS_PORT`        | `9090`      | Management port: `/metrics`, `/healthz` and `/readyz` on all addresses; `0` turns it off |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Proxies whose `X-Forwarded-*` headers are trusted for the client address                 |
| `LOG_FORMAT`          | `json`      | `json` or `text`                                                                         |
| `LOG_LEVEL`           | `INFO`      | `DEBUG`, `INFO`, `WARNING`, `ERROR`                                                      |
| `STATIC_DIR`          | built-in    | Folder with the built web page                                                           |

## Health checks and metrics

See [operations](../administration/operations.md#probes) and the
[metrics reference](metrics.md).
