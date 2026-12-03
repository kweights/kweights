// Command kweights-operator runs the KWeight controller.
package main

import (
	"flag"
	"fmt"
	"os"
	"strings"

	corev1 "k8s.io/api/core/v1"
	"k8s.io/apimachinery/pkg/api/resource"
	"k8s.io/apimachinery/pkg/runtime"
	utilruntime "k8s.io/apimachinery/pkg/util/runtime"
	"k8s.io/client-go/dynamic"
	clientgoscheme "k8s.io/client-go/kubernetes/scheme"
	ctrl "sigs.k8s.io/controller-runtime"
	"sigs.k8s.io/controller-runtime/pkg/healthz"
	"sigs.k8s.io/controller-runtime/pkg/log/zap"
	metricsserver "sigs.k8s.io/controller-runtime/pkg/metrics/server"

	kwv1 "github.com/kweights/kweights/operator/api/v1alpha1"
	"github.com/kweights/kweights/operator/internal/app"
	"github.com/kweights/kweights/operator/internal/controller"
)

// +kubebuilder:rbac:groups=coordination.k8s.io,resources=leases,verbs=get;list;watch;create;update;patch;delete
// +kubebuilder:rbac:groups="",resources=events,verbs=create;patch

func main() {
	var (
		metricsAddr, probeAddr                   string
		leaderElect                              bool
		cfg                                      controller.Config
		pullPolicy, stagingSize                  string
		cpuRequest, memRequest, cpuLimit, memLim string
		backoff                                  int
		appController                            bool
	)
	flag.StringVar(&metricsAddr, "metrics-bind-address", ":8080", "Address of the metrics endpoint (0 turns it off).")
	flag.StringVar(&probeAddr, "health-probe-bind-address", ":8081", "Address of /healthz and /readyz.")
	flag.BoolVar(&leaderElect, "leader-elect", false, "Use leader election (for more than one replica).")
	flag.StringVar(&cfg.ImporterImage, "importer-image", "", "Image that runs `python -m kweights.importer` (required).")
	flag.StringVar(&pullPolicy, "importer-pull-policy", string(corev1.PullIfNotPresent), "Pull policy of the importer image.")
	flag.StringVar(&cfg.HFEndpoint, "hf-endpoint", "", "Hugging Face Hub URL or mirror (default huggingface.co).")
	flag.StringVar(&stagingSize, "staging-size", "100Gi", "Size of the staging volume of S3 imports (holds the largest file).")
	flag.StringVar(&cfg.StagingStorageClass, "staging-storage-class", "", "Storage class for a staging PVC per import (default: emptyDir).")
	flag.BoolVar(&cfg.OpenShiftCA, "openshift-ca", false, "Trust OpenShift's cluster CA bundle and service CA in importers.")
	flag.StringVar(&cpuRequest, "importer-cpu-request", "250m", "CPU request of the importer.")
	flag.StringVar(&memRequest, "importer-memory-request", "512Mi", "Memory request of the importer.")
	flag.StringVar(&cpuLimit, "importer-cpu-limit", "", "CPU limit of the importer (default none).")
	flag.StringVar(&memLim, "importer-memory-limit", "2Gi", "Memory limit of the importer.")
	flag.IntVar(&backoff, "backoff-limit", 3, "Retries of a crashed or evicted importer pod.")
	flag.BoolVar(&appController, "app-controller", false, "Also install the web app of each KWeightsApp (OperatorHub installs).")
	opts := zap.Options{}
	opts.BindFlags(flag.CommandLine)
	// Every flag can also come from an environment variable: --staging-size from
	// KWEIGHTS_STAGING_SIZE, and so on. OperatorHub installs can only set environment
	// variables (Subscription spec.config.env). A flag on the command line wins.
	if err := flagsFromEnv(flag.CommandLine, os.LookupEnv); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	flag.Parse()
	ctrl.SetLogger(zap.New(zap.UseFlagOptions(&opts)))
	setupLog := ctrl.Log.WithName("setup")

	fail := func(err error, msg string) {
		setupLog.Error(err, msg)
		os.Exit(1)
	}
	if cfg.ImporterImage == "" {
		fail(fmt.Errorf("--importer-image is required"), "invalid flags")
	}
	cfg.ImporterPullPolicy = corev1.PullPolicy(pullPolicy)
	cfg.ProxyEnv = controller.ProxyEnvFrom(os.LookupEnv)
	cfg.BackoffLimit = int32(backoff)
	var err error
	if cfg.StagingSize, err = resource.ParseQuantity(stagingSize); err != nil {
		fail(err, "invalid --staging-size")
	}
	if cfg.Resources, err = resources(cpuRequest, memRequest, cpuLimit, memLim); err != nil {
		fail(err, "invalid importer resources")
	}

	scheme := runtime.NewScheme()
	utilruntime.Must(clientgoscheme.AddToScheme(scheme))
	utilruntime.Must(kwv1.AddToScheme(scheme))

	mgr, err := ctrl.NewManager(ctrl.GetConfigOrDie(), ctrl.Options{
		Scheme:                 scheme,
		Metrics:                metricsserver.Options{BindAddress: metricsAddr},
		HealthProbeBindAddress: probeAddr,
		LeaderElection:         leaderElect,
		LeaderElectionID:       "kweights-operator.kweights.github.io",
	})
	if err != nil {
		fail(err, "cannot create the manager")
	}
	r := &controller.KWeightReconciler{
		Client: mgr.GetClient(), APIReader: mgr.GetAPIReader(), Scheme: mgr.GetScheme(), Config: cfg,
	}
	if err := r.SetupWithManager(mgr); err != nil {
		fail(err, "cannot set up the controller")
	}
	if appController {
		ch, err := app.LoadChart()
		if err != nil {
			fail(err, "cannot load the web app chart")
		}
		ar := &app.Reconciler{Client: mgr.GetClient(), Scheme: mgr.GetScheme(), Chart: ch, Config: app.Config{
			WebImage: app.ParseImage(cfg.ImporterImage),
			Version:  ch.Metadata.AppVersion,
			Lookups:  app.Lookups{Dynamic: dynamic.NewForConfigOrDie(mgr.GetConfig()), Mapper: mgr.GetRESTMapper()},
		}}
		if err := ar.SetupWithManager(mgr); err != nil {
			fail(err, "cannot set up the KWeightsApp controller")
		}
	}
	if err := mgr.AddHealthzCheck("healthz", healthz.Ping); err != nil {
		fail(err, "cannot add the health check")
	}
	if err := mgr.AddReadyzCheck("readyz", healthz.Ping); err != nil {
		fail(err, "cannot add the ready check")
	}
	setupLog.Info("starting", "importerImage", cfg.ImporterImage, "appController", appController)
	if err := mgr.Start(ctrl.SetupSignalHandler()); err != nil {
		fail(err, "the manager stopped")
	}
}

func resources(cpuReq, memReq, cpuLim, memLim string) (corev1.ResourceRequirements, error) {
	out := corev1.ResourceRequirements{Requests: corev1.ResourceList{}, Limits: corev1.ResourceList{}}
	for _, v := range []struct {
		list  corev1.ResourceList
		name  corev1.ResourceName
		value string
	}{
		{out.Requests, corev1.ResourceCPU, cpuReq}, {out.Requests, corev1.ResourceMemory, memReq},
		{out.Limits, corev1.ResourceCPU, cpuLim}, {out.Limits, corev1.ResourceMemory, memLim},
	} {
		if v.value == "" {
			continue
		}
		q, err := resource.ParseQuantity(v.value)
		if err != nil {
			return out, fmt.Errorf("%s %q: %w", v.name, v.value, err)
		}
		v.list[v.name] = q
	}
	return out, nil
}

// envName is the environment variable of a flag: importer-image -> KWEIGHTS_IMPORTER_IMAGE.
func envName(flagName string) string {
	return "KWEIGHTS_" + strings.ToUpper(strings.ReplaceAll(flagName, "-", "_"))
}

// flagsFromEnv sets each flag that has an environment variable as its default value.
func flagsFromEnv(fs *flag.FlagSet, lookup func(string) (string, bool)) error {
	var err error
	fs.VisitAll(func(f *flag.Flag) {
		if v, ok := lookup(envName(f.Name)); ok && err == nil {
			if e := fs.Set(f.Name, v); e != nil {
				err = fmt.Errorf("%s: %w", envName(f.Name), e)
			}
		}
	})
	return err
}
