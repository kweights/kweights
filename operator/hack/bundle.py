#!/usr/bin/env python3
"""Build the OLM bundle of the kweights operator.

Usage: python3 hack/bundle.py VERSION [--replaces PREVIOUS] [--out DIR] [--registry REGISTRY]

Writes DIR/VERSION/ (default DIR: bundle/) in the layout of the community catalog
(redhat-openshift-ecosystem/community-operators-prod, operators/kweights/VERSION/):

  manifests/kweights.clusterserviceversion.yaml   from olm/csv.yaml.in
  manifests/kweights.github.io_kweights*.yaml     the CRDs (config/crd, from `make generate`)
  metadata/annotations.yaml                        package, channel, OpenShift versions
  bundle.Dockerfile                                builds the bundle image

The permissions come from config/rbac/role.yaml and config/rbac/app/role.yaml, the icon from
brand/icon.svg, the oauth-proxy image from the chart's values.yaml. Run from operator/.
No dependencies beyond Python 3.
"""
import argparse
import base64
import datetime
import pathlib
import re
import shutil

HERE = pathlib.Path(__file__).resolve().parent.parent  # operator/
REPO = HERE.parent
PACKAGE, CHANNEL = "kweights", "alpha"
OPENSHIFT_VERSIONS = "v4.18"  # this version and later

ANNOTATIONS = {
    "operators.operatorframework.io.bundle.mediatype.v1": "registry+v1",
    "operators.operatorframework.io.bundle.manifests.v1": "manifests/",
    "operators.operatorframework.io.bundle.metadata.v1": "metadata/",
    "operators.operatorframework.io.bundle.package.v1": PACKAGE,
    "operators.operatorframework.io.bundle.channels.v1": CHANNEL,
    "operators.operatorframework.io.bundle.channel.default.v1": CHANNEL,
    "com.redhat.openshift.versions": OPENSHIFT_VERSIONS,
}


def rules(indent: int) -> str:
    """The rules of both generated ClusterRoles (KWeight and KWeightsApp controllers), indented
    for the CSV."""
    lines = []
    for role in ("config/rbac/role.yaml", "config/rbac/app/role.yaml"):
        text = (HERE / role).read_text()
        lines += text.split("\nrules:\n", 1)[1].rstrip("\n").split("\n")
    return "\n".join(" " * indent + line if line else line for line in lines)


def oauth_proxy_image() -> str:
    """auth.openshift.image of the chart (the oauth-proxy): repository@digest (or :tag)."""
    values = (REPO / "deploy/helm/kweights/values.yaml").read_text()
    block = values.split("\n  openshift:\n", 1)[1]
    repo = re.search(r"repository:\s*(\S+)", block).group(1)
    digest = re.search(r"digest:\s*\"?([^\s\"]*)", block).group(1)
    tag = re.search(r"tag:\s*\"?([^\s\"]*)", block).group(1)
    return f"{repo}@{digest}" if digest else f"{repo}:{tag}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("version", help="for example 0.3.0 (no leading v)")
    ap.add_argument("--replaces", help="the previous version in the channel, for example 0.3.0")
    ap.add_argument("--out", default=str(HERE / "bundle"))
    ap.add_argument("--registry", default="ghcr.io/kweights")
    a = ap.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", a.version):
        ap.error("VERSION must look like 0.3.0")

    csv = (HERE / "olm/csv.yaml.in").read_text()
    values = {
        "VERSION": a.version,
        "CREATED": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "OPERATOR_IMAGE": f"{a.registry}/kweights-operator:{a.version}",
        "IMPORTER_IMAGE": f"{a.registry}/kweights:{a.version}",
        "ICON": base64.b64encode((REPO / "brand/icon.svg").read_bytes()).decode(),
        "REPLACES": f"  replaces: kweights.v{a.replaces}\n" if a.replaces else "",
        "RULES": rules(12),
        "OAUTH_PROXY_IMAGE": oauth_proxy_image(),
    }
    for key, value in values.items():
        csv = csv.replace(f"@{key}@", value)
    left = re.findall(r"@[A-Z_]+@", csv)
    if left:
        raise SystemExit(f"unfilled placeholders: {left}")

    out = pathlib.Path(a.out) / a.version
    if out.exists():
        shutil.rmtree(out)
    (out / "manifests").mkdir(parents=True)
    (out / "metadata").mkdir()
    (out / "manifests/kweights.clusterserviceversion.yaml").write_text(csv)
    for crd in ("kweights.github.io_kweights.yaml", "kweights.github.io_kweightsapps.yaml"):
        shutil.copy(HERE / "config/crd" / crd, out / "manifests/")
    (out / "metadata/annotations.yaml").write_text(
        "annotations:\n" + "".join(f'  {k}: "{v}"\n' for k, v in ANNOTATIONS.items()))
    (out / "bundle.Dockerfile").write_text(
        "FROM scratch\n" + "".join(f'LABEL {k}="{v}"\n' for k, v in ANNOTATIONS.items())
        + "COPY manifests /manifests/\nCOPY metadata /metadata/\n")
    print(out)


if __name__ == "__main__":
    main()
