package app

import (
	"context"
	"errors"
	"fmt"
	"time"

	chart "helm.sh/helm/v4/pkg/chart/v2"
	"helm.sh/helm/v4/pkg/engine"
	appsv1 "k8s.io/api/apps/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/api/meta"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/apimachinery/pkg/types"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/builder"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/controller/controllerutil"
	"sigs.k8s.io/controller-runtime/pkg/log"
	"sigs.k8s.io/controller-runtime/pkg/predicate"

	kwv1 "github.com/kweights/kweights/operator/api/v1alpha1"
)

const (
	// Finalizer removes the objects that owner references cannot: cluster-wide ones and
	// RoleBindings in other namespaces.
	Finalizer = "kweights.github.io/app-cleanup"
	// LabelAppName and LabelAppNamespace mark every object installed for a KWeightsApp.
	LabelAppName      = "kweights.github.io/app-name"
	LabelAppNamespace = "kweights.github.io/app-namespace"
	fieldOwner        = "kweights-operator"
	keepAnnotation    = "helm.sh/resource-policy"
)

// managedKinds are the kinds the chart can create. They are listed to remove objects that a
// new spec no longer renders, and all of them when the KWeightsApp is deleted.
var managedKinds = []schema.GroupVersionKind{
	{Version: "v1", Kind: "ServiceAccount"},
	{Version: "v1", Kind: "Secret"},
	{Version: "v1", Kind: "ConfigMap"},
	{Version: "v1", Kind: "Service"},
	{Version: "v1", Kind: "PersistentVolumeClaim"},
	{Group: "apps", Version: "v1", Kind: "Deployment"},
	{Group: "networking.k8s.io", Version: "v1", Kind: "NetworkPolicy"},
	{Group: "networking.k8s.io", Version: "v1", Kind: "Ingress"},
	{Group: "route.openshift.io", Version: "v1", Kind: "Route"},
	{Group: "monitoring.coreos.com", Version: "v1", Kind: "ServiceMonitor"},
	{Group: "rbac.authorization.k8s.io", Version: "v1", Kind: "RoleBinding"},
	{Group: "rbac.authorization.k8s.io", Version: "v1", Kind: "ClusterRole"},
	{Group: "rbac.authorization.k8s.io", Version: "v1", Kind: "ClusterRoleBinding"},
}

// Config of the KWeightsApp controller.
type Config struct {
	// WebImage is the kweights image of the operator's own version (the importer image).
	WebImage Image
	// Version of kweights, shown in the status.
	Version string
	// Lookups serves the chart's `lookup` calls (for example the oauth-proxy cookie secret).
	Lookups engine.ClientProvider
}

// Reconciler installs the web app of each KWeightsApp.
type Reconciler struct {
	client.Client
	Scheme *runtime.Scheme
	Config Config
	Chart  *chart.Chart
	// apply puts one object in place. Default: server-side apply as kweights-operator.
	apply func(ctx context.Context, o *unstructured.Unstructured) error
}

func (r *Reconciler) serverSideApply(ctx context.Context, o *unstructured.Unstructured) error {
	return r.Apply(ctx, client.ApplyConfigurationFromUnstructured(o), client.FieldOwner(fieldOwner), client.ForceOwnership)
}

// What the operator itself needs for KWeightsApps, plus everything the chart creates and the
// rights the web app gets (Kubernetes only lets the operator grant rights it holds).
// +kubebuilder:rbac:groups=kweights.github.io,resources=kweightsapps,verbs=get;list;watch;update;patch
// +kubebuilder:rbac:groups=kweights.github.io,resources=kweightsapps/status;kweightsapps/finalizers,verbs=get;update;patch
// +kubebuilder:rbac:groups="",resources=serviceaccounts;secrets;configmaps;services;persistentvolumeclaims,verbs=get;list;watch;create;update;patch;delete
// +kubebuilder:rbac:groups="",resources=namespaces,verbs=get;list
// +kubebuilder:rbac:groups=apps,resources=deployments,verbs=get;list;watch;create;update;patch;delete
// +kubebuilder:rbac:groups=networking.k8s.io,resources=networkpolicies;ingresses,verbs=get;list;watch;create;update;patch;delete
// +kubebuilder:rbac:groups=route.openshift.io,resources=routes;routes/custom-host,verbs=get;list;watch;create;update;patch;delete
// +kubebuilder:rbac:groups=monitoring.coreos.com,resources=servicemonitors,verbs=get;list;watch;create;update;patch;delete
// +kubebuilder:rbac:groups=rbac.authorization.k8s.io,resources=clusterroles;clusterrolebindings;rolebindings,verbs=get;list;watch;create;update;patch;delete
// +kubebuilder:rbac:groups=authorization.k8s.io,resources=subjectaccessreviews,verbs=create
// +kubebuilder:rbac:groups=kweights.github.io,resources=kweights,verbs=get;list;watch;create;patch;delete
// +kubebuilder:rbac:groups=config.openshift.io,resources=ingresses,verbs=get

// Reconcile renders the chart for the KWeightsApp and applies it.
func (r *Reconciler) Reconcile(ctx context.Context, req ctrl.Request) (ctrl.Result, error) {
	app := &kwv1.KWeightsApp{}
	if err := r.Get(ctx, req.NamespacedName, app); err != nil {
		return ctrl.Result{}, client.IgnoreNotFound(err)
	}
	if !app.DeletionTimestamp.IsZero() {
		return ctrl.Result{}, r.delete(ctx, app)
	}
	if !controllerutil.ContainsFinalizer(app, Finalizer) {
		controllerutil.AddFinalizer(app, Finalizer)
		if err := r.Update(ctx, app); err != nil {
			return ctrl.Result{}, err
		}
	}
	if len(app.Name) > 53 {
		return r.fail(ctx, app, errors.New("the name must be at most 53 characters"))
	}

	var spec []byte
	if app.Spec != nil {
		spec = app.Spec.Raw
	}
	vals, err := Values(spec, r.Config.WebImage)
	if err != nil {
		return r.fail(ctx, app, err)
	}
	objs, err := Render(r.Chart, app.Name, app.Namespace, vals, r.Config.Lookups)
	if err != nil {
		return r.fail(ctx, app, err)
	}
	keep := map[string]bool{}
	for _, o := range objs {
		if err := r.prepare(app, o); err != nil {
			return r.fail(ctx, app, err)
		}
		apply := r.apply
		if apply == nil {
			apply = r.serverSideApply
		}
		if err := apply(ctx, o); err != nil {
			return r.fail(ctx, app, fmt.Errorf("%s %s: %w", o.GetKind(), o.GetName(), err))
		}
		keep[key(o)] = true
	}
	if err := r.prune(ctx, app, keep); err != nil {
		return ctrl.Result{}, err
	}
	return r.report(ctx, app, objs)
}

// prepare sets the namespace, the labels and, for objects in the app's namespace, the owner.
func (r *Reconciler) prepare(app *kwv1.KWeightsApp, o *unstructured.Unstructured) error {
	namespaced, err := r.isNamespaced(o.GroupVersionKind())
	if err != nil {
		return err
	}
	if namespaced && o.GetNamespace() == "" {
		o.SetNamespace(app.Namespace)
	}
	labels := o.GetLabels()
	if labels == nil {
		labels = map[string]string{}
	}
	labels["app.kubernetes.io/managed-by"] = fieldOwner
	labels[LabelAppName] = app.Name
	labels[LabelAppNamespace] = app.Namespace
	o.SetLabels(labels)
	if namespaced && o.GetNamespace() == app.Namespace && o.GetAnnotations()[keepAnnotation] != "keep" {
		return controllerutil.SetControllerReference(app, o, r.Scheme)
	}
	return nil
}

func (r *Reconciler) isNamespaced(gvk schema.GroupVersionKind) (bool, error) {
	m, err := r.RESTMapper().RESTMapping(gvk.GroupKind(), gvk.Version)
	if err != nil {
		return false, fmt.Errorf("%s is not available in this cluster: %w", gvk.Kind, err)
	}
	return m.Scope.Name() == meta.RESTScopeNameNamespace, nil
}

func key(o client.Object) string {
	gvk := o.GetObjectKind().GroupVersionKind()
	return gvk.GroupKind().String() + "/" + o.GetNamespace() + "/" + o.GetName()
}

// installed lists the objects of the KWeightsApp, of every kind the cluster knows.
func (r *Reconciler) installed(ctx context.Context, app *kwv1.KWeightsApp) ([]*unstructured.Unstructured, error) {
	sel := client.MatchingLabels{LabelAppName: app.Name, LabelAppNamespace: app.Namespace}
	var out []*unstructured.Unstructured
	for _, gvk := range managedKinds {
		list := &unstructured.UnstructuredList{}
		list.SetGroupVersionKind(gvk.GroupVersion().WithKind(gvk.Kind + "List"))
		if err := r.List(ctx, list, sel); err != nil {
			if meta.IsNoMatchError(err) {
				continue // not installed in this cluster (Route on Kubernetes, ServiceMonitor without Prometheus)
			}
			return nil, err
		}
		for i := range list.Items {
			o := &list.Items[i]
			o.SetGroupVersionKind(gvk)
			out = append(out, o)
		}
	}
	return out, nil
}

// prune deletes objects a new spec no longer renders. Volumes are kept: they hold data.
func (r *Reconciler) prune(ctx context.Context, app *kwv1.KWeightsApp, keep map[string]bool) error {
	objs, err := r.installed(ctx, app)
	if err != nil {
		return err
	}
	for _, o := range objs {
		if keep[key(o)] || o.GetKind() == "PersistentVolumeClaim" {
			continue
		}
		if err := r.Delete(ctx, o); client.IgnoreNotFound(err) != nil {
			return err
		}
	}
	return nil
}

// delete removes what the KWeightsApp installed, then the finalizer. Objects marked with
// helm.sh/resource-policy: keep stay, as with `helm uninstall`.
func (r *Reconciler) delete(ctx context.Context, app *kwv1.KWeightsApp) error {
	if !controllerutil.ContainsFinalizer(app, Finalizer) {
		return nil
	}
	if app.Status.Phase != kwv1.AppPhaseDeleting {
		app.Status.Phase = kwv1.AppPhaseDeleting
		app.Status.Message = "Removing the web app"
		_ = r.Status().Update(ctx, app)
	}
	objs, err := r.installed(ctx, app)
	if err != nil {
		return err
	}
	for _, o := range objs {
		if o.GetAnnotations()[keepAnnotation] == "keep" {
			continue
		}
		if err := r.Delete(ctx, o); client.IgnoreNotFound(err) != nil {
			return err
		}
	}
	controllerutil.RemoveFinalizer(app, Finalizer)
	return r.Update(ctx, app)
}

// report sets the status from the web app's Deployment and Route (or Ingress).
func (r *Reconciler) report(ctx context.Context, app *kwv1.KWeightsApp, objs []*unstructured.Unstructured) (ctrl.Result, error) {
	ready, url := false, ""
	for _, o := range objs {
		switch o.GetKind() {
		case "Deployment":
			d := &appsv1.Deployment{}
			if err := r.Get(ctx, types.NamespacedName{Namespace: o.GetNamespace(), Name: o.GetName()}, d); err != nil {
				return ctrl.Result{}, client.IgnoreNotFound(err)
			}
			ready = d.Status.ObservedGeneration >= d.Generation && d.Status.AvailableReplicas > 0 &&
				d.Status.UpdatedReplicas == d.Status.Replicas
		case "Route":
			route := &unstructured.Unstructured{}
			route.SetGroupVersionKind(o.GroupVersionKind())
			if err := r.Get(ctx, types.NamespacedName{Namespace: o.GetNamespace(), Name: o.GetName()}, route); err == nil {
				if host, _, _ := unstructured.NestedString(route.Object, "spec", "host"); host != "" {
					url = "https://" + host
				}
			}
		case "Ingress":
			rules, _, _ := unstructured.NestedSlice(o.Object, "spec", "rules")
			if len(rules) > 0 {
				if host, _ := rules[0].(map[string]any)["host"].(string); host != "" {
					tls, _, _ := unstructured.NestedSlice(o.Object, "spec", "tls")
					url = map[bool]string{true: "https://", false: "http://"}[len(tls) > 0] + host
				}
			}
		}
	}
	phase, msg, status := kwv1.AppPhaseInstalling, "Waiting for the web app to start", metav1.ConditionFalse
	if ready {
		phase, msg, status = kwv1.AppPhaseReady, "The web app is running", metav1.ConditionTrue
	}
	app.Status.ObservedGeneration = app.Generation
	app.Status.Phase, app.Status.Message = phase, msg
	app.Status.URL, app.Status.Version = url, r.Config.Version
	meta.SetStatusCondition(&app.Status.Conditions, metav1.Condition{Type: "Ready", Status: status,
		Reason: string(phase), Message: msg, ObservedGeneration: app.Generation})
	if err := r.Status().Update(ctx, app); err != nil {
		return ctrl.Result{}, err
	}
	if !ready {
		return ctrl.Result{RequeueAfter: 15 * time.Second}, nil
	}
	// Put back anything changed or deleted by hand.
	return ctrl.Result{RequeueAfter: 10 * time.Minute}, nil
}

func (r *Reconciler) fail(ctx context.Context, app *kwv1.KWeightsApp, err error) (ctrl.Result, error) {
	log.FromContext(ctx).Error(err, "cannot install the web app")
	app.Status.ObservedGeneration = app.Generation
	app.Status.Phase, app.Status.Message = kwv1.AppPhaseFailed, err.Error()
	app.Status.Version = r.Config.Version
	meta.SetStatusCondition(&app.Status.Conditions, metav1.Condition{Type: "Ready",
		Status: metav1.ConditionFalse, Reason: "Failed", Message: err.Error(), ObservedGeneration: app.Generation})
	if uerr := r.Status().Update(ctx, app); uerr != nil && !apierrors.IsConflict(uerr) {
		return ctrl.Result{}, uerr
	}
	// A fixed spec starts a new reconcile; transient errors are retried slowly.
	return ctrl.Result{RequeueAfter: 2 * time.Minute}, nil
}

// SetupWithManager starts the controller. It watches KWeightsApps (spec changes) and the
// web app's Deployments (readiness).
func (r *Reconciler) SetupWithManager(mgr ctrl.Manager) error {
	return ctrl.NewControllerManagedBy(mgr).
		Named("kweightsapp").
		For(&kwv1.KWeightsApp{}, builder.WithPredicates(predicate.Or(
			predicate.GenerationChangedPredicate{}, predicate.AnnotationChangedPredicate{}))).
		Owns(&appsv1.Deployment{}).
		Complete(r)
}
