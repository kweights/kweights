# kweights operator. Run from this folder.

IMG ?= localhost/kweights-operator:dev
CONTROLLER_GEN = go tool controller-gen
CHART = ../deploy/helm/kweights

.PHONY: all generate fmt vet test build image bundle

all: generate fmt vet test build

## generate: deepcopy code, CRD and ClusterRole from the Go types and markers
generate:
	$(CONTROLLER_GEN) object:headerFile=hack/boilerplate.go.txt paths=./api/...
	$(CONTROLLER_GEN) rbac:roleName=kweights-operator crd:maxDescLen=400 paths=./... \
		output:crd:dir=config/crd output:rbac:dir=config/rbac
	# The Helm chart installs the same CRD and ClusterRole rules.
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
