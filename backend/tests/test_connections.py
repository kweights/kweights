import asyncio

import pytest

from kweights.connections import (
    Buckets,
    ConnectionNotFound,
    KubernetesConnections,
    StaticConnections,
    normalise_endpoint,
    parse_secret,
)


def run(coro):
    return asyncio.run(coro)


def test_parse_s3_connection(kube):
    kube.add_s3_connection("team-a", "models-s3", bucket="llm", display_name="LLM bucket",
                           endpoint="s3.openshift-storage.svc:443")
    conn, creds = parse_secret(kube.secrets[("team-a", "models-s3")], ("s3",))
    assert conn.id == "team-a/models-s3"
    assert conn.display_name == "LLM bucket"
    assert conn.bucket == "llm"
    assert conn.endpoint == "https://s3.openshift-storage.svc:443"      # scheme added
    assert conn.problem is None
    assert (creds.access_key, creds.secret_key) == ("key", "secret")
    # Keys never appear in what the browser gets, nor in repr() (logs).
    assert "secret" not in str(conn.as_dict()).replace("secret_key", "")
    assert "secret" not in repr(creds)


def test_older_annotation_is_accepted(kube):
    kube.add_s3_connection("p", "old", annotation="opendatahub.io/connection-type")
    assert parse_secret(kube.secrets[("p", "old")], ("s3",)) is not None


def test_other_dashboard_secrets_are_ignored(kube):
    kube.add_secret("p", "dashboard-dspa-secret", {"AWS_ACCESS_KEY_ID": "x"}, {})       # no type annotation
    kube.add_secret("p", "uri", {"URI": "https://x"}, {"opendatahub.io/connection-type-ref": "uri-v1"})
    assert parse_secret(kube.secrets[("p", "dashboard-dspa-secret")], ("s3",)) is None
    assert parse_secret(kube.secrets[("p", "uri")], ("s3",)) is None


def test_connection_without_bucket_is_listed_but_not_usable(kube, make_settings):
    kube.add_project("p")
    kube.add_s3_connection("p", "nobucket", bucket="")
    source = KubernetesConnections(make_settings(), kube)
    [conn] = run(source.connections("p"))
    assert conn.as_dict()["usable"] is False and "bucket" in conn.problem
    with pytest.raises(ConnectionNotFound, match="bucket"):
        run(Buckets(make_settings(), source).open("p", "nobucket"))


def test_projects_follow_the_dashboard_label(kube, make_settings):
    kube.add_project("b-proj", "Beta")
    kube.add_project("a-proj", "Alpha")
    kube.add_project("plain", dashboard=False)
    kube.namespaces["b-proj"]["metadata"]["deletionTimestamp"] = "2026-12-01T00:00:00Z"
    projects = run(KubernetesConnections(make_settings(), kube).projects())
    assert [(p.name, p.display_name) for p in projects] == [("a-proj", "Alpha")]


def test_resolve_missing_connection(kube, make_settings):
    source = KubernetesConnections(make_settings(), kube)
    with pytest.raises(ConnectionNotFound):
        run(source.resolve("p", "nope"))
    kube.add_secret("p", "uri", {"URI": "x"}, {"opendatahub.io/connection-type-ref": "uri-v1"})
    with pytest.raises(ConnectionNotFound, match="not an S3 connection"):
        run(source.resolve("p", "uri"))


def test_bucket_cache_follows_resource_version(kube, make_settings):
    kube.add_project("p")
    kube.add_s3_connection("p", "c", version="1")
    buckets = Buckets(make_settings(), KubernetesConnections(make_settings(), kube))
    first = run(buckets.open("p", "c"))
    assert run(buckets.open("p", "c")) is first
    kube.add_s3_connection("p", "c", version="2")          # keys rotated in the dashboard
    second = run(buckets.open("p", "c"))
    assert second is not first and second.connection.version == "2"


def test_static_source(make_settings):
    settings = make_settings(CONNECTIONS_SOURCE="static", S3_ENDPOINT="http://minio:9000", BUCKET_NAME="models",
                             AWS_ACCESS_KEY_ID="k", AWS_SECRET_ACCESS_KEY="s")
    source = StaticConnections(settings)
    [project] = run(source.projects())
    [conn] = run(source.connections(project.name))
    assert conn.bucket == "models" and conn.endpoint == "http://minio:9000"
    assert run(source.connections("elsewhere")) == []
    with pytest.raises(ConnectionNotFound):
        run(source.resolve(project.name, "other"))


def test_normalise_endpoint():
    assert normalise_endpoint(" https://s3.example.com/ ") == "https://s3.example.com"
    assert normalise_endpoint("http://minio:9000") == "http://minio:9000"
    assert normalise_endpoint("") == ""
