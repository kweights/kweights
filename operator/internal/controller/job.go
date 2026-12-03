package controller

import (
	"crypto/sha256"
	"encoding/hex"
	"strings"

	batchv1 "k8s.io/api/batch/v1"
	corev1 "k8s.io/api/core/v1"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/utils/ptr"

	kwv1 "github.com/kweights/kweights/operator/api/v1alpha1"
)

// Importer exit codes (backend/kweights/importer.py).
const (
	exitFailed      = 1
	exitCheckFailed = 2
)

const (
	actionImport = "import"
	actionDelete = "delete"

	stagingMount = "/staging"
	targetMount  = "/target"
	caMount      = "/etc/kweights/ca"
	// The system CAs come first: CA_BUNDLE replaces the defaults, and the Hub needs them.
	systemCABundle = "/etc/pki/tls/certs/ca-bundle.crt"
)

// jobName is <kweight>-<action>, shortened with a hash when needed (Job names become pod labels).
func jobName(kw *kwv1.KWeight, action string) string {
	name := kw.Name + "-" + action
	if len(name) <= 63 {
		return name
	}
	sum := sha256.Sum256([]byte(kw.Name))
	return strings.TrimRight(kw.Name[:63-len(action)-10], "-.") + "-" + hex.EncodeToString(sum[:])[:8] + "-" + action
}

func boolString(b bool) string {
	if b {
		return "true"
	}
	return "false"
}

// importerEnv is the importer's environment (the contract is in docs/design/kweight-crd.md).
func (r *KWeightReconciler) importerEnv(kw *kwv1.KWeight, action string) []corev1.EnvVar {
	hfs := kw.Spec.Source.HuggingFace
	revision := hfs.Revision
	if revision == "" {
		revision = "main"
	}
	env := []corev1.EnvVar{
		{Name: "KWEIGHTS_ACTION", Value: action},
		{Name: "KWEIGHT_NAMESPACE", Value: kw.Namespace},
		{Name: "KWEIGHT_NAME", Value: kw.Name},
		{Name: "KWEIGHT_CREATED_BY", Value: kw.Annotations[AnnotationCreator]},
		{Name: "HF_REPO", Value: hfs.Repo},
		{Name: "HF_REVISION", Value: revision},
		{Name: "HF_QUANTIZATION", Value: hfs.Quantization},
		{Name: "HF_INCLUDE", Value: strings.Join(hfs.Include, ",")},
		{Name: "HF_EXCLUDE", Value: strings.Join(hfs.Exclude, ",")},
		{Name: "VERIFY", Value: boolString(kw.Spec.Verify == nil || *kw.Spec.Verify)},
		{Name: "LOG_FORMAT", Value: "json"},
	}
	if r.Config.HFEndpoint != "" {
		env = append(env, corev1.EnvVar{Name: "HF_ENDPOINT", Value: r.Config.HFEndpoint})
	}
	if ref := hfs.TokenSecretRef; ref != nil && action == actionImport {
		key := ref.Key
		if key == "" {
			key = "token"
		}
		env = append(env, corev1.EnvVar{Name: "HF_TOKEN", ValueFrom: &corev1.EnvVarSource{
			SecretKeyRef: &corev1.SecretKeySelector{
				LocalObjectReference: corev1.LocalObjectReference{Name: ref.Name}, Key: key}}})
	}
	if t := kw.Spec.Target.S3; t != nil {
		env = append(env,
			corev1.EnvVar{Name: "TARGET_TYPE", Value: "s3"},
			corev1.EnvVar{Name: "TARGET_PATH", Value: string(t.Path)},
			corev1.EnvVar{Name: "STAGING_DIR", Value: stagingMount})
	} else if t := kw.Spec.Target.PVC; t != nil {
		env = append(env,
			corev1.EnvVar{Name: "TARGET_TYPE", Value: "pvc"},
			corev1.EnvVar{Name: "TARGET_PATH", Value: string(t.Path)},
			corev1.EnvVar{Name: "TARGET_ROOT", Value: targetMount})
	}
	env = append(env, r.Config.ProxyEnv...)
	if r.Config.OpenShiftCA {
		env = append(env, corev1.EnvVar{Name: "CA_BUNDLE", Value: strings.Join([]string{
			systemCABundle, caMount + "/trusted/ca-bundle.crt", caMount + "/service/service-ca.crt"}, ",")})
	}
	return env
}

// buildJob is the Job that imports (or deletes) the KWeight's files.
func (r *KWeightReconciler) buildJob(kw *kwv1.KWeight, action string) *batchv1.Job {
	labels := map[string]string{LabelKWeight: kw.Name, LabelAction: action, LabelManagedBy: ManagedBy}
	container := corev1.Container{
		Name:                     "importer",
		Image:                    r.Config.ImporterImage,
		ImagePullPolicy:          r.Config.ImporterPullPolicy,
		Command:                  []string{"python", "-m", "kweights.importer"},
		Env:                      r.importerEnv(kw, action),
		Resources:                r.Config.Resources,
		TerminationMessagePolicy: corev1.TerminationMessageFallbackToLogsOnError,
		SecurityContext: &corev1.SecurityContext{
			AllowPrivilegeEscalation: ptr.To(false),
			ReadOnlyRootFilesystem:   ptr.To(true),
			RunAsNonRoot:             ptr.To(true),
			Capabilities:             &corev1.Capabilities{Drop: []corev1.Capability{"ALL"}},
		},
		VolumeMounts: []corev1.VolumeMount{{Name: "tmp", MountPath: "/tmp"}},
	}
	volumes := []corev1.Volume{{Name: "tmp", VolumeSource: corev1.VolumeSource{EmptyDir: &corev1.EmptyDirVolumeSource{}}}}

	if t := kw.Spec.Target.S3; t != nil {
		// The connection Secret's keys are named as the importer expects (AWS_*).
		container.EnvFrom = []corev1.EnvFromSource{{SecretRef: &corev1.SecretEnvSource{
			LocalObjectReference: corev1.LocalObjectReference{Name: t.Connection}}}}
		if action == actionImport {
			container.VolumeMounts = append(container.VolumeMounts, corev1.VolumeMount{Name: "staging", MountPath: stagingMount})
			volumes = append(volumes, r.stagingVolume(labels))
		}
	} else if t := kw.Spec.Target.PVC; t != nil {
		container.VolumeMounts = append(container.VolumeMounts, corev1.VolumeMount{Name: "target", MountPath: targetMount})
		volumes = append(volumes, corev1.Volume{Name: "target", VolumeSource: corev1.VolumeSource{
			PersistentVolumeClaim: &corev1.PersistentVolumeClaimVolumeSource{ClaimName: t.ClaimName}}})
	}
	if r.Config.OpenShiftCA {
		for _, ca := range []struct{ name, dir, key string }{
			{TrustedCAName, "trusted", "ca-bundle.crt"}, {ServiceCAName, "service", "service-ca.crt"}} {
			volumes = append(volumes, corev1.Volume{Name: ca.dir + "-ca", VolumeSource: corev1.VolumeSource{
				ConfigMap: &corev1.ConfigMapVolumeSource{
					LocalObjectReference: corev1.LocalObjectReference{Name: ca.name},
					Items:                []corev1.KeyToPath{{Key: ca.key, Path: ca.key}},
					Optional:             ptr.To(true)}}})
			container.VolumeMounts = append(container.VolumeMounts, corev1.VolumeMount{
				Name: ca.dir + "-ca", MountPath: caMount + "/" + ca.dir, ReadOnly: true})
		}
	}

	return &batchv1.Job{
		ObjectMeta: metav1.ObjectMeta{Name: jobName(kw, action), Namespace: kw.Namespace, Labels: labels},
		Spec: batchv1.JobSpec{
			BackoffLimit: ptr.To(r.Config.BackoffLimit),
			// A clear failure (bad settings, access denied, model incomplete) is not retried.
			PodFailurePolicy: &batchv1.PodFailurePolicy{Rules: []batchv1.PodFailurePolicyRule{{
				Action: batchv1.PodFailurePolicyActionFailJob,
				OnExitCodes: &batchv1.PodFailurePolicyOnExitCodesRequirement{
					ContainerName: ptr.To("importer"),
					Operator:      batchv1.PodFailurePolicyOnExitCodesOpIn,
					Values:        []int32{exitFailed, exitCheckFailed}},
			}}},
			Template: corev1.PodTemplateSpec{
				ObjectMeta: metav1.ObjectMeta{Labels: labels},
				Spec: corev1.PodSpec{
					RestartPolicy:      corev1.RestartPolicyNever,
					ServiceAccountName: ImporterName,
					EnableServiceLinks: ptr.To(false),
					SecurityContext: &corev1.PodSecurityContext{
						RunAsNonRoot:   ptr.To(true),
						SeccompProfile: &corev1.SeccompProfile{Type: corev1.SeccompProfileTypeRuntimeDefault},
					},
					Containers: []corev1.Container{container},
					Volumes:    volumes,
				},
			},
		},
	}
}

// stagingVolume holds the file being copied to S3: an emptyDir, or an ephemeral PVC.
func (r *KWeightReconciler) stagingVolume(labels map[string]string) corev1.Volume {
	if r.Config.StagingStorageClass == "" {
		ed := &corev1.EmptyDirVolumeSource{}
		if !r.Config.StagingSize.IsZero() {
			ed.SizeLimit = ptr.To(r.Config.StagingSize)
		}
		return corev1.Volume{Name: "staging", VolumeSource: corev1.VolumeSource{EmptyDir: ed}}
	}
	return corev1.Volume{Name: "staging", VolumeSource: corev1.VolumeSource{Ephemeral: &corev1.EphemeralVolumeSource{
		VolumeClaimTemplate: &corev1.PersistentVolumeClaimTemplate{
			ObjectMeta: metav1.ObjectMeta{Labels: labels},
			Spec: corev1.PersistentVolumeClaimSpec{
				AccessModes:      []corev1.PersistentVolumeAccessMode{corev1.ReadWriteOnce},
				StorageClassName: ptr.To(r.Config.StagingStorageClass),
				Resources: corev1.VolumeResourceRequirements{Requests: corev1.ResourceList{
					corev1.ResourceStorage: r.Config.StagingSize}},
			},
		},
	}}}
}
