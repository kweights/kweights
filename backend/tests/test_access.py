import asyncio

from kweights.access import Access
from kweights.auth.base import make_user
from kweights.connections import KubernetesConnections, StaticConnections


def run(coro):
    return asyncio.run(coro)


def setup(kube, make_settings, **env):
    settings = make_settings(**env)
    for name in ("alpha", "beta", "gamma"):
        kube.add_project(name)
    return settings, Access(settings, kube, KubernetesConnections(settings, kube))


def test_projects_are_filtered_by_rbac(kube, make_settings):
    settings, access = setup(kube, make_settings)
    kube.grant("user:alice", "alpha", "edit")
    kube.grant("group:team", "beta", "admin")
    alice = make_user(settings, "alice", groups=["team"])

    result = {p.project.name: p for p in run(access.projects(alice))}
    assert set(result) == {"alpha", "beta"}
    assert result["alpha"].can_import and not result["alpha"].can_delete
    assert result["beta"].can_delete                                  # through the group

    bob = make_user(settings, "bob")
    assert run(access.projects(bob)) == []


def test_answers_are_cached_per_user(kube, make_settings):
    settings, access = setup(kube, make_settings, ACCESS_CACHE_SECONDS="60")
    kube.grant("user:alice", "alpha")
    alice = make_user(settings, "alice")

    async def twice():
        assert await access.can_import(alice, "alpha")
        calls = kube.sar_calls
        assert await access.can_import(alice, "alpha")
        return calls

    calls = run(twice())
    assert kube.sar_calls == calls                                     # second answer from the cache

    kube.revoke("user:alice", "alpha")
    access.forget("alice")
    assert not run(access.can_import(alice, "alpha"))


def test_cache_can_be_disabled(kube, make_settings):
    settings, access = setup(kube, make_settings, ACCESS_CACHE_SECONDS="0")
    kube.grant("user:alice", "alpha")
    alice = make_user(settings, "alice")
    assert run(access.can_import(alice, "alpha"))
    kube.revoke("user:alice", "alpha")
    assert not run(access.can_import(alice, "alpha"))


def test_cache_key_includes_groups(kube, make_settings):
    settings, access = setup(kube, make_settings)
    kube.grant("group:team", "alpha")
    assert not run(access.can_import(make_user(settings, "alice"), "alpha"))
    assert run(access.can_import(make_user(settings, "alice", groups=["team"]), "alpha"))


def test_static_mode_uses_admin_groups(make_settings):
    settings = make_settings(CONNECTIONS_SOURCE="static", S3_ENDPOINT="http://minio:9000", BUCKET_NAME="m",
                             AWS_ACCESS_KEY_ID="k", AWS_SECRET_ACCESS_KEY="s", ADMIN_GROUPS="hub-admins")
    access = Access(settings, None, StaticConnections(settings))
    user = make_user(settings, "alice", groups=["users"])
    admin = make_user(settings, "root", groups=["hub-admins"])
    [p] = run(access.projects(user))
    assert p.can_import and not p.can_delete
    [p] = run(access.projects(admin))
    assert p.can_delete


def test_many_projects_checked_concurrently(kube, make_settings):
    settings = make_settings()
    access = Access(settings, kube, KubernetesConnections(settings, kube))
    for i in range(40):                                                # more than the concurrency limit
        kube.add_project(f"p{i:02d}")
        if i % 2:
            kube.grant("user:alice", f"p{i:02d}")
    alice = make_user(settings, "alice")
    assert len(run(access.projects(alice))) == 20
    access.forget()
    assert len(run(access.projects(alice))) == 20                    # again, on a new event loop


def test_project_namespaces_limit(kube, make_settings):
    settings, access = setup(kube, make_settings, PROJECT_NAMESPACES="alpha")
    kube.grant("user:alice", "alpha", "admin")
    kube.grant("user:alice", "beta", "admin")
    alice = make_user(settings, "alice")
    assert [p.project.name for p in run(access.projects(alice))] == ["alpha"]
    assert not run(access.can_import(alice, "beta"))                  # RBAC allows it, the list does not
    assert not run(access.can_delete(alice, "beta"))
