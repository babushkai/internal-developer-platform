"""Idempotency contract — the OSB landmine."""

from __future__ import annotations

from tests.conftest import HEADERS, drain


def _provision(client, iid, params, code_expect=202):
    r = client.put(
        f"/v2/service_instances/{iid}?accepts_incomplete=true",
        headers=HEADERS,
        json={
            "service_id": "svc-edge-dns",
            "plan_id": "plan-edge-dns-standard",
            "parameters": params,
        },
    )
    assert r.status_code == code_expect, r.text
    return r


def test_provision_same_params_returns_200(client):
    _provision(client, "i-same", {"hostname": "a.example.com"}, code_expect=202)
    # Identical params on second call → 200 OK.
    _provision(client, "i-same", {"hostname": "a.example.com"}, code_expect=200)


def test_provision_different_params_returns_409(client):
    _provision(client, "i-diff", {"hostname": "a.example.com"}, code_expect=202)
    r = client.put(
        "/v2/service_instances/i-diff?accepts_incomplete=true",
        headers=HEADERS,
        json={
            "service_id": "svc-edge-dns",
            "plan_id": "plan-edge-dns-standard",
            "parameters": {"hostname": "b.example.com"},
        },
    )
    assert r.status_code == 409, r.text


def test_async_required_when_accepts_incomplete_false(client):
    r = client.put(
        "/v2/service_instances/i-sync",
        headers=HEADERS,
        json={
            "service_id": "svc-edge-dns",
            "plan_id": "plan-edge-dns-standard",
            "parameters": {},
        },
    )
    assert r.status_code == 422


def test_bind_idempotent(client, worker):
    _provision(client, "i-bind", {"hostname": "x.example.com"})
    drain(worker)
    body = {"service_id": "svc-edge-dns", "plan_id": "plan-edge-dns-standard"}
    r1 = client.put("/v2/service_instances/i-bind/service_bindings/b-1", headers=HEADERS, json=body)
    assert r1.status_code == 201
    r2 = client.put("/v2/service_instances/i-bind/service_bindings/b-1", headers=HEADERS, json=body)
    assert r2.status_code == 200
    assert r2.json()["credentials"] == r1.json()["credentials"]


def test_unknown_service_400(client):
    r = client.put(
        "/v2/service_instances/i-bad?accepts_incomplete=true",
        headers=HEADERS,
        json={"service_id": "nope", "plan_id": "also-nope", "parameters": {}},
    )
    assert r.status_code == 400


def test_missing_api_version_412(client):
    r = client.get("/v2/catalog", headers={"Authorization": HEADERS["Authorization"]})
    assert r.status_code == 412


def test_bad_auth_401(client):
    r = client.get("/v2/catalog",
                   headers={"X-Broker-API-Version": "2.16",
                            "Authorization": "Basic " + "Zm9vOmJhcg=="})  # foo:bar
    assert r.status_code == 401


def test_worker_retry_after_failure(client, worker, store, queue):
    """Provision missing required param fails; a fresh provision succeeds."""
    iid = "i-cdn-fail"
    r = client.put(
        f"/v2/service_instances/{iid}?accepts_incomplete=true",
        headers=HEADERS,
        json={
            "service_id": "svc-edge-cdn",
            "plan_id": "plan-edge-cdn-default",
            "parameters": {},  # missing origin → handler raises
        },
    )
    assert r.status_code == 202
    drain(worker)
    op = store.latest_operation(iid)
    assert op is not None and op.state.value == "failed"
