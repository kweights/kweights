package controller

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	batchv1 "k8s.io/api/batch/v1"
	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/equality"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/api/meta"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/types"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/controller/controllerutil"
	"sigs.k8s.io/controller-runtime/pkg/log"

	kwv1 "github.com/kweights/kweights/operator/api/v1alpha1"
)

// errRequeue asks for another reconcile soon, without logging an error.
var errRequeue = errors.New("requeue")

// RetryAfter is how long to wait before looking again at a missing target or a conflict.
const RetryAfter = 30 * time.Second

// KWeightReconciler reconciles KWeights.
type KWeightReconciler struct {
	client.Client
	// APIReader reads without the cache (Secrets, PVCs, Pods, RBAC objects): the operator
	// must not watch every Secret in the cluster.
	APIReader client.Reader
	Scheme    *runtime.Scheme
	Config    Config
}

// +kubebuilder:rbac:groups=kweights.github.io,resources=kweights,verbs=get;list;watch;update;patch
// +kubebuilder:rbac:groups=kweights.github.io,resources=kweights/status,verbs=get;update;patch
// +kubebuilder:rbac:groups=kweights.github.io,resources=kweights/finalizers,verbs=update
// +kubebuilder:rbac:groups=batch,resources=jobs,verbs=get;list;watch;create;delete
// +kubebuilder:rbac:groups="",resources=pods,verbs=get;list
// +kubebuilder:rbac:groups="",resources=secrets,verbs=get
// +kubebuilder:rbac:groups="",resources=persistentvolumeclaims,verbs=get;patch
// +kubebuilder:rbac:groups="",resources=serviceaccounts;configmaps,verbs=get;create
// +kubebuilder:rbac:groups=rbac.authorization.k8s.io,resources=roles;rolebindings,verbs=get;create;update

// Reconcile brings one KWeight forward: check the target, run the importer Job, report.
func (r *KWeightReconciler) Reconcile(ctx context.Context, req ctrl.Request) (ctrl.Result, error) {
	var kw kwv1.KWeight
	if err := r.Get(ctx, req.NamespacedName, &kw); err != nil {
		return ctrl.Result{}, client.IgnoreNotFound(err)
	}
	if !kw.DeletionTimestamp.IsZero() {
		return r.finalize(ctx, &kw)
	}
	// The finalizer releases the PVC (and deletes the files with deletionPolicy Delete).
	if controllerutil.AddFinalizer(&kw, Finalizer) {
		if err := r.Update(ctx, &kw); err != nil {
			return ctrl.Result{}, err
		}
	}

	base := kw.DeepCopy()
	st := &kw.Status
	st.ObservedGeneration = kw.Generation
	st.Target = targetSummary(&kw)
	result, err := r.reconcileImport(ctx, &kw)
	if err != nil {
		return ctrl.Result{}, err
	}
	if st.Bytes != nil && st.Bytes.Total > 0 {
		st.Size = humanSize(st.Bytes.Total)
	}
	if equality.Semantic.DeepEqual(base.Status, kw.Status) {
		return result, nil // an unchanged status is not written: no extra watch event
	}
	if err := r.Status().Patch(ctx, &kw, client.MergeFrom(base)); err != nil {
		return ctrl.Result{}, err
	}
	return result, nil
}

func (r *KWeightReconciler) reconcileImport(ctx context.Context, kw *kwv1.KWeight) (ctrl.Result, error) {
	st := &kw.Status
	ready := st.Phase == kwv1.PhaseReady && st.CompletionTime != nil

	other, err := r.conflictWith(ctx, kw)
	if err != nil {
		return ctrl.Result{}, err
	}
	if other != nil {
		msg := fmt.Sprintf("KWeight %q already writes to %s", other.Name, targetSummary(kw))
		setCondition(kw, kwv1.ConditionConflict, metav1.ConditionTrue, "SameTarget", msg)
		setCondition(kw, kwv1.ConditionReady, metav1.ConditionFalse, "Conflict", msg)
		st.Phase, st.Message = kwv1.PhasePending, msg
		return ctrl.Result{RequeueAfter: RetryAfter}, nil
	}
	setCondition(kw, kwv1.ConditionConflict, metav1.ConditionFalse, "NoConflict", "")

	info, err := r.checkTarget(ctx, kw)
	if err != nil {
		return ctrl.Result{}, err
	}
	if !info.available {
		setCondition(kw, kwv1.ConditionTargetAvailable, metav1.ConditionFalse, info.reason, info.message)
		if !ready {
			setCondition(kw, kwv1.ConditionReady, metav1.ConditionFalse, info.reason, info.message)
			st.Phase, st.Message = kwv1.PhasePending, info.message
		}
		return ctrl.Result{RequeueAfter: RetryAfter}, nil
	}
	setCondition(kw, kwv1.ConditionTargetAvailable, metav1.ConditionTrue, "Found", "")
	st.StorageURI, st.Deploy = storageURI(kw, info.bucket), deployHint(kw)

	job, err := r.getJob(ctx, kw, actionImport)
	if err != nil {
		return ctrl.Result{}, err
	}

	if kw.Spec.Suspend {
		// Remove the Job, also a failed one, so that resuming starts a fresh import.
		if job != nil && !(ready && jobDone(job)) {
			if err := r.deleteJob(ctx, job); err != nil {
				return ctrl.Result{}, err
			}
		}
		if !ready {
			st.Phase = kwv1.PhaseSuspended
			setCondition(kw, kwv1.ConditionReady, metav1.ConditionFalse, "Suspended", "spec.suspend is true")
		}
		return ctrl.Result{}, nil
	}
	if ready {
		return ctrl.Result{}, r.markPVC(ctx, kw)
	}
	if job != nil && jobCondition(job, batchv1.JobFailed) &&
		kw.Annotations[AnnotationRetry] != job.Annotations[AnnotationRetry] {
		// Retry asked for: remove the failed Job; the next reconcile starts a new one.
		if err := r.deleteJob(ctx, job); err != nil {
			return ctrl.Result{}, err
		}
		kw.Status.Message = "Retrying"
		return ctrl.Result{RequeueAfter: time.Second}, nil
	}

	if job == nil {
		if err := r.startImport(ctx, kw); errors.Is(err, errRequeue) {
			return ctrl.Result{RequeueAfter: time.Second}, nil
		} else if err != nil {
			return ctrl.Result{}, err
		}
		return ctrl.Result{}, nil
	}
	return ctrl.Result{}, r.followJob(ctx, kw, job)
}

// startImport creates the importer Job and resets the progress of an earlier attempt.
func (r *KWeightReconciler) startImport(ctx context.Context, kw *kwv1.KWeight) error {
	if err := r.ensureNamespace(ctx, kw.Namespace); err != nil {
		return err
	}
	if kw.Spec.Target.PVC != nil {
		if err := r.annotatePVC(ctx, kw, map[string]*string{AnnotationPVCKWeight: &kw.Name}); err != nil {
			return err
		}
	}
	job := r.buildJob(kw, actionImport)
	if retry := kw.Annotations[AnnotationRetry]; retry != "" {
		job.Annotations = map[string]string{AnnotationRetry: retry}
	}
	if err := controllerutil.SetControllerReference(kw, job, r.Scheme); err != nil {
		return err
	}
	if err := r.Create(ctx, job); apierrors.IsAlreadyExists(err) {
		return errRequeue // the previous Job is still being removed
	} else if err != nil {
		return err
	}
	now := metav1.Now()
	st := &kw.Status
	st.JobName, st.StartTime, st.CompletionTime = job.Name, &now, nil
	st.Phase, st.Stage, st.Message, st.Check = kwv1.PhasePending, "", "Waiting for the importer", nil
	setCondition(kw, kwv1.ConditionReady, metav1.ConditionFalse, "Importing", "the import has started")
	log.FromContext(ctx).Info("started import", "job", job.Name, "repo", kw.Spec.Source.HuggingFace.Repo)
	return nil
}

// followJob turns the Job's state and the importer's reports into the phase.
func (r *KWeightReconciler) followJob(ctx context.Context, kw *kwv1.KWeight, job *batchv1.Job) error {
	st := &kw.Status
	st.JobName = job.Name
	switch {
	case jobCondition(job, batchv1.JobComplete):
		if st.Stage != "Done" {
			r.readTerminationMessage(ctx, kw, job)
		}
		now := metav1.Now()
		st.Phase, st.CompletionTime = kwv1.PhaseReady, &now
		msg := "imported"
		if st.Check != nil {
			msg = "imported, check " + st.Check.Status
		}
		setCondition(kw, kwv1.ConditionReady, metav1.ConditionTrue, "Imported", msg)
		return r.markPVC(ctx, kw)
	case jobCondition(job, batchv1.JobFailed):
		if st.Phase == kwv1.PhaseFailed && st.CompletionTime != nil {
			return nil // already reported; a status change would only trigger another reconcile
		}
		if st.Stage != "Failed" {
			r.readTerminationMessage(ctx, kw, job)
		}
		if st.Message == "" || st.Stage != "Failed" {
			st.Message = jobFailureMessage(job, "")
		}
		now := metav1.Now()
		st.Phase, st.CompletionTime = kwv1.PhaseFailed, &now
		reason := "ImportFailed"
		if st.Check != nil && st.Check.Status == "FAIL" {
			reason = "CheckFailed"
		}
		setCondition(kw, kwv1.ConditionReady, metav1.ConditionFalse, reason, st.Message)
	default:
		st.Phase = phaseOfStage(st.Stage)
	}
	return nil
}

func phaseOfStage(stage string) kwv1.Phase {
	switch stage {
	case "Resolving", "Downloading":
		return kwv1.PhaseDownloading
	case "Copying":
		return kwv1.PhaseCopying
	case "Verifying":
		return kwv1.PhaseVerifying
	}
	return kwv1.PhasePending
}

// readTerminationMessage fills the importer's fields from its pod's termination message,
// in case its last status patch was lost.
func (r *KWeightReconciler) readTerminationMessage(ctx context.Context, kw *kwv1.KWeight, job *batchv1.Job) {
	var pods corev1.PodList
	if err := r.APIReader.List(ctx, &pods, client.InNamespace(job.Namespace),
		client.MatchingLabels{"job-name": job.Name}); err != nil {
		log.FromContext(ctx).Info("cannot read the importer pods", "error", err.Error())
		return
	}
	var latest *corev1.ContainerStateTerminated
	for i := range pods.Items {
		for _, cs := range pods.Items[i].Status.ContainerStatuses {
			if t := cs.State.Terminated; t != nil && t.Message != "" &&
				(latest == nil || t.FinishedAt.After(latest.FinishedAt.Time)) {
				latest = t
			}
		}
	}
	if latest == nil {
		return
	}
	var reported kwv1.KWeightStatus
	if err := json.Unmarshal([]byte(latest.Message), &reported); err != nil {
		return // FallbackToLogsOnError: the message may be log lines
	}
	st := &kw.Status
	if reported.Stage != "" {
		st.Stage = reported.Stage
	}
	if reported.Message != "" {
		st.Message = reported.Message
	}
	if reported.ResolvedRevision != "" {
		st.ResolvedRevision = reported.ResolvedRevision
	}
	if reported.Format != "" {
		st.Format, st.Quantization = reported.Format, reported.Quantization
	}
	if reported.Files != nil {
		st.Files = reported.Files
	}
	if reported.Bytes != nil {
		st.Bytes = reported.Bytes
	}
	if reported.Check != nil {
		st.Check = reported.Check
	}
}

func jobFailureMessage(job *batchv1.Job, fallback string) string {
	for _, c := range job.Status.Conditions {
		if c.Type == batchv1.JobFailed && c.Status == corev1.ConditionTrue && c.Message != "" {
			if fallback != "" {
				return fallback + " (" + c.Message + ")"
			}
			return c.Message
		}
	}
	if fallback != "" {
		return fallback
	}
	return "the importer failed"
}

// markPVC sets the dashboard annotations once the model is on the PVC.
func (r *KWeightReconciler) markPVC(ctx context.Context, kw *kwv1.KWeight) error {
	t := kw.Spec.Target.PVC
	if t == nil || (t.MarkAsModelStorage != nil && !*t.MarkAsModelStorage) {
		return nil
	}
	path := string(t.Path)
	return r.annotatePVC(ctx, kw, map[string]*string{
		AnnotationPVCKWeight: &kw.Name, AnnotationModelName: &kw.Name, AnnotationModelPath: &path})
}

// annotatePVC merge-patches annotations of the target PVC (nil removes one), when they differ.
func (r *KWeightReconciler) annotatePVC(ctx context.Context, kw *kwv1.KWeight, want map[string]*string) error {
	var pvc corev1.PersistentVolumeClaim
	key := client.ObjectKey{Namespace: kw.Namespace, Name: kw.Spec.Target.PVC.ClaimName}
	if err := r.APIReader.Get(ctx, key, &pvc); err != nil {
		return client.IgnoreNotFound(err)
	}
	changes := map[string]*string{}
	for k, v := range want {
		cur, has := pvc.Annotations[k]
		if (v == nil && has) || (v != nil && (!has || cur != *v)) {
			changes[k] = v
		}
	}
	if len(changes) == 0 {
		return nil
	}
	body, err := json.Marshal(map[string]any{"metadata": map[string]any{"annotations": changes}})
	if err != nil {
		return err
	}
	return r.Patch(ctx, &pvc, client.RawPatch(types.MergePatchType, body))
}

// finalize runs when the KWeight is deleted: with deletionPolicy Delete, a Job deletes the
// files first. In every case the PVC is released.
func (r *KWeightReconciler) finalize(ctx context.Context, kw *kwv1.KWeight) (ctrl.Result, error) {
	if !controllerutil.ContainsFinalizer(kw, Finalizer) {
		return ctrl.Result{}, nil
	}
	logger := log.FromContext(ctx)
	if importJob, err := r.getJob(ctx, kw, actionImport); err != nil {
		return ctrl.Result{}, err
	} else if importJob != nil && !jobDone(importJob) {
		if err := r.deleteJob(ctx, importJob); err != nil { // stop writing before deleting
			return ctrl.Result{}, err
		}
	}

	if kw.Spec.DeletionPolicy == kwv1.DeletionPolicyDelete {
		info, err := r.checkTarget(ctx, kw)
		if err != nil {
			return ctrl.Result{}, err
		}
		if info.available {
			job, err := r.getJob(ctx, kw, actionDelete)
			if err != nil {
				return ctrl.Result{}, err
			}
			if job == nil {
				if err := r.ensureNamespace(ctx, kw.Namespace); err != nil {
					return ctrl.Result{}, err
				}
				job = r.buildJob(kw, actionDelete)
				if err := controllerutil.SetControllerReference(kw, job, r.Scheme); err != nil {
					return ctrl.Result{}, err
				}
				if err := r.Create(ctx, job); err != nil && !apierrors.IsAlreadyExists(err) {
					return ctrl.Result{}, err
				}
				base := kw.DeepCopy()
				kw.Status.Phase, kw.Status.Message = kwv1.PhaseDeleting, "Deleting the files"
				return ctrl.Result{}, r.Status().Patch(ctx, kw, client.MergeFrom(base))
			}
			if !jobDone(job) {
				return ctrl.Result{}, nil // the Job's completion triggers the next reconcile
			}
			if jobCondition(job, batchv1.JobFailed) {
				logger.Info("could not delete the files; the KWeight is removed anyway", "job", job.Name)
			}
		} else {
			logger.Info("target gone, nothing to delete", "reason", info.reason)
		}
	}

	if kw.Spec.Target.PVC != nil {
		release := map[string]*string{AnnotationPVCKWeight: nil}
		if kw.Spec.DeletionPolicy == kwv1.DeletionPolicyDelete {
			release[AnnotationModelName], release[AnnotationModelPath] = nil, nil
		}
		if err := r.annotatePVC(ctx, kw, release); err != nil {
			return ctrl.Result{}, err
		}
	}
	controllerutil.RemoveFinalizer(kw, Finalizer)
	return ctrl.Result{}, r.Update(ctx, kw)
}

func (r *KWeightReconciler) getJob(ctx context.Context, kw *kwv1.KWeight, action string) (*batchv1.Job, error) {
	var job batchv1.Job
	err := r.Get(ctx, client.ObjectKey{Namespace: kw.Namespace, Name: jobName(kw, action)}, &job)
	if apierrors.IsNotFound(err) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if !metav1.IsControlledBy(&job, kw) {
		return nil, fmt.Errorf("job %s exists but does not belong to KWeight %s", job.Name, kw.Name)
	}
	return &job, nil
}

func (r *KWeightReconciler) deleteJob(ctx context.Context, job *batchv1.Job) error {
	err := r.Delete(ctx, job, client.PropagationPolicy(metav1.DeletePropagationBackground))
	return client.IgnoreNotFound(err)
}

func jobCondition(job *batchv1.Job, t batchv1.JobConditionType) bool {
	for _, c := range job.Status.Conditions {
		if c.Type == t && c.Status == corev1.ConditionTrue {
			return true
		}
	}
	return false
}

func jobDone(job *batchv1.Job) bool {
	return jobCondition(job, batchv1.JobComplete) || jobCondition(job, batchv1.JobFailed)
}

func setCondition(kw *kwv1.KWeight, t string, s metav1.ConditionStatus, reason, msg string) {
	meta.SetStatusCondition(&kw.Status.Conditions, metav1.Condition{
		Type: t, Status: s, Reason: reason, Message: msg, ObservedGeneration: kw.Generation})
}

// humanSize formats bytes like kubectl does for quantities: 4.7Gi.
func humanSize(n int64) string {
	units := []string{"", "Ki", "Mi", "Gi", "Ti", "Pi"}
	f, i := float64(n), 0
	for f >= 1024 && i < len(units)-1 {
		f /= 1024
		i++
	}
	if i == 0 {
		return resource.NewQuantity(n, resource.BinarySI).String()
	}
	return fmt.Sprintf("%.1f%s", f, units[i])
}

// SetupWithManager registers the controller: it watches KWeights and the Jobs it owns.
func (r *KWeightReconciler) SetupWithManager(mgr ctrl.Manager) error {
	return ctrl.NewControllerManagedBy(mgr).
		For(&kwv1.KWeight{}).
		Owns(&batchv1.Job{}).
		Named("kweight").
		Complete(r)
}
