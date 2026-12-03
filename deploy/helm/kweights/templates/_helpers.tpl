{{- define "kweights.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "kweights.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/* Name for cluster-scoped objects: unique per release namespace. */}}
{{- define "kweights.clusterName" -}}
{{- $fullname := include "kweights.fullname" . }}
{{- if eq $fullname .Release.Namespace }}
{{- $fullname }}
{{- else }}
{{- printf "%s-%s" $fullname .Release.Namespace | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{- define "kweights.selectorLabels" -}}
app.kubernetes.io/name: {{ include "kweights.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "kweights.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "kweights.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: kweights
{{- end }}

{{- define "kweights.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "kweights.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}

{{/* repository:tag, or repository@digest when a digest is set. Argument: dict with image and default tag. */}}
{{- define "kweights.imageRef" -}}
{{- if .image.digest }}
{{- printf "%s@%s" .image.repository .image.digest }}
{{- else }}
{{- printf "%s:%s" .image.repository (default .tag .image.tag) }}
{{- end }}
{{- end }}

{{/* The oauth-proxy sidecar runs in front of the app. */}}
{{- define "kweights.oauthProxy" -}}
{{- if eq .Values.auth.mode "openshift" }}true{{ end }}
{{- end }}

{{- define "kweights.proxySidecar" -}}
{{- if and (eq .Values.auth.mode "proxy") .Values.auth.proxy.sidecar.enabled }}true{{ end }}
{{- end }}

{{/* Something in the pod signs users in and forwards to 127.0.0.1:8080. */}}
{{- define "kweights.localOnly" -}}
{{- if or (include "kweights.oauthProxy" .) (include "kweights.proxySidecar" .) }}true{{ end }}
{{- end }}

{{/* The proxy runs outside the pod: no Route, NetworkPolicy limited to auth.proxy.allowedFrom. */}}
{{- define "kweights.externalProxy" -}}
{{- if and (eq .Values.auth.mode "proxy") (not .Values.auth.proxy.sidecar.enabled) }}true{{ end }}
{{- end }}

{{/* Port users reach through the Service: oauth-proxy, the proxy sidecar, or the app. */}}
{{- define "kweights.webPort" -}}
{{- if include "kweights.oauthProxy" . }}8443
{{- else if include "kweights.proxySidecar" . }}{{ .Values.auth.proxy.sidecar.port }}
{{- else }}8080
{{- end }}
{{- end }}

{{- define "kweights.webScheme" -}}
{{- if include "kweights.oauthProxy" . }}https
{{- else if include "kweights.proxySidecar" . }}{{ .Values.auth.proxy.sidecar.scheme }}
{{- else }}http
{{- end }}
{{- end }}

{{/* External URL without a trailing slash, or empty when it cannot be known. */}}
{{- define "kweights.publicUrl" -}}
{{- if .Values.publicUrl }}
{{- trimSuffix "/" .Values.publicUrl }}
{{- else if and .Values.route.enabled (not (include "kweights.externalProxy" .)) }}
{{- if .Values.route.host }}
{{- printf "https://%s" .Values.route.host }}
{{- else }}
{{- $ingress := lookup "config.openshift.io/v1" "Ingress" "" "cluster" }}
{{- if and $ingress $ingress.spec $ingress.spec.domain }}
{{- printf "https://%s-%s.%s" (include "kweights.fullname" .) .Release.Namespace $ingress.spec.domain }}
{{- end }}
{{- end }}
{{- else if and .Values.ingress.enabled .Values.ingress.host }}
{{- printf "%s://%s" (ternary "https" "http" (gt (len .Values.ingress.tls) 0)) .Values.ingress.host }}
{{- end }}
{{- end }}

{{/* PEM files for CA_BUNDLE, comma-separated. */}}
{{- define "kweights.caBundle" -}}
{{- $files := list }}
{{- if .Values.trustedCA.clusterBundle }}
{{- $files = append $files "/etc/kweights/ca/trusted/tls-ca-bundle.pem" }}
{{- else if or .Values.trustedCA.serviceCA .Values.trustedCA.configMap.name }}
{{- /* A CA_BUNDLE replaces the system CAs: keep them for the Hugging Face Hub. */}}
{{- $files = append $files "/etc/pki/tls/certs/ca-bundle.crt" }}
{{- end }}
{{- if .Values.trustedCA.serviceCA }}
{{- $files = append $files "/etc/kweights/ca/service/service-ca.crt" }}
{{- end }}
{{- if .Values.trustedCA.configMap.name }}
{{- $files = append $files (printf "/etc/kweights/ca/extra/%s" .Values.trustedCA.configMap.key) }}
{{- end }}
{{- join "," $files }}
{{- end }}

{{/* Stop with a clear message when the values do not make a working, safe install. */}}
{{- define "kweights.validate" -}}
{{- $mode := .Values.auth.mode }}
{{- if not (has $mode (list "openshift" "oidc" "proxy" "none")) }}
{{- fail (printf "auth.mode must be openshift, oidc, proxy or none, not %q" $mode) }}
{{- end }}
{{- if eq $mode "oidc" }}
{{- range $key := list "issuer" "clientId" "existingSecret" }}
{{- if not (get $.Values.auth.oidc $key) }}
{{- fail (printf "auth.oidc.%s is required with auth.mode=oidc" $key) }}
{{- end }}
{{- end }}
{{- if not (include "kweights.publicUrl" .) }}
{{- fail "auth.mode=oidc needs the external URL for the redirect: set publicUrl or route.host" }}
{{- end }}
{{- end }}
{{- if eq $mode "proxy" }}
{{- if .Values.auth.proxy.sidecar.enabled }}
{{- if not (and .Values.auth.proxy.sidecar.container.name .Values.auth.proxy.sidecar.container.image) }}
{{- fail "auth.proxy.sidecar.container must be a container with at least name and image" }}
{{- end }}
{{- else if not .Values.auth.proxy.allowedFrom }}
{{- fail "auth.mode=proxy trusts user headers, so only the proxy may reach kweights: set auth.proxy.sidecar.enabled=true with auth.proxy.sidecar.container, or list the proxy in auth.proxy.allowedFrom" }}
{{- else if not .Values.networkPolicy.enabled }}
{{- fail "auth.proxy.allowedFrom needs networkPolicy.enabled=true" }}
{{- end }}
{{- end }}
{{- if and (eq $mode "none") (not .Values.auth.none.allow) }}
{{- fail "auth.mode=none turns sign-in off: anyone who reaches the page acts as auth.none.user. Set auth.none.allow=true to install it anyway (development only)" }}
{{- end }}
{{- if not (has .Values.connections.source (list "kubernetes" "static")) }}
{{- fail (printf "connections.source must be kubernetes or static, not %q" .Values.connections.source) }}
{{- end }}
{{- if eq .Values.connections.source "static" }}
{{- $s := .Values.connections.static }}
{{- if not $s.objectBucketClaim }}
{{- if not (and $s.endpoint $s.bucket $s.existingSecret) }}
{{- fail "connections.source=static needs connections.static.objectBucketClaim, or endpoint, bucket and existingSecret" }}
{{- end }}
{{- end }}
{{- end }}
{{- if and .Values.route.enabled .Values.ingress.enabled }}
{{- fail "Enable route or ingress, not both" }}
{{- end }}
{{- end }}

{{/* The web page creates KWeights instead of running imports itself. */}}
{{- define "kweights.webImports" -}}
{{- if and .Values.operator.enabled .Values.operator.webImports (eq .Values.connections.source "kubernetes") }}true{{ end }}
{{- end }}

{{- define "kweights.operatorName" -}}
{{- printf "%s-operator" (include "kweights.fullname" .) | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/* Distinct from the web pods' labels, so the web Service and NetworkPolicy do not select it. */}}
{{- define "kweights.operatorSelectorLabels" -}}
app.kubernetes.io/name: kweights-operator
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "kweights.operatorLabels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "kweights.operatorSelectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: kweights
app.kubernetes.io/component: operator
{{- end }}
