package controller

import (
	"context"
	"strings"
	"testing"
	"time"

	batchv1 "k8s.io/api/batch/v1"
	corev1 "k8s.io/api/core/v1"
	rbacv1 "k8s.io/api/rbac/v1"
	apierrors "k8s.io/apimachinery/pkg/api/errors"
	"k8s.io/apimachinery/pkg/api/meta"
	"k8s.io/apimachinery/pkg/api/resource"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	"k8s.io/utils/ptr"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/client"
	"sigs.k8s.io/controller-runtime/pkg/client/fake"

	kwv1 "github.com/kweights/kweights/operator/api/v1alpha1"
)

const ns = "team-a"

func testScheme(t *testing.T) *runtime.Scheme {
	t.Helper()
	s := runtime.NewScheme()
	if err := clientgoscheme.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	if err := kwv1.AddToScheme(s); err != nil {
		t.Fatal(err)
	}
	return s
}

func newReconciler(t *testing.T, objs ...client.Object) *KWeightReconciler {
	t.Helper()
	s := testScheme(t)
	c := fake.NewClientBuilder().WithScheme(s).WithObjects(objs...).
		WithStatusSubresource(&kwv1.KWeight{}, &batchv1.Job{}).Build()
	return &KWeightReconciler{Client: c, APIReader: c, Scheme: s, Config: Config{
		ImporterImage: "ghcr.io/kweights/kweights:test", ImporterPullPolicy: corev1.PullIfNotPresent,
		StagingSize: resource.MustParse("50Gi"), BackoffLimit: 2,
	}}
}

func s3KWeight(name, path string) *kwv1.KWeight {
	return &kwv1.KWeight{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: ns, Generation: 1,
			Annotations: map[string]string{AnnotationCreator: "alice"}},
		Spec: kwv1.KWeightSpec{
			Source: kwv1.Source{HuggingFace: kwv1.HuggingFaceSource{Repo: "Qwen/Qwen3-0.6B",
				TokenSecretRef: &kwv1.SecretKeyRef{Name: "hf", Key: "token"}}},
			Target: kwv1.Target{S3: &kwv1.S3Target{Connection: "models", Path: kwv1.ModelPath(path)}},
		},
	}
}

func pvcKWeight(name, claim string) *kwv1.KWeight {
	kw := s3KWeight(name, "")
	kw.Spec.Target = kwv1.Target{PVC: &kwv1.PVCTarget{ClaimName: claim, Path: "qwen3"}}
	return kw
}

func connection(name, ctype string) *corev1.Secret {
	s := &corev1.Secret{
		ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: ns,
			Labels: map[string]string{"opendatahub.io/dashboard": "true"}, Annotations: map[string]string{}},
		Data: map[string][]byte{"AWS_ACCESS_KEY_ID": []byte("k"), "AWS_SECRET_ACCESS_KEY": []byte("s"),
			"AWS_S3_ENDPOINT": []byte("https://s3.example"), "AWS_S3_BUCKET": []byte("bucket")},
	}
	if ctype != "" {
		s.Annotations[AnnotationConnectionTypeRef] = ctype
	}
	return s
}

func claim(name string, annotations map[string]string) *corev1.PersistentVolumeClaim {
	return &corev1.PersistentVolumeClaim{ObjectMeta: metav1.ObjectMeta{Name: name, Namespace: ns, Annotations: annotations}}
}

func reconcile(t *testing.T, r *KWeightReconciler, name string) ctrl.Result {
	t.Helper()
	res, err := r.Reconcile(context.Background(), ctrl.Request{NamespacedName: client.ObjectKey{Namespace: ns, Name: name}})
	if err != nil {
		t.Fatalf("reconcile %s: %v", name, err)
	}
	return res
}

func get[T client.Object](t *testing.T, r *KWeightReconciler, name string, obj T) T {
	t.Helper()
	if err := r.Get(context.Background(), client.ObjectKey{Namespace: ns, Name: name}, obj); err != nil {
		t.Fatalf("get %s: %v", name, err)
	}
	return obj
}

func kweight(t *testing.T, r *KWeightReconciler, name string) *kwv1.KWeight {
	return get(t, r, name, &kwv1.KWeight{})
}

func condition(kw *kwv1.KWeight, ctype string) *metav1.Condition {
	return meta.FindStatusCondition(kw.Status.Conditions, ctype)
}

func envOf(job *batchv1.Job) map[string]corev1.EnvVar {
	out := map[string]corev1.EnvVar{}
	for _, e := range job.Spec.Template.Spec.Containers[0].Env {
		out[e.Name] = e
	}
	return out
}

// finishJob sets the Job's final condition, as the Job controller would.
func finishJob(t *testing.T, r *KWeightReconciler, name string, ctype batchv1.JobConditionType, msg string) {
	t.Helper()
	job := get(t, r, name, &batchv1.Job{})
	job.Status.Conditions = append(job.Status.Conditions, batchv1.JobCondition{
		Type: ctype, Status: corev1.ConditionTrue, Message: msg})
	if err := r.Status().Update(context.Background(), job); err != nil {
		t.Fatal(err)
	}
}

// report patches the status as the importer does.
func report(t *testing.T, r *KWeightReconciler, name string, edit func(*kwv1.KWeightStatus)) {
	t.Helper()
	kw := kweight(t, r, name)
	base := kw.DeepCopy()
	edit(&kw.Status)
	if err := r.Status().Patch(context.Background(), kw, client.MergeFrom(base)); err != nil {
		t.Fatal(err)
	}
}

// ---- targets -------------------------------------------------------------------

func TestMissingConnectionWaits(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"))
	res := reconcile(t, r, "qwen")
	kw := kweight(t, r, "qwen")
	if kw.Status.Phase != kwv1.PhasePending || res.RequeueAfter != RetryAfter {
		t.Fatalf("phase %q requeue %v", kw.Status.Phase, res.RequeueAfter)
	}
	if c := condition(kw, kwv1.ConditionTargetAvailable); c == nil || c.Reason != "ConnectionNotFound" {
		t.Fatalf("condition %+v", c)
	}
	var jobs batchv1.JobList
	_ = r.List(context.Background(), &jobs)
	if len(jobs.Items) != 0 {
		t.Fatal("a Job was created without a target")
	}
}

func TestConnectionOfAnotherTypeIsRejected(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "uri-v1"))
	reconcile(t, r, "qwen")
	if c := condition(kweight(t, r, "qwen"), kwv1.ConditionTargetAvailable); c.Reason != "NotS3Connection" {
		t.Fatalf("reason %q", c.Reason)
	}
}

func TestIncompleteConnectionNamesTheMissingKeys(t *testing.T) {
	sec := connection("models", "s3")
	delete(sec.Data, "AWS_S3_BUCKET")
	info := checkS3Secret(sec)
	if info.available || !strings.Contains(info.message, "AWS_S3_BUCKET") {
		t.Fatalf("%+v", info)
	}
	if !checkS3Secret(connection("plain", "")).available {
		t.Fatal("a plain Secret with the S3 keys should be accepted")
	}
}

// ---- the import Job -----------------------------------------------------------------

func TestS3ImportStartsAJob(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "team/qwen3"), connection("models", "s3"))
	reconcile(t, r, "qwen")

	kw := kweight(t, r, "qwen")
	if kw.Status.JobName != "qwen-import" || kw.Status.StartTime == nil || kw.Status.Phase != kwv1.PhasePending {
		t.Fatalf("status %+v", kw.Status)
	}
	if kw.Status.Target != "s3:models/team/qwen3" || kw.Status.StorageURI != "s3://bucket/team/qwen3" {
		t.Fatalf("target %q uri %q", kw.Status.Target, kw.Status.StorageURI)
	}
	if !strings.Contains(strings.Join(kw.Finalizers, ","), Finalizer) {
		t.Fatal("finalizer not added")
	}

	job := get(t, r, "qwen-import", &batchv1.Job{})
	if !metav1.IsControlledBy(job, kw) {
		t.Fatal("the Job is not owned by the KWeight")
	}
	pod := job.Spec.Template.Spec
	c := pod.Containers[0]
	if pod.ServiceAccountName != ImporterName || c.Image != "ghcr.io/kweights/kweights:test" {
		t.Fatalf("sa %q image %q", pod.ServiceAccountName, c.Image)
	}
	if len(c.EnvFrom) != 1 || c.EnvFrom[0].SecretRef.Name != "models" {
		t.Fatalf("envFrom %+v", c.EnvFrom)
	}
	env := envOf(job)
	for k, v := range map[string]string{"KWEIGHTS_ACTION": "import", "HF_REPO": "Qwen/Qwen3-0.6B", "HF_REVISION": "main",
		"TARGET_TYPE": "s3", "TARGET_PATH": "team/qwen3", "KWEIGHT_CREATED_BY": "alice"} {
		if env[k].Value != v {
			t.Errorf("%s = %q, want %q", k, env[k].Value, v)
		}
	}
	if ref := env["HF_TOKEN"].ValueFrom; ref == nil || ref.SecretKeyRef.Name != "hf" || ref.SecretKeyRef.Key != "token" {
		t.Errorf("HF_TOKEN %+v", env["HF_TOKEN"])
	}
	if *c.SecurityContext.ReadOnlyRootFilesystem != true || *pod.SecurityContext.RunAsNonRoot != true {
		t.Error("the importer must run read-only and non-root")
	}
	var staging *corev1.Volume
	for i := range pod.Volumes {
		if pod.Volumes[i].Name == "staging" {
			staging = &pod.Volumes[i]
		}
	}
	if staging == nil || staging.EmptyDir == nil || staging.EmptyDir.SizeLimit.String() != "50Gi" {
		t.Fatalf("staging %+v", staging)
	}

	// The namespace gets the importer's ServiceAccount and a Role limited to status patches.
	get(t, r, ImporterName, &corev1.ServiceAccount{})
	role := get(t, r, ImporterName, &rbacv1.Role{})
	if len(role.Rules) != 1 || role.Rules[0].Resources[0] != "kweights/status" {
		t.Fatalf("role %+v", role.Rules)
	}
	get(t, r, ImporterName, &rbacv1.RoleBinding{})
}

func TestProgressAndSuccess(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "s3"))
	reconcile(t, r, "qwen")

	report(t, r, "qwen", func(s *kwv1.KWeightStatus) {
		s.Stage, s.Bytes = "Downloading", &kwv1.Counts{Total: 5 << 30, Done: 1 << 30}
	})
	reconcile(t, r, "qwen")
	kw := kweight(t, r, "qwen")
	if kw.Status.Phase != kwv1.PhaseDownloading || kw.Status.Size != "5.0Gi" {
		t.Fatalf("phase %q size %q", kw.Status.Phase, kw.Status.Size)
	}

	report(t, r, "qwen", func(s *kwv1.KWeightStatus) {
		s.Stage, s.Check = "Done", &kwv1.CheckResult{Status: "OK"}
	})
	finishJob(t, r, "qwen-import", batchv1.JobComplete, "")
	reconcile(t, r, "qwen")
	kw = kweight(t, r, "qwen")
	if kw.Status.Phase != kwv1.PhaseReady || kw.Status.CompletionTime == nil {
		t.Fatalf("status %+v", kw.Status)
	}
	if c := condition(kw, kwv1.ConditionReady); c.Status != metav1.ConditionTrue || c.Message != "imported, check OK" {
		t.Fatalf("ready %+v", c)
	}
	if d := kw.Status.Deploy; d == nil || d.Connection != "models" || d.Path != "qwen3" {
		t.Fatalf("deploy %+v", d)
	}

	// A ready model is left alone: the Job is kept and nothing changes.
	before := kw.ResourceVersion
	reconcile(t, r, "qwen")
	if after := kweight(t, r, "qwen").ResourceVersion; after != before {
		t.Fatal("reconciling a Ready KWeight changed it")
	}
}

func TestFailureUsesTheImporterMessage(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "s3"))
	reconcile(t, r, "qwen")
	report(t, r, "qwen", func(s *kwv1.KWeightStatus) {
		s.Stage, s.Message = "Failed", "401 Unauthorized: the model is gated"
	})
	finishJob(t, r, "qwen-import", batchv1.JobFailed, "Pod failed")
	reconcile(t, r, "qwen")
	kw := kweight(t, r, "qwen")
	if kw.Status.Phase != kwv1.PhaseFailed || kw.Status.Message != "401 Unauthorized: the model is gated" {
		t.Fatalf("phase %q message %q", kw.Status.Phase, kw.Status.Message)
	}
	if c := condition(kw, kwv1.ConditionReady); c.Reason != "ImportFailed" {
		t.Fatalf("reason %q", c.Reason)
	}
	// Reconciling a failed KWeight again changes nothing (no reconcile loop).
	before := kw.ResourceVersion
	reconcile(t, r, "qwen")
	if kweight(t, r, "qwen").ResourceVersion != before {
		t.Fatal("reconciling a Failed KWeight changed it")
	}
}

func TestFailureReadsTheTerminationMessage(t *testing.T) {
	pod := &corev1.Pod{
		ObjectMeta: metav1.ObjectMeta{Name: "qwen-import-x", Namespace: ns, Labels: map[string]string{"job-name": "qwen-import"}},
		Status: corev1.PodStatus{ContainerStatuses: []corev1.ContainerStatus{{Name: "importer",
			State: corev1.ContainerState{Terminated: &corev1.ContainerStateTerminated{ExitCode: 2,
				FinishedAt: metav1.NewTime(time.Now()),
				Message:    `{"stage":"Failed","message":"Imported; the check found problems","check":{"status":"FAIL","issues":["shard 2 missing"]}}`}}}}},
	}
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "s3"), pod)
	reconcile(t, r, "qwen")
	finishJob(t, r, "qwen-import", batchv1.JobFailed, "Pod failed")
	reconcile(t, r, "qwen")
	kw := kweight(t, r, "qwen")
	if kw.Status.Check == nil || kw.Status.Check.Status != "FAIL" || kw.Status.Message != "Imported; the check found problems" {
		t.Fatalf("status %+v", kw.Status)
	}
	if c := condition(kw, kwv1.ConditionReady); c.Reason != "CheckFailed" {
		t.Fatalf("reason %q", c.Reason)
	}
}

func TestFailureWithoutReportUsesTheJobCondition(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "s3"))
	reconcile(t, r, "qwen")
	finishJob(t, r, "qwen-import", batchv1.JobFailed, "Job has reached the specified backoff limit")
	reconcile(t, r, "qwen")
	if msg := kweight(t, r, "qwen").Status.Message; msg != "Job has reached the specified backoff limit" {
		t.Fatalf("message %q", msg)
	}
}

// ---- suspend and retry --------------------------------------------------------------

func TestSuspendStopsAndResumeRetries(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "s3"))
	reconcile(t, r, "qwen")
	finishJob(t, r, "qwen-import", batchv1.JobFailed, "boom")
	reconcile(t, r, "qwen")

	kw := kweight(t, r, "qwen")
	kw.Spec.Suspend = true
	if err := r.Update(context.Background(), kw); err != nil {
		t.Fatal(err)
	}
	reconcile(t, r, "qwen")
	if kweight(t, r, "qwen").Status.Phase != kwv1.PhaseSuspended {
		t.Fatal("not suspended")
	}
	if err := r.Get(context.Background(), client.ObjectKey{Namespace: ns, Name: "qwen-import"}, &batchv1.Job{}); !apierrors.IsNotFound(err) {
		t.Fatalf("the Job should be deleted: %v", err)
	}

	kw = kweight(t, r, "qwen")
	kw.Spec.Suspend = false
	if err := r.Update(context.Background(), kw); err != nil {
		t.Fatal(err)
	}
	reconcile(t, r, "qwen")
	kw = kweight(t, r, "qwen")
	if kw.Status.Phase != kwv1.PhasePending || kw.Status.CompletionTime != nil || kw.Status.Message != "Waiting for the importer" {
		t.Fatalf("retry status %+v", kw.Status)
	}
	get(t, r, "qwen-import", &batchv1.Job{})
}

// ---- conflicts ------------------------------------------------------------------------

func TestSecondKWeightOnTheSameFolderWaits(t *testing.T) {
	r := newReconciler(t, s3KWeight("a", "qwen3"), s3KWeight("b", "qwen3"), s3KWeight("c", "other"),
		connection("models", "s3"))
	reconcile(t, r, "a")
	reconcile(t, r, "b")
	reconcile(t, r, "c")
	b := kweight(t, r, "b")
	if c := condition(b, kwv1.ConditionConflict); c == nil || c.Status != metav1.ConditionTrue || !strings.Contains(c.Message, `"a"`) {
		t.Fatalf("conflict %+v", c)
	}
	if b.Status.JobName != "" {
		t.Fatal("the second KWeight started a Job")
	}
	if kweight(t, r, "c").Status.JobName == "" {
		t.Fatal("another folder in the same bucket should import")
	}
}

func TestOneModelPerPVC(t *testing.T) {
	r := newReconciler(t, pvcKWeight("a", "models"), pvcKWeight("b", "models"), pvcKWeight("c", "taken"),
		claim("models", nil), claim("taken", map[string]string{AnnotationPVCKWeight: "someone-else"}))
	reconcile(t, r, "a")
	reconcile(t, r, "b")
	reconcile(t, r, "c")
	if c := condition(kweight(t, r, "b"), kwv1.ConditionConflict); c.Status != metav1.ConditionTrue {
		t.Fatal("b should conflict with a")
	}
	if c := condition(kweight(t, r, "c"), kwv1.ConditionTargetAvailable); c.Reason != "PVCInUse" {
		t.Fatalf("c: %+v", c)
	}
}

// ---- PVC target ------------------------------------------------------------------------

func TestPVCImportMarksTheClaimAsModelStorage(t *testing.T) {
	r := newReconciler(t, pvcKWeight("qwen", "models"), claim("models", nil))
	reconcile(t, r, "qwen")

	pvc := get(t, r, "models", &corev1.PersistentVolumeClaim{})
	if pvc.Annotations[AnnotationPVCKWeight] != "qwen" || pvc.Annotations[AnnotationModelPath] != "" {
		t.Fatalf("claimed annotations %v", pvc.Annotations)
	}
	job := get(t, r, "qwen-import", &batchv1.Job{})
	vols := job.Spec.Template.Spec.Volumes
	found := false
	for _, v := range vols {
		if v.PersistentVolumeClaim != nil && v.PersistentVolumeClaim.ClaimName == "models" {
			found = true
		}
		if v.Name == "staging" {
			t.Error("a PVC import needs no staging volume")
		}
	}
	if !found || envOf(job)["TARGET_TYPE"].Value != "pvc" {
		t.Fatal("the PVC is not mounted")
	}

	finishJob(t, r, "qwen-import", batchv1.JobComplete, "")
	reconcile(t, r, "qwen")
	kw := kweight(t, r, "qwen")
	if kw.Status.StorageURI != "pvc://models/qwen3" || kw.Status.Deploy.ClusterStorage != "models" {
		t.Fatalf("status %+v", kw.Status)
	}
	pvc = get(t, r, "models", &corev1.PersistentVolumeClaim{})
	if pvc.Annotations[AnnotationModelName] != "qwen" || pvc.Annotations[AnnotationModelPath] != "qwen3" {
		t.Fatalf("model storage annotations %v", pvc.Annotations)
	}
}

func TestMarkAsModelStorageCanBeTurnedOff(t *testing.T) {
	kw := pvcKWeight("qwen", "models")
	kw.Spec.Target.PVC.MarkAsModelStorage = ptr.To(false)
	r := newReconciler(t, kw, claim("models", nil))
	reconcile(t, r, "qwen")
	finishJob(t, r, "qwen-import", batchv1.JobComplete, "")
	reconcile(t, r, "qwen")
	if a := get(t, r, "models", &corev1.PersistentVolumeClaim{}).Annotations; a[AnnotationModelPath] != "" {
		t.Fatalf("annotations %v", a)
	}
}

// ---- deletion ---------------------------------------------------------------------------

func deleteKWeight(t *testing.T, r *KWeightReconciler, name string) {
	t.Helper()
	if err := r.Delete(context.Background(), kweight(t, r, name)); err != nil {
		t.Fatal(err)
	}
}

func TestRetainKeepsFilesAndReleasesThePVC(t *testing.T) {
	r := newReconciler(t, pvcKWeight("qwen", "models"), claim("models", nil))
	reconcile(t, r, "qwen")
	finishJob(t, r, "qwen-import", batchv1.JobComplete, "")
	reconcile(t, r, "qwen")

	deleteKWeight(t, r, "qwen")
	reconcile(t, r, "qwen")
	if err := r.Get(context.Background(), client.ObjectKey{Namespace: ns, Name: "qwen"}, &kwv1.KWeight{}); !apierrors.IsNotFound(err) {
		t.Fatalf("the KWeight should be gone: %v", err)
	}
	if err := r.Get(context.Background(), client.ObjectKey{Namespace: ns, Name: "qwen-delete"}, &batchv1.Job{}); !apierrors.IsNotFound(err) {
		t.Fatal("Retain must not start a delete Job")
	}
	a := get(t, r, "models", &corev1.PersistentVolumeClaim{}).Annotations
	if _, has := a[AnnotationPVCKWeight]; has || a[AnnotationModelPath] != "qwen3" {
		t.Fatalf("annotations %v: the claim is released, the model stays deployable", a)
	}
}

func TestDeletePolicyRunsADeleteJobFirst(t *testing.T) {
	kw := s3KWeight("qwen", "qwen3")
	kw.Spec.DeletionPolicy = kwv1.DeletionPolicyDelete
	r := newReconciler(t, kw, connection("models", "s3"))
	reconcile(t, r, "qwen")
	finishJob(t, r, "qwen-import", batchv1.JobComplete, "")
	reconcile(t, r, "qwen")

	deleteKWeight(t, r, "qwen")
	reconcile(t, r, "qwen")
	if p := kweight(t, r, "qwen").Status.Phase; p != kwv1.PhaseDeleting {
		t.Fatalf("phase %q", p)
	}
	job := get(t, r, "qwen-delete", &batchv1.Job{})
	if env := envOf(job); env["KWEIGHTS_ACTION"].Value != "delete" || env["HF_TOKEN"].ValueFrom != nil {
		t.Fatalf("delete env %+v", env)
	}

	reconcile(t, r, "qwen") // still running: the KWeight stays
	kweight(t, r, "qwen")

	finishJob(t, r, "qwen-delete", batchv1.JobComplete, "")
	reconcile(t, r, "qwen")
	if err := r.Get(context.Background(), client.ObjectKey{Namespace: ns, Name: "qwen"}, &kwv1.KWeight{}); !apierrors.IsNotFound(err) {
		t.Fatalf("the KWeight should be gone: %v", err)
	}
}

func TestDeleteWhileImportingStopsTheImport(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "s3"))
	reconcile(t, r, "qwen")
	deleteKWeight(t, r, "qwen")
	reconcile(t, r, "qwen")
	if err := r.Get(context.Background(), client.ObjectKey{Namespace: ns, Name: "qwen-import"}, &batchv1.Job{}); !apierrors.IsNotFound(err) {
		t.Fatalf("the running import should be deleted: %v", err)
	}
}

// ---- helpers ------------------------------------------------------------------------------

func TestJobNamesFitInALabel(t *testing.T) {
	kw := s3KWeight(strings.Repeat("a", 253), "x")
	if n := jobName(kw, actionImport); len(n) > 63 || !strings.HasSuffix(n, "-import") {
		t.Fatalf("%q (%d)", n, len(n))
	}
	if jobName(kw, actionImport) == jobName(s3KWeight(strings.Repeat("a", 252)+"b", "x"), actionImport) {
		t.Fatal("long names must not collide")
	}
}

func TestHumanSize(t *testing.T) {
	for n, want := range map[int64]string{512: "512", 1536: "1.5Ki", 5 << 30: "5.0Gi"} {
		if got := humanSize(n); got != want {
			t.Errorf("humanSize(%d) = %q, want %q", n, got, want)
		}
	}
}

func TestRetryAnnotationStartsAFailedImportAgain(t *testing.T) {
	r := newReconciler(t, s3KWeight("qwen", "qwen3"), connection("models", "s3"))
	reconcile(t, r, "qwen")
	finishJob(t, r, "qwen-import", batchv1.JobFailed, "boom")
	reconcile(t, r, "qwen")

	kw := kweight(t, r, "qwen")
	kw.Annotations[AnnotationRetry] = "1"
	if err := r.Update(context.Background(), kw); err != nil {
		t.Fatal(err)
	}
	if res := reconcile(t, r, "qwen"); res.RequeueAfter == 0 {
		t.Fatal("expected a quick requeue after removing the failed Job")
	}
	reconcile(t, r, "qwen")
	job := get(t, r, "qwen-import", &batchv1.Job{})
	if job.Annotations[AnnotationRetry] != "1" || jobDone(job) {
		t.Fatalf("new Job %+v", job.ObjectMeta)
	}
	if p := kweight(t, r, "qwen").Status.Phase; p != kwv1.PhasePending {
		t.Fatalf("phase %q", p)
	}
	// The same value does not retry twice.
	finishJob(t, r, "qwen-import", batchv1.JobFailed, "boom again")
	reconcile(t, r, "qwen")
	reconcile(t, r, "qwen")
	if p := kweight(t, r, "qwen").Status.Phase; p != kwv1.PhaseFailed {
		t.Fatalf("phase %q", p)
	}
}

func TestProxyVariablesReachTheImporter(t *testing.T) {
	env := map[string]string{"HTTPS_PROXY": "http://proxy:3128", "NO_PROXY": ".svc", "HTTP_PROXY": ""}
	proxy := ProxyEnvFrom(func(k string) (string, bool) { v, ok := env[k]; return v, ok })
	if len(proxy) != 2 || proxy[0].Name != "HTTPS_PROXY" || proxy[1].Name != "NO_PROXY" {
		t.Fatalf("proxy env = %v", proxy)
	}
	r := newReconciler(t)
	r.Config.ProxyEnv = proxy
	got := map[string]string{}
	for _, e := range r.importerEnv(s3KWeight("kw", "m"), actionImport) {
		got[e.Name] = e.Value
	}
	if got["HTTPS_PROXY"] != "http://proxy:3128" || got["NO_PROXY"] != ".svc" {
		t.Fatalf("importer env lacks the proxy: %v", got)
	}
}
