"""Tests for the OSB endpoints added in scope-expansion:
PATCH update, fetch-instance, fetch-binding, catalog schemas, originating identity.
"""

from __future__ import annotations

import base64
import json

from tests.conftest import HEADERS, drain


def _provision(client, iid, params=None, *, service="svc-edge-dns",
               plan="plan-edge-dns-standard", code_expect=202):
    r = client.put(
        f"/v2/service_instances/{iid}?accepts_incomplete=true",
        headers=HEADERS,
        json={"service_id": service, "plan_id": plan, "parameters": params or {}},
    )
    assert r.status_code == code_expect, r.text
    return r


# ---------------- Update (PATCH) ----------------
def test_update_changes_params_async(client, worker):
    _provision(client, "i-up", {"hostname": "v1.example.com"})
    drain(worker)
    r = client.patch(
        "/v2/service_instances/i-up?accepts_incomplete=true",
        headers=HEADERS,
        json={"service_id": "svc-edge-dns",
              "parameters": {"hostname": "v2.example.com"}},
    )
    assert r.status_code == 202, r.text
    drain(worker)
    # Fetch confirms the new parameters
    r = client.get("/v2/service_instances/i-up", headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["parameters"]["hostname"] == "v2.example.com"


def test_update_noop_returns_200(client, worker):
    _provision(client, "i-noop", {"hostname": "a.example.com"})
    drain(worker)
    r = client.patch(
        "/v2/service_instances/i-noop?accepts_incomplete=true",
        headers=HEADERS,
        json={"service_id": "svc-edge-dns",
              "parameters": {"hostname": "a.example.com"}},
    )
    assert r.status_code == 200, r.text


def test_update_changes_plan(client, worker):
    _provision(client, "i-plan", {},
               service="svc-edge-lb", plan="plan-edge-lb-shared")
    drain(worker)
    r = client.patch(
        "/v2/service_instances/i-plan?accepts_incomplete=true",
        headers=HEADERS,
        json={"service_id": "svc-edge-lb", "plan_id": "plan-edge-lb-dedicated"},
    )
    assert r.status_code == 202, r.text
    drain(worker)
    r = client.get("/v2/service_instances/i-plan", headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["plan_id"] == "plan-edge-lb-dedicated"


def test_update_sync_required_422(client, worker):
    _provision(client, "i-sync2", {"hostname": "x.example.com"})
    drain(worker)
    r = client.patch(
        "/v2/service_instances/i-sync2",
        headers=HEADERS,
        json={"service_id": "svc-edge-dns",
              "parameters": {"hostname": "y.example.com"}},
    )
    assert r.status_code == 422


def test_update_unknown_instance_410(client):
    r = client.patch(
        "/v2/service_instances/missing?accepts_incomplete=true",
        headers=HEADERS,
        json={"service_id": "svc-edge-dns",
              "parameters": {"hostname": "x.example.com"}},
    )
    assert r.status_code == 410


# ---------------- Fetch instance ----------------
def test_fetch_instance_returns_full_record(client, worker):
    _provision(client, "i-fetch", {"hostname": "h.example.com", "ttl": 120})
    drain(worker)
    r = client.get("/v2/service_instances/i-fetch", headers=HEADERS)
    assert r.status_code == 200
    body = r.json()
    assert body["service_id"] == "svc-edge-dns"
    assert body["plan_id"] == "plan-edge-dns-standard"
    assert body["parameters"]["hostname"] == "h.example.com"
    assert body["parameters"]["ttl"] == 120


def test_fetch_instance_404(client):
    r = client.get("/v2/service_instances/nope", headers=HEADERS)
    assert r.status_code == 404


def test_fetch_instance_in_progress_returns_422(client):
    _provision(client, "i-inflight", {"hostname": "ifl.example.com"})
    # Without draining the worker, the instance is still "creating".
    r = client.get("/v2/service_instances/i-inflight", headers=HEADERS)
    assert r.status_code == 422


# ---------------- Fetch binding ----------------
def test_fetch_binding_returns_credentials(client, worker):
    _provision(client, "i-fb", {"hostname": "fb.example.com"})
    drain(worker)
    client.put(
        "/v2/service_instances/i-fb/service_bindings/bb",
        headers=HEADERS,
        json={"service_id": "svc-edge-dns", "plan_id": "plan-edge-dns-standard",
              "parameters": {"role": "reader"}},
    )
    r = client.get("/v2/service_instances/i-fb/service_bindings/bb", headers=HEADERS)
    assert r.status_code == 200
    body = r.json()
    assert body["credentials"]["hostname"] == "fb.example.com"
    assert body["parameters"] == {"role": "reader"}


def test_fetch_binding_404(client):
    r = client.get("/v2/service_instances/whatever/service_bindings/none", headers=HEADERS)
    assert r.status_code == 404


# ---------------- Schemas ----------------
def test_catalog_publishes_schemas(client):
    r = client.get("/v2/catalog", headers=HEADERS)
    body = r.json()
    plan = next(p for svc in body["services"] for p in svc["plans"]
                if p["id"] == "plan-edge-cdn-default")
    schema = plan["schemas"]["service_instance"]["create"]["parameters"]
    assert schema["type"] == "object"
    assert "origin" in schema["properties"]
    assert schema["required"] == ["origin"]
    update_schema = plan["schemas"]["service_instance"]["update"]["parameters"]
    assert update_schema["type"] == "object"


def test_catalog_advertises_retrievable_flags(client):
    r = client.get("/v2/catalog", headers=HEADERS)
    svc = next(s for s in r.json()["services"] if s["id"] == "svc-edge-dns")
    assert svc["instances_retrievable"] is True
    assert svc["bindings_retrievable"] is True
    assert svc["plan_updateable"] is True


# ---------------- Originating identity ----------------
def _identity_header(payload: dict, platform: str = "cloudfoundry") -> str:
    return f"{platform} {base64.b64encode(json.dumps(payload).encode()).decode()}"


def test_originating_identity_accepted(client):
    h = {**HEADERS, "X-Broker-API-Originating-Identity":
         _identity_header({"user_id": "u-1", "email": "alice@example.com"})}
    r = client.put(
        "/v2/service_instances/i-id?accepts_incomplete=true",
        headers=h,
        json={"service_id": "svc-edge-dns", "plan_id": "plan-edge-dns-standard",
              "parameters": {"hostname": "id.example.com"}},
    )
    assert r.status_code == 202


def test_originating_identity_malformed_400(client):
    bad = {**HEADERS, "X-Broker-API-Originating-Identity": "no-payload-after-platform"}
    r = client.get("/v2/catalog", headers=bad)
    # Catalog doesn't take identity, but ensure header validation runs on routes that do.
    # We bind the identity dependency at the route level, so trigger via PUT instead.
    bad_r = client.put(
        "/v2/service_instances/i-bad?accepts_incomplete=true",
        headers=bad,
        json={"service_id": "svc-edge-dns", "plan_id": "plan-edge-dns-standard"},
    )
    assert bad_r.status_code == 400


def test_originating_identity_unpadded_base64(client):
    # Identity payloads in the wild often omit '=' padding; the parser must cope.
    payload = base64.b64encode(b'{"user_id":"u-2"}').decode().rstrip("=")
    h = {**HEADERS, "X-Broker-API-Originating-Identity": f"k8s {payload}"}
    r = client.put(
        "/v2/service_instances/i-pad?accepts_incomplete=true",
        headers=h,
        json={"service_id": "svc-edge-dns", "plan_id": "plan-edge-dns-standard",
              "parameters": {"hostname": "pad.example.com"}},
    )
    assert r.status_code == 202
