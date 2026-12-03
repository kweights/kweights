---
title: Access and permissions
description: How kweights uses Kubernetes RBAC and SubjectAccessReview to decide who may import and delete.
---

kweights has no permission system of its own. It asks the Kubernetes API server.

## Two questions per project

For each project, the kweights service account sends a `SubjectAccessReview` with the signed-in
user's name and groups:

| kweights asks                                                                        | If yes, the user may                                         |
| ------------------------------------------------------------------------------------ | ------------------------------------------------------------ |
| May the user `get` `secrets` in the namespace?                                       | See the project and its S3 connections, import, check models |
| May the user `create` `rolebindings` (`rbac.authorization.k8s.io`) in the namespace? | Also delete models                                           |

With the operator (the default since v0.3), an import is a KWeight. kweights then also asks:
may the user `create` `kweights` in the namespace? The chart (or the operator from OperatorHub) adds that right to the `edit` and
`admin` roles, and read access to `view`. This covers imports into S3 connections and PVCs.

In OpenShift AI terms: the `edit` role may import, the `admin` role may also delete.
Users need no new roles. To let someone import into a project, give them `edit` in that project,
as you would for the dashboard.

```bash
oc adm policy add-role-to-user edit alice -n team-llm
```

Answers are cached per user for `ACCESS_CACHE_SECONDS` (60 by default).
When a queued job starts, kweights asks again whether its owner may still import.

## Admin groups

Members of `adminGroups` see and manage every user's import jobs on the Activity page.
They get **no** extra access to projects: project access always comes from RBAC.

```bash
helm upgrade kweights oci://ghcr.io/kweights/charts/kweights --version 0.3.0 -n kweights --reuse-values \
  --set adminGroups='{ai-platform-admins}'
```

## Who may sign in at all

`allowedGroups` limits sign-in to members of these groups. Empty: everybody who can sign in.

## One shared bucket

With `connections.source=static` there are no projects. Every signed-in user may import.
Members of `adminGroups` may delete models.

## Jobs are private

Users see their own import jobs. Other users' jobs answer "not found".
Members of `adminGroups` see all jobs.

## What the service account may do

| Resource               | Verbs         | Why                                                 |
| ---------------------- | ------------- | --------------------------------------------------- |
| `namespaces`           | `list`, `get` | Find data science projects                          |
| `secrets`              | `get`, `list` | Read S3 connections when the user may read them too |
| `subjectaccessreviews` | `create`      | Ask what the user may do                            |

With the operator, the web app may also manage KWeights, create and patch Secrets (tokens
typed in the page), and list PVCs. The operator's own rights are listed in
[security](../concepts/security.md).

By default the Secret permissions are cluster-wide. To limit them, list the namespaces:

```bash
--set-json 'connections.namespaces=["team-a","team-b"]'
```

The chart then creates RoleBindings in these namespaces only, and kweights offers only these
projects.
