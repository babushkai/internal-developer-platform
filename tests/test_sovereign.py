"""Sovereign control-plane tests.

Boots a Sovereign app against an in-memory OSB store seeded with ready
instances and exercises the four discovery endpoints.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from osb.store import Instance, InMemoryStore
from sovereign.snapshot import snapshot
from sovereign.templates import Templates
from sovereign.xds import create_app


def _seed_store() -> InMemoryStore:
    store = InMemoryStore()
    lb = Instance.new("lb-1", "svc-edge-lb", "plan-edge-lb-shared",
                      {"hostname": "app.example.com", "tier": "public",
                       "backends": [{"address": "10.0.0.1", "port": 8080},
                                    {"address": "10.0.0.2", "port": 8080}]})
    lb.attributes = {"hostname": "app.example.com",
                     "listener_arn": "arn:lb:1", "target_group_arn": "arn:tg:1"}
    lb.state = "ready"
    store.create_instance(lb)

    cdn = Instance.new("cdn-1", "svc-edge-cdn", "plan-edge-cdn-default",
                       {"origin": "https://app.example.com", "tier": "public"})
    cdn.attributes = {"distribution_id": "ABC123",
                      "domain_name": "abc.cloudfront-like.example.net",
                      "origin": "https://app.example.com"}
    cdn.state = "ready"
    store.create_instance(cdn)

    other = Instance.new("dns-1", "svc-edge-dns", "plan-edge-dns-standard",
                         {"hostname": "x.example.com", "tier": "internal"})
    other.state = "ready"
    store.create_instance(other)
    return store


def test_snapshot_filters_by_node_tier():
    store = _seed_store()
    snap_public = snapshot(store, "public", templates=Templates())
    # LB + CDN listeners + routes + clusters; LB also adds an endpoint.
    assert len(snap_public.listeners) == 2
    assert len(snap_public.routes) == 2
    assert len(snap_public.clusters) == 2
    assert len(snap_public.endpoints) == 1

    snap_internal = snapshot(store, "internal", templates=Templates())
    # edge-dns has no data-plane resources.
    assert snap_internal.listeners == []


def test_lds_returns_envoy_resources():
    store = _seed_store()
    app = create_app(store)
    with TestClient(app) as client:
        r = client.post("/v3/discovery:listeners",
                        json={"node": {"id": "public"}, "version_info": ""})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["type_url"].endswith("Listener")
        assert body["nonce"]
        assert len(body["resources"]) == 2

        # Listener names follow the templated convention.
        names = sorted(r["name"] for r in body["resources"])
        assert names == ["cdn-listener-cdn-1", "lb-listener-lb-1"]

        # ext_authz pointing at the auth service is wired into LB listeners.
        lb_listener = next(x for x in body["resources"] if x["name"].startswith("lb-"))
        filters = lb_listener["filter_chains"][0]["filters"][0]["typed_config"]["http_filters"]
        assert any(f["name"] == "envoy.filters.http.ext_authz" for f in filters)


def test_cds_rds_eds_round_trip():
    store = _seed_store()
    app = create_app(store)
    with TestClient(app) as client:
        for kind, expected in [("clusters", 2), ("routes", 2), ("endpoints", 1)]:
            r = client.post(f"/v3/discovery:{kind}",
                            json={"node": {"id": "public"}, "version_info": ""})
            assert r.status_code == 200, r.text
            assert len(r.json()["resources"]) == expected


def test_unchanged_version_returns_304():
    store = _seed_store()
    app = create_app(store)
    with TestClient(app) as client:
        first = client.post("/v3/discovery:clusters",
                            json={"node": {"id": "public"}, "version_info": ""}).json()
        # Re-query with the version we just got — should be 304.
        again = client.post("/v3/discovery:clusters",
                            json={"node": {"id": "public"},
                                  "version_info": first["version_info"]})
        assert again.status_code == 304


def test_endpoints_include_all_backends():
    store = _seed_store()
    app = create_app(store)
    with TestClient(app) as client:
        r = client.post("/v3/discovery:endpoints",
                        json={"node": {"id": "public"}, "version_info": ""})
        cla = r.json()["resources"][0]
        assert cla["cluster_name"] == "lb-eds-lb-1"
        endpoints = cla["endpoints"][0]["lb_endpoints"]
        assert len(endpoints) == 2
        addrs = {e["endpoint"]["address"]["socket_address"]["address"] for e in endpoints}
        assert addrs == {"10.0.0.1", "10.0.0.2"}


def test_unknown_kind_404():
    store = _seed_store()
    app = create_app(store)
    with TestClient(app) as client:
        r = client.post("/v3/discovery:secrets",
                        json={"node": {"id": "public"}, "version_info": ""})
        assert r.status_code == 404


def test_version_is_deterministic_for_same_state():
    store = _seed_store()
    snap1 = snapshot(store, "public", templates=Templates())
    snap2 = snapshot(store, "public", templates=Templates())
    assert snap1.version_for("clusters") == snap2.version_for("clusters")
    assert snap1.version_for("listeners") == snap2.version_for("listeners")


def test_version_changes_when_state_changes():
    store = _seed_store()
    v1 = snapshot(store, "public", templates=Templates()).version_for("listeners")

    new = Instance.new("lb-2", "svc-edge-lb", "plan-edge-lb-shared",
                       {"hostname": "two.example.com", "tier": "public"})
    new.attributes = {"hostname": "two.example.com"}
    new.state = "ready"
    store.create_instance(new)

    v2 = snapshot(store, "public", templates=Templates()).version_for("listeners")
    assert v1 != v2
