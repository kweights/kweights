# kweights operator. Run from this folder.

IMG ?= localhost/kweights-operator:dev
CONTROLLER_GEN = go tool controller-gen
CHART = ../deploy/helm/kweights

.PHONY: all generate fmt vet test build image bundle

all: generate fmt vet test build

## generate: deepcopy code, CRD and ClusterRole from the Go types and markers
generate:
	$(CONTROLLER_GEN) object:headerFile=hack/boilerplate.go.txt paths=./api/...
	$(CONTROLLER_GEN) crd:maxDescLen=400 paths=./api/... output:crd:dir=config/crd
	# The KWeightsApp controller renders this copy of the chart (go:embed needs it here).
	rm -rf internal/app/chart && cp -r $(CHART) internal/app/chart && rm -rf internal/app/chart/ci
	# Two ClusterRoles: the KWeight controller (also used by the Helm chart), and the extra
	# rights of the KWeightsApp controller, which installs the web app (OperatorHub only).
	$(CONTROLLER_GEN) rbac:roleName=kweights-operator paths=./cmd/... paths=./internal/controller/... \
		output:rbac:dir=config/rbac
	$(CONTROLLER_GEN) rbac:roleName=kweights-operator-app paths=./internal/app/... \
		output:rbac:dir=config/rbac/app
	# The Helm chart installs the same KWeight CRD and ClusterRole rules.
	cp config/crd/kweights.github.io_kweights.yaml $(CHART)/files/
	cp config/rbac/role.yaml $(CHART)/files/operator-role.yaml

fmt:
	gofmt -l -w .

vet:
	go vet ./...

test:
	go test ./...

build:
	go build -o bin/kweights-operator ./cmd

image:
	podman build -t $(IMG) .

## bundle: the OLM bundle in bundle/VERSION (make bundle VERSION=0.3.0 [REPLACES=0.2.9])
VERSION ?= 0.3.0
bundle:
	python3 hack/bundle.py $(VERSION) $(if $(REPLACES),--replaces $(REPLACES))
