# Sign-in

kweights does not decide who may do what. It asks the cluster (see [security.md](security.md)).
Sign-in only tells kweights the user name and groups. So these names must be the ones the
cluster's RoleBindings use.

Choose the mode at install time with `auth.mode`. The install commands are in
[installation.md](installation.md#install). The settings are in
[configuration.md](configuration.md#sign-in).

| Mode | Use it when |
| --- | --- |
| `openshift` | OpenShift. Users use the cluster's login page. The default. |
| `oidc` | Your cluster trusts an OpenID Connect provider, or you want one for kweights only. |
| `proxy` | A reverse proxy in front of kweights already signs users in. |
| `none` | Development on your own machine. Never on a shared cluster. |

## OpenShift (`openshift`)

An oauth-proxy sidecar sends users to the cluster's login page. It forwards the user's
OpenShift token. kweights reads the user name and groups with that token
(`user.openshift.io/v1/users/~`). The names always match the cluster.

Nothing to configure. To let only some users in, set `allowedGroups`, or
`auth.openshift.sar` for an extra access check at sign-in.

## OpenID Connect (`oidc`)

kweights is a confidential client. It uses the authorization code flow with PKCE. The redirect
URI is `https://<host>/auth/callback`.

Set the claims that hold the user name and the groups:

| Value | Default |
| --- | --- |
| `auth.oidc.usernameClaim` | `preferred_username` |
| `auth.oidc.groupsClaim` | `groups` (a list, or a comma or space separated string; `a.b` reads a nested claim) |
| `auth.oidc.usernamePrefix`, `auth.oidc.groupsPrefix` | empty |
| `auth.oidc.stripGroupSlash` | `true` (Keycloak sends `/team` for a group named `team`) |

The cluster must know the same names. Two common set-ups:

- **OpenShift signs in with the same provider.** OpenShift takes the user name from the
  `preferredUsername` claims of its identity provider (by default `preferred_username`). Use the
  same claim in kweights. OpenShift does not sync groups from an OpenID provider. Create the
  groups in OpenShift (`oc adm groups`), or sync them, with the same names.
- **Kubernetes with structured authentication or `--oidc-*` flags.** Use the same claims and the
  same prefixes as the API server, for example `oidc:`.

### Keycloak

1. Create a client `kweights`: client authentication on, standard flow on.
2. Valid redirect URI: `https://<host>/auth/callback`. Post logout redirect URI: `https://<host>/`.
3. Add a "Group Membership" mapper to the client's dedicated scope. Token claim name `groups`.
   Turn "Full group path" off, or keep `stripGroupSlash: true`.
4. Issuer: `https://<keycloak>/realms/<realm>`.

### Microsoft Entra ID

1. Register an application. Redirect URI (web): `https://<host>/auth/callback`. Create a client
   secret.
2. Issuer: `https://login.microsoftonline.com/<tenant-id>/v2.0`.
3. User name: `preferred_username` is the UPN (`alice@example.com`). Use the claim the
   cluster uses.
4. Groups: add a groups claim under "Token configuration". Entra ID sends group object IDs
   (GUIDs), not names. Use the IDs in RoleBindings and `allowedGroups`, or configure the claim to
   send names where Entra ID supports it.

### Google

1. Create an OAuth client (web application) with the redirect URI above.
2. Issuer: `https://accounts.google.com`. User name claim: `email`.
3. Google sends no groups claim. Grant project roles to users, not groups, and leave
   `allowedGroups` empty.

### Okta

1. Create an OIDC web application with the redirect URI above.
2. Issuer: your authorization server, for example `https://<org>.okta.com/oauth2/default`.
3. Add a `groups` claim to the ID token, with a filter for the groups that matter.

## Trusted reverse proxy (`proxy`)

The proxy signs users in and sends headers: `auth.proxy.userHeader` (user name) and
`auth.proxy.groupsHeader` (comma-separated groups). kweights trusts them. So the chart makes
sure only the proxy can reach kweights: the proxy runs in the pod, or a NetworkPolicy lets
only the proxy in (`auth.proxy.allowedFrom`).

With oauth2-proxy, the user name is in `X-Forwarded-Preferred-Username`; `X-Forwarded-User`
holds the provider's user ID. An example is in [installation.md](installation.md#trusted-reverse-proxy).

## Check the result

Sign in and open the user menu: it shows the user name and groups kweights sees. If a project
is missing, compare them with the RoleBindings:

```bash
oc get rolebindings -n <project> -o wide
oc auth can-i get secrets -n <project> --as <user> --as-group <group>
```
