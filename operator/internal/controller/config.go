// Package controller reconciles KWeights: it checks the target, runs the importer as a Job in
// the KWeight's namespace, and turns the Job and the importer's reports into a status.
package controller

import (
	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
)

// Config holds the operator's settings (command-line flags, set by the Helm chart).
type Config struct {
	// ImporterImage runs `python -m kweights.importer`.
	ImporterImage string
	// ImporterPullPolicy for the importer container.
	ImporterPullPolicy corev1.PullPolicy
	// HFEndpoint is the Hugging Face Hub URL or a mirror. Empty: huggingface.co.
	HFEndpoint string
	// StagingSize limits the staging volume of S3 imports, which holds the largest file.
	StagingSize resource.Quantity
	// StagingStorageClass, when set, gives S3 imports a generic ephemeral volume of
	// StagingSize from this storage class instead of an emptyDir on the node.
	StagingStorageClass string
	// OpenShiftCA creates ConfigMaps for OpenShift's trusted CA bundle and service CA in
	// each namespace that runs imports, and trusts them in the importer.
	OpenShiftCA bool
	// Resources of the importer container.
	Resources corev1.ResourceRequirements
	// BackoffLimit is how often a failed importer pod is retried (crashes, evictions).
	BackoffLimit int32
	// ProxyEnv is passed to every importer: the operator's own HTTP_PROXY, HTTPS_PROXY and
	// NO_PROXY (OLM sets them on clusters with a cluster-wide proxy; Helm from extraEnv).
	ProxyEnv []corev1.EnvVar
}

// ProxyVarNames are the environment variables that ProxyEnvFrom copies.
var ProxyVarNames = []string{"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"}

// ProxyEnvFrom returns the proxy variables that lookup finds, in a fixed order.
func ProxyEnvFrom(lookup func(string) (string, bool)) []corev1.EnvVar {
	var env []corev1.EnvVar
	for _, name := range ProxyVarNames {
		if v, ok := lookup(name); ok && v != "" {
			env = append(env, corev1.EnvVar{Name: name, Value: v})
		}
	}
	return env
}

// Names of objects the operator creates in each namespace that runs imports.
const (
	ImporterName      = "kweights-importer"
	TrustedCAName     = "kweights-trusted-ca"
	ServiceCAName     = "kweights-service-ca"
	Finalizer         = "kweights.github.io/cleanup"
	LabelKWeight      = "kweights.github.io/kweight"
	LabelAction       = "kweights.github.io/action"
	LabelManagedBy    = "app.kubernetes.io/managed-by"
	ManagedBy         = "kweights-operator"
	AnnotationCreator = "kweights.github.io/created-by"
	// AnnotationRetry: a new value starts a failed import again (the Job keeps the value it ran for).
	AnnotationRetry = "kweights.github.io/retry"

	// OpenShift AI dashboard annotations that mark a PVC as model storage.
	AnnotationModelName = "dashboard.opendatahub.io/model-name"
	AnnotationModelPath = "dashboard.opendatahub.io/model-path"
	// Which KWeight put the model on the PVC.
	AnnotationPVCKWeight = "kweights.github.io/kweight"

	// OpenShift AI connection annotations.
	AnnotationConnectionTypeRef = "opendatahub.io/connection-type-ref"
	AnnotationConnectionType    = "opendatahub.io/connection-type"
)
