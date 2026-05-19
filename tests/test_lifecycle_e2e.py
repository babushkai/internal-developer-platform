"""End-to-end lifecycle: catalog → provision → poll → bind → unbind → deprovision → 410.

This is the test the system has to pass. If it doesn't, nothing else matters.
"""

from __future__ import annotations

from tests.conftest import HEADERS, drain


def test_full_lifecycle(client, worker):
    # 1. Catalog
    r = client.get("/v2/catalog", headers=HEADERS)
    assert r.status_code == 200, r.text
    catalog = r.json()
    assert any(s["id"] == "svc-edge-cdn" for s in catalog["services"])

    # 2. Provision (async)
    iid, bid = "inst-1", "bind-1"
    r = client.put(
        f"/v2/service_instances/{iid}?accepts_incomplete=true",
        headers=HEADERS,
        json={
            "service_id": "svc-edge-cdn",
            "plan_id": "plan-edge-cdn-default",
            "parameters": {"origin": "https://app.example.com"},
        },
    )
    assert r.status_code == 202, r.text
    op_id = r.json()["operation"]

    # 3. Poll — initially in progress
    r = client.get(
        f"/v2/service_instances/{iid}/last_operation",
        params={"operation": op_id},
        headers=HEADERS,
    )
    assert r.status_code == 200
    assert r.json()["state"] == "in progress"

    # 4. Worker drains
    assert drain(worker) >= 1

    # 5. Poll — now succeeded
    r = client.get(
        f"/v2/service_instances/{iid}/last_operation",
        params={"operation": op_id},
        headers=HEADERS,
    )
    assert r.status_code == 200
    assert r.json()["state"] == "succeeded"

    # 6. Bind
    r = client.put(
        f"/v2/service_instances/{iid}/service_bindings/{bid}",
        headers=HEADERS,
        json={"service_id": "svc-edge-cdn", "plan_id": "plan-edge-cdn-default"},
    )
    assert r.status_code == 201, r.text
    creds = r.json()["credentials"]
    assert creds["distribution_id"]
    assert creds["domain_name"].endswith(".cloudfront-like.example.net")

    # 7. Unbind
    r = client.delete(
        f"/v2/service_instances/{iid}/service_bindings/{bid}"
        f"?service_id=svc-edge-cdn&plan_id=plan-edge-cdn-default",
        headers=HEADERS,
    )
    assert r.status_code == 200, r.text

    # 8. Deprovision
    r = client.delete(
        f"/v2/service_instances/{iid}"
        f"?service_id=svc-edge-cdn&plan_id=plan-edge-cdn-default&accepts_incomplete=true",
        headers=HEADERS,
    )
    assert r.status_code == 202, r.text
    drain(worker)

    # 9. Last operation after deprovision → 410
    r = client.get(
        f"/v2/service_instances/{iid}/last_operation",
        headers=HEADERS,
    )
    assert r.status_code == 410

    # 10. Subsequent deprovision → 410
    r = client.delete(
        f"/v2/service_instances/{iid}"
        f"?service_id=svc-edge-cdn&plan_id=plan-edge-cdn-default&accepts_incomplete=true",
        headers=HEADERS,
    )
    assert r.status_code == 410
