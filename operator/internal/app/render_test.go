package app

import (
	"strings"
	"testing"

	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
)

func render(t *testing.T, spec string) []*unstructured.Unstructured {
	t.Helper()
	ch, err := LoadChart()
	if err != nil {
		t.Fatal(err)
	}
	vals, err := Values([]byte(spec), ParseImage("registry.example/kweights:9.9.9"))
	if err != nil {
		t.Fatal(err)
	}
	objs, err := Render(ch, "kweights", "kweights", vals, nil)
	if err != nil {
		t.Fatal(err)
	}
	return objs
}

func kinds(objs []*unstructured.Unstructured) map[string]int {
	k := map[string]int{}
	for _, o := range objs {
		k[o.GetKind()]++
	}
	return k
}

func TestParseImage(t *testing.T) {
	cases := map[string]Image{
		"ghcr.io/kweights/kweights:0.3.0":    {Repository: "ghcr.io/kweights/kweights", Tag: "0.3.0"},
		"registry:5000/kweights/kw@sha256:1": {Repository: "registry:5000/kweights/kw", Digest: "sha256:1"},
		"registry:5000/kweights/kw":          {Repository: "registry:5000/kweights/kw"},
	}
	for ref, want := range cases {
		if got := ParseImage(ref); got != want {
			t.Errorf("ParseImage(%q) = %+v, want %+v", ref, got, want)
		}
	}
}

func TestDefaultSpecInstallsOnlyTheWebApp(t *testing.T) {
	objs := render(t, "")
	k := kinds(objs)
	for _, want := range []string{"Deployment", "Service", "Route", "ServiceAccount", "ClusterRole", "ClusterRoleBinding"} {
		if k[want] == 0 {
			t.Errorf("no %s in %v", want, k)
		}
	}
	if k["CustomResourceDefinition"] != 0 || k["Deployment"] != 1 {
		t.Errorf("the operator or the CRD is installed again: %v", k)
	}
	for _, o := range objs {
		if o.GetKind() != "Deployment" {
			continue
		}
		containers, _, _ := unstructured.NestedSlice(o.Object, "spec", "template", "spec", "containers")
		var image, runner string
		for _, c := range containers {
			c := c.(map[string]any)
			if c["name"] != "kweights" {
				continue
			}
			image = c["image"].(string)
			for _, e := range c["env"].([]any) {
				if e := e.(map[string]any); e["name"] == "IMPORT_RUNNER" {
					runner, _ = e["value"].(string)
				}
			}
		}
		if image != "registry.example/kweights:9.9.9" {
			t.Errorf("web image = %q, want the operator's web image", image)
		}
		if runner != "kweights" {
			t.Errorf("IMPORT_RUNNER = %q, want kweights", runner)
		}
	}
}

func TestSpecValuesAreUsedAndOperatorValuesAreForced(t *testing.T) {
	objs := render(t, `{"auth": {"mode": "oidc", "oidc": {"issuer": "https://sso.example.com/realms/ai",
	  "clientId": "kweights", "existingSecret": "kweights-oidc"}}, "route": {"host": "kw.apps.example.com"},
	  "operator": {"enabled": false, "external": false}}`)
	k := kinds(objs)
	if k["CustomResourceDefinition"] != 0 || k["Deployment"] != 1 {
		t.Errorf("operator values were not forced: %v", k)
	}
	found := false
	for _, o := range objs {
		if o.GetKind() == "Route" {
			host, _, _ := unstructured.NestedString(o.Object, "spec", "host")
			found = host == "kw.apps.example.com"
		}
	}
	if !found {
		t.Error("route.host from the spec was not used")
	}
}

func TestOwnImageInTheSpecWins(t *testing.T) {
	vals, err := Values([]byte(`{"image": {"repository": "mirror.example/kweights", "tag": "1.0.0"}}`), ParseImage("ghcr.io/kweights/kweights:0.3.0"))
	if err != nil {
		t.Fatal(err)
	}
	img := vals["image"].(map[string]any)
	if img["repository"] != "mirror.example/kweights" || img["tag"] != "1.0.0" {
		t.Errorf("image = %v", img)
	}
}

func TestInvalidSettingsAreRejected(t *testing.T) {
	ch, err := LoadChart()
	if err != nil {
		t.Fatal(err)
	}
	vals, err := Values([]byte(`{"auth": {"mode": "magic"}}`), Image{})
	if err != nil {
		t.Fatal(err)
	}
	_, err = Render(ch, "kweights", "kweights", vals, nil)
	if err == nil || !strings.Contains(err.Error(), "invalid settings") {
		t.Fatalf("want an invalid settings error, got %v", err)
	}
	if _, err := Values([]byte(`[1,2]`), Image{}); err == nil {
		t.Error("a spec that is not an object must fail")
	}
}
