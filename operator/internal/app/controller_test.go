package app

import (
	"context"
	"strings"
	"testing"

	appsv1 "k8s.io/api/apps/v1"
	apiextensionsv1 "k8s.io/apiextensions-apiserver/pkg/apis/apiextensions/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/api/meta/testrestmapper"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/types"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"

	kwv1 "github.com/kweights/kweights/operator/api/v1alpha1"
)

const ns = "kweights"

// No Route: the fake API server does not know OpenShift's kinds.
const baseSpec = `{"route": {"enabled": false}, "auth": {"mode": "none", "none": {"allow": true}}}`

func newApp(spec string) *kwv1.KWeightsApp {
	return &kwv1.KWeightsApp{
		ObjectMeta: metav1.ObjectMeta{Name: "kweights", Namespace: ns, Generation: 1},
		Spec:       &apiextensionsv1.JSON{Raw: []byte(spec)},
	}
}

func newReconciler(t *testing.T, objs ...client.Object) (*Reconciler, client.Client) {
	t.Helper()
	s := runtime.NewScheme()
	if err := clientgoscheme.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	if err := kwv1.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	c := fake.NewClientBuilder().WithScheme(s).WithRESTMapper(testrestmapper.TestOnlyStaticRESTMapper(s)).WithObjects(objs...).
		WithStatusSubresource(&kwv1.KWeightsApp{}).Build()
	ch, err := LoadChart()
	if err != nil {
		t.Fatal(err)
	}
	r := &Reconciler{Client: c, Scheme: s, Chart: ch, Config: Config{
		WebImage: ParseImage("registry.example/kweights:9.9.9"), Version: "9.9.9"}}
	// Create or replace: the fake client's server-side apply needs schemas for every kind.
	r.apply = func(ctx context.Context, o *unstructured.Unstructured) error {
		cur := &unstructured.Unstructured{}
		cur.SetGroupVersionKind(o.GroupVersionKind())
		err := c.Get(ctx, client.ObjectKeyFromObject(o), cur)
		if apierrors.IsNotFound(err) {
			return c.Create(ctx, o.DeepCopy())
		}
		if err != nil {
			return err
		}
		o = o.DeepCopy()
		o.SetResourceVersion(cur.GetResourceVersion())
		return c.Update(ctx, o)
	}
	return r, c
}

func reconcile(t *testing.T, r *Reconciler) ctrl.Result {
	t.Helper()
	res, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Namespace: ns, Name: "kweights"}})
	if err != nil {
		t.Fatal(err)
	}
	return res
}

func getApp(t *testing.T, c client.Client) *kwv1.KWeightsApp {
	t.Helper()
	a := &kwv1.KWeightsApp{}
	if err := c.Get(context.Background(), types.NamespacedName{Namespace: ns, Name: "kweights"}, a); err != nil {
		t.Fatal(err)
	}
	return a
}

func TestInstallsTheWebAppAndReportsReady(t *testing.T) {
	r, c := newReconciler(t, newApp(baseSpec))
	reconcile(t, r)
	ctx := context.Background()

	d := &appsv1.Deployment{}
	if err := c.Get(ctx, types.NamespacedName{Namespace: ns, Name: "kweights"}, d); err != nil {
		t.Fatalf("no web app Deployment: %v (status %+v)", err, getApp(t, c).Status)
	}
	if d.Labels[LabelAppName] != "kweights" || d.Labels["app.kubernetes.io/managed-by"] != fieldOwner {
		t.Errorf("labels = %v", d.Labels)
	}
	if len(d.OwnerReferences) != 1 || d.OwnerReferences[0].Kind != "KWeightsApp" {
		t.Errorf("owner = %v", d.OwnerReferences)
	}
	if img := d.Spec.Template.Spec.Containers[0].Image; img != "registry.example/kweights:9.9.9" {
		t.Errorf("image = %s", img)
	}
	cr := &unstructured.Unstructured{}
	cr.SetAPIVersion("rbac.authorization.k8s.io/v1")
	cr.SetKind("ClusterRole")
	if err := c.Get(ctx, types.NamespacedName{Name: "kweights"}, cr); err != nil {
		t.Fatalf("no ClusterRole for the web app: %v", err)
	}
	if len(cr.GetOwnerReferences()) != 0 {
		t.Error("a cluster-wide object cannot have a namespaced owner")
	}
	a := getApp(t, c)
	if a.Status.Phase != kwv1.AppPhaseInstalling || a.Status.Version != "9.9.9" {
		t.Errorf("status = %+v", a.Status)
	}
	if len(a.Finalizers) != 1 {
		t.Errorf("finalizers = %v", a.Finalizers)
	}

	// The Deployment becomes available.
	d.Status = appsv1.DeploymentStatus{ObservedGeneration: d.Generation, Replicas: 1, UpdatedReplicas: 1, AvailableReplicas: 1}
	if err := c.Status().Update(ctx, d); err != nil {
		t.Fatal(err)
	}
	reconcile(t, r)
	if a := getApp(t, c); a.Status.Phase != kwv1.AppPhaseReady {
		t.Errorf("phase = %s, want Ready", a.Status.Phase)
	}
}

func TestObjectsNoLongerRenderedAreRemoved(t *testing.T) {
	r, c := newReconciler(t, newApp(baseSpec))
	reconcile(t, r)
	ctx := context.Background()
	policies := &unstructured.UnstructuredList{}
	policies.SetAPIVersion("networking.k8s.io/v1")
	policies.SetKind("NetworkPolicyList")
	if err := c.List(ctx, policies, client.InNamespace(ns)); err != nil || len(policies.Items) == 0 {
		t.Fatalf("want a NetworkPolicy first: %v %d", err, len(policies.Items))
	}

	a := getApp(t, c)
	a.Spec = &apiextensionsv1.JSON{Raw: []byte(`{"route": {"enabled": false}, "auth": {"mode": "none", "none": {"allow": true}}, "networkPolicy": {"enabled": false}}`)}
	if err := c.Update(ctx, a); err != nil {
		t.Fatal(err)
	}
	reconcile(t, r)
	if err := c.List(ctx, policies, client.InNamespace(ns)); err != nil || len(policies.Items) != 0 {
		t.Fatalf("NetworkPolicy not removed: %v %d", err, len(policies.Items))
	}
}

func TestInvalidSpecFails(t *testing.T) {
	r, c := newReconciler(t, newApp(`{"auth": {"mode": "magic"}}`))
	reconcile(t, r)
	a := getApp(t, c)
	if a.Status.Phase != kwv1.AppPhaseFailed || !strings.Contains(a.Status.Message, "invalid settings") {
		t.Errorf("status = %+v", a.Status)
	}
}

func TestDeleteRemovesClusterWideObjects(t *testing.T) {
	r, c := newReconciler(t, newApp(baseSpec))
	reconcile(t, r)
	ctx := context.Background()
	if err := c.Delete(ctx, getApp(t, c)); err != nil {
		t.Fatal(err)
	}
	reconcile(t, r)
	cr := &unstructured.Unstructured{}
	cr.SetAPIVersion("rbac.authorization.k8s.io/v1")
	cr.SetKind("ClusterRole")
	if err := c.Get(ctx, types.NamespacedName{Name: "kweights"}, cr); !apierrors.IsNotFound(err) {
		t.Errorf("ClusterRole left behind: %v", err)
	}
	a := &kwv1.KWeightsApp{}
	if err := c.Get(ctx, types.NamespacedName{Namespace: ns, Name: "kweights"}, a); !apierrors.IsNotFound(err) {
		t.Errorf("the KWeightsApp is still there (finalizer not removed?): %v", err)
	}
}

func TestLongNamesAreRejected(t *testing.T) {
	a := newApp(baseSpec)
	a.Name = strings.Repeat("k", 60)
	r, c := newReconciler(t, a)
	if _, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: types.NamespacedName{Namespace: ns, Name: a.Name}}); err != nil {
		t.Fatal(err)
	}
	got := &kwv1.KWeightsApp{}
	if err := c.Get(context.Background(), types.NamespacedName{Namespace: ns, Name: a.Name}, got); err != nil {
		t.Fatal(err)
	}
	if got.Status.Phase != kwv1.AppPhaseFailed {
		t.Errorf("phase = %s", got.Status.Phase)
	}
}
