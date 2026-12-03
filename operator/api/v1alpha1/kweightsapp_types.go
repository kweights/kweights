package v1alpha1

import (
	apiextensionsv1 "k8s.io/apiextensions-apiserver/pkg/apis/apiextensions/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
)

// AppPhase is the state of a KWeightsApp.
type AppPhase string

// Phases of a KWeightsApp.
const (
	AppPhaseInstalling AppPhase = "Installing"
	AppPhaseReady      AppPhase = "Ready"
	AppPhaseFailed     AppPhase = "Failed"
	AppPhaseDeleting   AppPhase = "Deleting"
)

// KWeightsAppStatus reports the installed web app.
type KWeightsAppStatus struct {
	// ObservedGeneration is the spec generation that was last installed.
	// +optional
	ObservedGeneration int64 `json:"observedGeneration,omitempty"`
	// Phase is Installing, Ready, Failed or Deleting.
	// +optional
	Phase AppPhase `json:"phase,omitempty"`
	// URL of the web app, when it has a Route or an Ingress.
	// +optional
	URL string `json:"url,omitempty"`
	// Version of kweights that is installed.
	// +optional
	Version string `json:"version,omitempty"`
	// Message explains the phase, for example the error of an invalid setting.
	// +optional
	Message string `json:"message,omitempty"`
	// Conditions: Ready.
	// +optional
	// +listType=map
	// +listMapKey=type
	Conditions []metav1.Condition `json:"conditions,omitempty"`
}

// KWeightsApp installs the kweights web app in its namespace. The spec takes the values of
// the kweights Helm chart (deploy/helm/kweights/values.yaml), for example auth, adminGroups,
// connections and route. The operator renders the chart it carries, of its own version, with
// these values and keeps the result in place. operator.* values are set by the operator.
//
// +kubebuilder:object:root=true
// +kubebuilder:subresource:status
// +kubebuilder:resource:shortName=kwapp,categories=kweights
// +kubebuilder:printcolumn:name="Phase",type=string,JSONPath=`.status.phase`
// +kubebuilder:printcolumn:name="Version",type=string,JSONPath=`.status.version`
// +kubebuilder:printcolumn:name="URL",type=string,JSONPath=`.status.url`
// +kubebuilder:printcolumn:name="Age",type=date,JSONPath=`.metadata.creationTimestamp`
type KWeightsApp struct {
	metav1.TypeMeta   `json:",inline"`
	metav1.ObjectMeta `json:"metadata,omitempty"`

	// Spec holds Helm values of the kweights chart. An empty spec installs the defaults:
	// OpenShift login, the S3 connections and PVCs of all data science projects.
	// +kubebuilder:pruning:PreserveUnknownFields
	// +kubebuilder:validation:Type=object
	// +optional
	Spec *apiextensionsv1.JSON `json:"spec,omitempty"`
	// +optional
	Status KWeightsAppStatus `json:"status,omitempty"`
}

// KWeightsAppList is a list of KWeightsApps.
//
// +kubebuilder:object:root=true
type KWeightsAppList struct {
	metav1.TypeMeta `json:",inline"`
	metav1.ListMeta `json:"metadata,omitempty"`
	Items           []KWeightsApp `json:"items"`
}

func init() {
	SchemeBuilder.Register(&KWeightsApp{}, &KWeightsAppList{})
}
