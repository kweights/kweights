package app

import (
	"helm.sh/helm/v4/pkg/engine"
	"k8s.io/apimachinery/pkg/api/meta"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/client-go/dynamic"
)

// Lookups serves the chart's `lookup` calls with the operator's own client.
type Lookups struct {
	Dynamic dynamic.Interface
	Mapper  meta.RESTMapper
}

var _ engine.ClientProvider = Lookups{}

// GetClientFor returns the client of a kind and whether it is namespaced.
func (l Lookups) GetClientFor(apiVersion, kind string) (dynamic.NamespaceableResourceInterface, bool, error) {
	gv, err := schema.ParseGroupVersion(apiVersion)
	if err != nil {
		return nil, false, err
	}
	m, err := l.Mapper.RESTMapping(gv.WithKind(kind).GroupKind(), gv.Version)
	if err != nil {
		return nil, false, err
	}
	return l.Dynamic.Resource(m.Resource), m.Scope.Name() == meta.RESTScopeNameNamespace, nil
}
