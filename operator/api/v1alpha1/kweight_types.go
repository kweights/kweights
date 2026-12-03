package v1alpha1

import (
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
)

// KWeightSpec says which Hugging Face files to put where, in the KWeight's namespace.
//
// +kubebuilder:validation:XValidation:rule="self.source == oldSelf.source && self.target == oldSelf.target",message="source and target cannot change: create another KWeight"
type KWeightSpec struct {
	Source Source `json:"source"`
	Target Target `json:"target"`

	// Verify runs the completeness check after the copy.
	// +kubebuilder:default=true
	// +optional
	Verify *bool `json:"verify,omitempty"`

	// DeletionPolicy says what happens to the files when the KWeight is deleted.
	// +kubebuilder:default=Retain
	// +optional
	DeletionPolicy DeletionPolicy `json:"deletionPolicy,omitempty"`

	// Suspend stops a running import. Setting it back to false starts the import again,
	// also after a failure; files already copied are skipped.
	// +optional
	Suspend bool `json:"suspend,omitempty"`
}

// DeletionPolicy is Retain or Delete.
// +kubebuilder:validation:Enum=Retain;Delete
type DeletionPolicy string

const (
	DeletionPolicyRetain DeletionPolicy = "Retain"
	DeletionPolicyDelete DeletionPolicy = "Delete"
)

// Source is where the model comes from.
type Source struct {
	HuggingFace HuggingFaceSource `json:"huggingFace"`
}

// HuggingFaceSource is a model repository on the Hugging Face Hub (or a mirror).
type HuggingFaceSource struct {
	// Repo is the model id, for example Qwen/Qwen3-8B.
	// +kubebuilder:validation:Pattern=`^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$`
	Repo string `json:"repo"`

	// Revision is a branch, tag or commit. The commit that was imported is in the status.
	// +kubebuilder:default=main
	// +kubebuilder:validation:MaxLength=128
	// +optional
	Revision string `json:"revision,omitempty"`

	// Quantization picks one GGUF quantization, for example Q4_K_M. Only for GGUF repositories.
	// +kubebuilder:validation:Pattern=`^[A-Za-z0-9_]{1,32}$`
	// +optional
	Quantization string `json:"quantization,omitempty"`

	// Include lists glob patterns of files to import. Empty: the default selection
	// (one weight format, one GGUF quantization, the files the runtime needs).
	// +kubebuilder:validation:MaxItems=64
	// +optional
	Include []string `json:"include,omitempty"`

	// Exclude lists glob patterns of files to leave out.
	// +kubebuilder:validation:MaxItems=64
	// +optional
	Exclude []string `json:"exclude,omitempty"`

	// TokenSecretRef points to a Secret in this namespace with a Hugging Face token,
	// for gated or private models.
	// +optional
	TokenSecretRef *SecretKeyRef `json:"tokenSecretRef,omitempty"`
}

// SecretKeyRef is a key of a Secret in the KWeight's namespace.
type SecretKeyRef struct {
	// +kubebuilder:validation:MinLength=1
	Name string `json:"name"`
	// +kubebuilder:default=token
	// +optional
	Key string `json:"key,omitempty"`
}

// Target is where the files go: exactly one of s3 or pvc.
//
// +kubebuilder:validation:XValidation:rule="has(self.s3) != has(self.pvc)",message="set exactly one of s3 or pvc"
type Target struct {
	// +optional
	S3 *S3Target `json:"s3,omitempty"`
	// +optional
	PVC *PVCTarget `json:"pvc,omitempty"`
}

// S3Target is a folder in the bucket of an S3 connection (a Secret, as the OpenShift AI
// dashboard creates them) in the KWeight's namespace.
type S3Target struct {
	// Connection is the name of the connection Secret.
	// +kubebuilder:validation:MinLength=1
	// +kubebuilder:validation:MaxLength=253
	Connection string `json:"connection"`
	// Path is the folder in the bucket: up to 4 levels of lower-case letters, digits, '.', '_' or '-'.
	Path ModelPath `json:"path"`
}

// PVCTarget is a folder on a PersistentVolumeClaim in the KWeight's namespace.
// One PVC holds one model.
type PVCTarget struct {
	// +kubebuilder:validation:MinLength=1
	// +kubebuilder:validation:MaxLength=253
	ClaimName string `json:"claimName"`
	// Path is the folder on the volume.
	Path ModelPath `json:"path"`
	// MarkAsModelStorage sets the OpenShift AI dashboard annotations on the PVC when the
	// import is ready, so the dashboard offers it in Deploy model.
	// +kubebuilder:default=true
	// +optional
	MarkAsModelStorage *bool `json:"markAsModelStorage,omitempty"`
}

// ModelPath is a folder: up to 4 levels separated by '/', each lower-case letters, digits,
// '.', '_' or '-', starting with a letter or digit, at most 128 characters per level.
// +kubebuilder:validation:Pattern=`^[a-z0-9][a-z0-9._-]{0,127}(/[a-z0-9][a-z0-9._-]{0,127}){0,3}$`
type ModelPath string

// Phase is the overall state of a KWeight.
// +kubebuilder:validation:Enum=Pending;Downloading;Copying;Verifying;Ready;Failed;Suspended;Deleting
type Phase string

const (
	PhasePending     Phase = "Pending"
	PhaseDownloading Phase = "Downloading"
	PhaseCopying     Phase = "Copying"
	PhaseVerifying   Phase = "Verifying"
	PhaseReady       Phase = "Ready"
	PhaseFailed      Phase = "Failed"
	PhaseSuspended   Phase = "Suspended"
	PhaseDeleting    Phase = "Deleting"
)

// Condition types.
const (
	ConditionReady           = "Ready"
	ConditionTargetAvailable = "TargetAvailable"
	ConditionConflict        = "Conflict"
)

// Counts is done out of total.
type Counts struct {
	Total int64 `json:"total"`
	Done  int64 `json:"done"`
}

// CheckResult is the result of the completeness check.
type CheckResult struct {
	// Status is OK, WARN or FAIL.
	Status string `json:"status"`
	// +optional
	Issues []string `json:"issues,omitempty"`
}

// DeployHint is what to choose in the OpenShift AI dashboard's Deploy model dialog.
type DeployHint struct {
	// Connection is the S3 connection to choose.
	// +optional
	Connection string `json:"connection,omitempty"`
	// ClusterStorage is the PVC to choose.
	// +optional
	ClusterStorage string `json:"clusterStorage,omitempty"`
	// Path is the folder to enter.
	Path string `json:"path"`
}

// KWeightStatus is written by two parties with merge patches, on different fields:
// the importer (stage, message, resolvedRevision, format, quantization, files, bytes, check)
// and the operator (everything else).
type KWeightStatus struct {
	// +optional
	Phase Phase `json:"phase,omitempty"`
	// +optional
	ObservedGeneration int64 `json:"observedGeneration,omitempty"`

	// Stage is the importer's step: Resolving, Downloading, Copying, Verifying, Done, Failed, Stopped.
	// +optional
	Stage string `json:"stage,omitempty"`
	// +optional
	Message string `json:"message,omitempty"`
	// +optional
	ResolvedRevision string `json:"resolvedRevision,omitempty"`
	// +optional
	Format string `json:"format,omitempty"`
	// +optional
	Quantization string `json:"quantization,omitempty"`
	// +optional
	Files *Counts `json:"files,omitempty"`
	// +optional
	Bytes *Counts `json:"bytes,omitempty"`
	// +optional
	Check *CheckResult `json:"check,omitempty"`

	// Target summarises the target for kubectl get, for example s3:my-s3/qwen3-8b.
	// +optional
	Target string `json:"target,omitempty"`
	// Size is the total size, for kubectl get, for example 4.7Gi.
	// +optional
	Size string `json:"size,omitempty"`
	// StorageURI is the KServe storage URI of the model, for example s3://bucket/qwen3-8b.
	// +optional
	StorageURI string `json:"storageUri,omitempty"`
	// +optional
	Deploy *DeployHint `json:"deploy,omitempty"`
	// +optional
	JobName string `json:"jobName,omitempty"`
	// +optional
	StartTime *metav1.Time `json:"startTime,omitempty"`
	// +optional
	CompletionTime *metav1.Time `json:"completionTime,omitempty"`
	// +listType=map
	// +listMapKey=type
	// +optional
	Conditions []metav1.Condition `json:"conditions,omitempty"`
}

// KWeight is one model import: Hugging Face files, verified, at a place in this namespace.
//
// +kubebuilder:object:root=true
// +kubebuilder:subresource:status
// +kubebuilder:resource:shortName=kw,categories=kweights
// +kubebuilder:printcolumn:name="Repo",type=string,JSONPath=`.spec.source.huggingFace.repo`
// +kubebuilder:printcolumn:name="Target",type=string,JSONPath=`.status.target`
// +kubebuilder:printcolumn:name="Format",type=string,JSONPath=`.status.format`
// +kubebuilder:printcolumn:name="Size",type=string,JSONPath=`.status.size`
// +kubebuilder:printcolumn:name="Phase",type=string,JSONPath=`.status.phase`
// +kubebuilder:printcolumn:name="Age",type=date,JSONPath=`.metadata.creationTimestamp`
type KWeight struct {
	metav1.TypeMeta   `json:",inline"`
	metav1.ObjectMeta `json:"metadata,omitempty"`

	Spec   KWeightSpec   `json:"spec"`
	Status KWeightStatus `json:"status,omitempty"`
}

// KWeightList is a list of KWeights.
//
// +kubebuilder:object:root=true
type KWeightList struct {
	metav1.TypeMeta `json:",inline"`
	metav1.ListMeta `json:"metadata,omitempty"`
	Items           []KWeight `json:"items"`
}

func init() {
	SchemeBuilder.Register(&KWeight{}, &KWeightList{})
}
