// Package app installs the kweights web app from a KWeightsApp: it renders the Helm chart that
// the operator carries (a copy of deploy/helm/kweights, made by `make generate`) and applies it.
package app

import (
	"bytes"
	"embed"
	"encoding/json"
	"fmt"
	"io"
	"io/fs"
	"path"
	"sort"
	"strings"

	"helm.sh/helm/v4/pkg/chart/common"
	chartutil "helm.sh/helm/v4/pkg/chart/common/util"
	"helm.sh/helm/v4/pkg/chart/loader/archive"
	chart "helm.sh/helm/v4/pkg/chart/v2"
	"helm.sh/helm/v4/pkg/chart/v2/loader"
	"helm.sh/helm/v4/pkg/engine"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	utilyaml "k8s.io/apimachinery/pkg/util/yaml"
)

//go:embed all:chart
var chartFS embed.FS

// LoadChart reads the embedded chart.
func LoadChart() (*chart.Chart, error) {
	var files []*archive.BufferedFile
	err := fs.WalkDir(chartFS, "chart", func(p string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		data, err := chartFS.ReadFile(p)
		if err != nil {
			return err
		}
		files = append(files, &archive.BufferedFile{Name: strings.TrimPrefix(p, "chart/"), Data: data})
		return nil
	})
	if err != nil {
		return nil, err
	}
	return loader.LoadFiles(files)
}

// Image is a container image: repository plus tag or digest.
type Image struct {
	Repository, Tag, Digest string
}

// ParseImage splits "registry/repo:tag" or "registry/repo@sha256:...".
func ParseImage(ref string) Image {
	if i := strings.Index(ref, "@"); i >= 0 {
		return Image{Repository: ref[:i], Digest: ref[i+1:]}
	}
	if i := strings.LastIndex(ref, ":"); i > strings.LastIndex(ref, "/") {
		return Image{Repository: ref[:i], Tag: ref[i+1:]}
	}
	return Image{Repository: ref}
}

// Values merges the user's values (the KWeightsApp spec) with the values the operator sets:
// the web app creates KWeights that this operator runs, so the chart must not install another
// operator or the CRD. image: the web app image of the operator's own version (the importer
// image), unless the spec names an image repository.
func Values(spec []byte, webImage Image) (map[string]any, error) {
	vals := map[string]any{}
	if len(bytes.TrimSpace(spec)) > 0 {
		if err := json.Unmarshal(spec, &vals); err != nil {
			return nil, fmt.Errorf("spec: %w", err)
		}
		if vals == nil {
			vals = map[string]any{}
		}
	}
	op, _ := vals["operator"].(map[string]any)
	if op == nil {
		op = map[string]any{}
	}
	op["enabled"] = true
	op["external"] = true
	vals["operator"] = op

	img, _ := vals["image"].(map[string]any)
	if img == nil {
		img = map[string]any{}
	}
	if repo, _ := img["repository"].(string); repo == "" && webImage.Repository != "" {
		img["repository"] = webImage.Repository
		img["tag"] = webImage.Tag
		img["digest"] = webImage.Digest
	}
	vals["image"] = img
	return vals, nil
}

// Render renders the chart for a release (the KWeightsApp's name and namespace) and returns the
// objects, sorted by file name. The values are checked against the chart's values.schema.json.
// lookups is used by the chart's `lookup` calls (nil: they find nothing).
func Render(ch *chart.Chart, name, namespace string, vals map[string]any, lookups engine.ClientProvider) ([]*unstructured.Unstructured, error) {
	opts := common.ReleaseOptions{Name: name, Namespace: namespace, IsInstall: true, Revision: 1}
	top, err := chartutil.ToRenderValuesWithSchemaValidation(ch, vals, opts, nil, false)
	if err != nil {
		return nil, fmt.Errorf("invalid settings: %w", err)
	}
	var out map[string]string
	if lookups != nil {
		out, err = engine.RenderWithClientProvider(ch, top, lookups)
	} else {
		out, err = engine.Render(ch, top)
	}
	if err != nil {
		return nil, err
	}
	names := make([]string, 0, len(out))
	for n := range out {
		base := path.Base(n)
		if strings.HasSuffix(base, ".txt") || strings.HasPrefix(base, "_") {
			continue
		}
		names = append(names, n)
	}
	sort.Strings(names)
	var objs []*unstructured.Unstructured
	for _, n := range names {
		dec := utilyaml.NewYAMLOrJSONDecoder(strings.NewReader(out[n]), 4096)
		for {
			var m map[string]any
			if err := dec.Decode(&m); err != nil {
				if err == io.EOF {
					break
				}
				return nil, fmt.Errorf("%s: %w", n, err)
			}
			if len(m) == 0 {
				continue
			}
			objs = append(objs, &unstructured.Unstructured{Object: m})
		}
	}
	return objs, nil
}
