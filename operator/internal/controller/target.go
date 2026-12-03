package controller

import (
	"context"
	"fmt"
	"strings"

	corev1 "k8s.io/api/core/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"sigs.k8s.io/controller-runtime/pkg/client"

	kwv1 "github.com/kweights/kweights/operator/api/v1alpha1"
)

// targetInfo is what the operator learned about the target.
type targetInfo struct {
	available bool
	reason    string // CamelCase reason when not available
	message   string
	bucket    string // S3 only
}

// s3KeysRequired are the data keys an S3 connection Secret must have.
var s3KeysRequired = []string{"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_S3_ENDPOINT", "AWS_S3_BUCKET"}

// checkTarget reads the connection Secret or the PVC (uncached) and says whether it can be used.
func (r *KWeightReconciler) checkTarget(ctx context.Context, kw *kwv1.KWeight) (targetInfo, error) {
	t := kw.Spec.Target
	switch {
	case t.S3 != nil:
		var secret corev1.Secret
		err := r.APIReader.Get(ctx, client.ObjectKey{Namespace: kw.Namespace, Name: t.S3.Connection}, &secret)
		if apierrors.IsNotFound(err) {
			return targetInfo{reason: "ConnectionNotFound",
				message: fmt.Sprintf("connection %q not found in namespace %s", t.S3.Connection, kw.Namespace)}, nil
		}
		if err != nil {
			return targetInfo{}, err
		}
		return checkS3Secret(&secret), nil
	case t.PVC != nil:
		var pvc corev1.PersistentVolumeClaim
		err := r.APIReader.Get(ctx, client.ObjectKey{Namespace: kw.Namespace, Name: t.PVC.ClaimName}, &pvc)
		if apierrors.IsNotFound(err) {
			return targetInfo{reason: "PVCNotFound",
				message: fmt.Sprintf("PVC %q not found in namespace %s", t.PVC.ClaimName, kw.Namespace)}, nil
		}
		if err != nil {
			return targetInfo{}, err
		}
		if pvc.DeletionTimestamp != nil {
			return targetInfo{reason: "PVCDeleting", message: fmt.Sprintf("PVC %q is being deleted", pvc.Name)}, nil
		}
		if owner := pvc.Annotations[AnnotationPVCKWeight]; owner != "" && owner != kw.Name {
			return targetInfo{reason: "PVCInUse",
				message: fmt.Sprintf("PVC %q already holds the model of KWeight %q (one model per PVC)", pvc.Name, owner)}, nil
		}
		if path := pvc.Annotations[AnnotationModelPath]; path != "" && path != string(t.PVC.Path) &&
			pvc.Annotations[AnnotationPVCKWeight] != kw.Name {
			return targetInfo{reason: "PVCInUse",
				message: fmt.Sprintf("PVC %q is model storage for %q already (one model per PVC)", pvc.Name, path)}, nil
		}
		return targetInfo{available: true}, nil
	}
	return targetInfo{reason: "NoTarget", message: "spec.target needs s3 or pvc"}, nil
}

// checkS3Secret accepts OpenShift AI S3 connections, and on plain Kubernetes any Secret
// without a connection type that has the S3 keys.
func checkS3Secret(secret *corev1.Secret) targetInfo {
	ctype := secret.Annotations[AnnotationConnectionTypeRef]
	if ctype == "" {
		ctype = secret.Annotations[AnnotationConnectionType]
	}
	if ctype != "" && ctype != "s3" {
		return targetInfo{reason: "NotS3Connection",
			message: fmt.Sprintf("connection %q is of type %q, not s3", secret.Name, ctype)}
	}
	var missing []string
	for _, k := range s3KeysRequired {
		if len(secret.Data[k]) == 0 {
			missing = append(missing, k)
		}
	}
	if len(missing) > 0 {
		return targetInfo{reason: "IncompleteConnection",
			message: fmt.Sprintf("connection %q lacks %s", secret.Name, strings.Join(missing, ", "))}
	}
	return targetInfo{available: true, bucket: string(secret.Data["AWS_S3_BUCKET"])}
}

// sameTarget says whether two KWeights write to the same place: the same connection and
// folder, or the same PVC (one model per PVC).
func sameTarget(a, b *kwv1.KWeight) bool {
	ta, tb := a.Spec.Target, b.Spec.Target
	if ta.S3 != nil && tb.S3 != nil {
		return ta.S3.Connection == tb.S3.Connection && ta.S3.Path == tb.S3.Path
	}
	if ta.PVC != nil && tb.PVC != nil {
		return ta.PVC.ClaimName == tb.PVC.ClaimName
	}
	return false
}

// older says whether a was created before b (name breaks ties), so the first one keeps the target.
func older(a, b *kwv1.KWeight) bool {
	if !a.CreationTimestamp.Equal(&b.CreationTimestamp) {
		return a.CreationTimestamp.Before(&b.CreationTimestamp)
	}
	return a.Name < b.Name
}

// conflictWith returns an older KWeight in the namespace that writes to the same place.
func (r *KWeightReconciler) conflictWith(ctx context.Context, kw *kwv1.KWeight) (*kwv1.KWeight, error) {
	var list kwv1.KWeightList
	if err := r.List(ctx, &list, client.InNamespace(kw.Namespace)); err != nil {
		return nil, err
	}
	for i := range list.Items {
		other := &list.Items[i]
		if other.Name == kw.Name || other.DeletionTimestamp != nil {
			continue
		}
		if sameTarget(kw, other) && older(other, kw) {
			return other, nil
		}
	}
	return nil, nil
}

// targetSummary is the short form shown by kubectl get.
func targetSummary(kw *kwv1.KWeight) string {
	if t := kw.Spec.Target.S3; t != nil {
		return fmt.Sprintf("s3:%s/%s", t.Connection, t.Path)
	}
	if t := kw.Spec.Target.PVC; t != nil {
		return fmt.Sprintf("pvc:%s/%s", t.ClaimName, t.Path)
	}
	return ""
}

// storageURI is the KServe storage URI of the imported model.
func storageURI(kw *kwv1.KWeight, bucket string) string {
	if t := kw.Spec.Target.S3; t != nil && bucket != "" {
		return fmt.Sprintf("s3://%s/%s", bucket, t.Path)
	}
	if t := kw.Spec.Target.PVC; t != nil {
		return fmt.Sprintf("pvc://%s/%s", t.ClaimName, t.Path)
	}
	return ""
}

func deployHint(kw *kwv1.KWeight) *kwv1.DeployHint {
	if t := kw.Spec.Target.S3; t != nil {
		return &kwv1.DeployHint{Connection: t.Connection, Path: string(t.Path)}
	}
	if t := kw.Spec.Target.PVC; t != nil {
		return &kwv1.DeployHint{ClusterStorage: t.ClaimName, Path: string(t.Path)}
	}
	return nil
}
