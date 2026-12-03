package controller

import (
	"context"
	"reflect"

	corev1 "k8s.io/api/core/v1"
	rbacv1 "k8s.io/api/rbac/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"sigs.k8s.io/controller-runtime/pkg/client"
)

// importerRules: the importer may only read and patch the status of KWeights in its namespace.
var importerRules = []rbacv1.PolicyRule{{
	APIGroups: []string{"kweights.github.io"},
	Resources: []string{"kweights/status"},
	Verbs:     []string{"get", "patch"},
}}

// ensureNamespace creates what imports need in a namespace: the importer's ServiceAccount,
// Role and RoleBinding, and on OpenShift the CA ConfigMaps. Reads bypass the cache, so the
// operator does not watch these kinds cluster-wide.
func (r *KWeightReconciler) ensureNamespace(ctx context.Context, ns string) error {
	meta := func(name string) metav1.ObjectMeta {
		return metav1.ObjectMeta{Name: name, Namespace: ns, Labels: map[string]string{LabelManagedBy: ManagedBy}}
	}
	objects := []client.Object{
		&corev1.ServiceAccount{ObjectMeta: meta(ImporterName)},
		&rbacv1.Role{ObjectMeta: meta(ImporterName), Rules: importerRules},
		&rbacv1.RoleBinding{
			ObjectMeta: meta(ImporterName),
			RoleRef:    rbacv1.RoleRef{APIGroup: "rbac.authorization.k8s.io", Kind: "Role", Name: ImporterName},
			Subjects:   []rbacv1.Subject{{Kind: "ServiceAccount", Name: ImporterName, Namespace: ns}},
		},
	}
	if r.Config.OpenShiftCA {
		trusted := &corev1.ConfigMap{ObjectMeta: meta(TrustedCAName)}
		trusted.Labels["config.openshift.io/inject-trusted-cabundle"] = "true"
		service := &corev1.ConfigMap{ObjectMeta: meta(ServiceCAName)}
		service.Annotations = map[string]string{"service.beta.openshift.io/inject-cabundle": "true"}
		objects = append(objects, trusted, service)
	}
	for _, obj := range objects {
		if err := r.createOrFixRole(ctx, obj); err != nil {
			return err
		}
	}
	return nil
}

// createOrFixRole creates obj when missing. An existing Role with other rules is corrected;
// other existing objects are left alone (OpenShift fills the ConfigMaps).
func (r *KWeightReconciler) createOrFixRole(ctx context.Context, obj client.Object) error {
	key := client.ObjectKeyFromObject(obj)
	existing := obj.DeepCopyObject().(client.Object)
	err := r.APIReader.Get(ctx, key, existing)
	if apierrors.IsNotFound(err) {
		err = r.Create(ctx, obj)
		if apierrors.IsAlreadyExists(err) {
			return nil
		}
		return err
	}
	if err != nil {
		return err
	}
	if role, ok := existing.(*rbacv1.Role); ok && !reflect.DeepEqual(role.Rules, importerRules) {
		role.Rules = importerRules
		return r.Update(ctx, role)
	}
	return nil
}
