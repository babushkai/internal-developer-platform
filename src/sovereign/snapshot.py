"""Build the per-Envoy-node view from the OSB store.

`snapshot(store, node)` returns a dict that's stable for a given store state
and Envoy node: identical inputs ⇒ identical bytes ⇒ identical version_info,
which is what makes Envoy's polling cheap and acks meaningful.

The OSB labels each instance with a `tier` parameter (defaults to "public").
The Envoy node sends its node.id, which we treat as the tier filter so a
single control plane can serve many fleets without leaking config.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from osb.store import Instance, Store


@dataclass(frozen=True)
class NodeSnapshot:
    listeners: list[dict[str, Any]]
    clusters:  list[dict[str, Any]]
    routes:    list[dict[str, Any]]
    endpoints: list[dict[str, Any]]

    def version_for(self, kind: str) -> str:
        body = getattr(self, kind)
        canon = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(canon).hexdigest()[:16]


def _belongs_to_node(instance: Instance, node_id: str) -> bool:
    tier = instance.parameters.get("tier") or instance.attributes.get("tier") or "public"
    # node_id == "all" means "everything" — handy for tests and local demos.
    return node_id in {"all", "", tier}


def _iter_ready_instances(store: Store) -> list[Instance]:
    """Walk *all* in-memory instances. For DynamoDB we rely on the same scan path."""
    out: list[Instance] = []
    if hasattr(store, "_instances"):  # InMemoryStore — direct dict for speed
        out.extend(i for i in store._instances.values() if i.state == "ready")
        return out
    # DynamoDB path — scan with a filter. Fine for the modest fleets this is sized for.
    table = getattr(store, "_table", None)
    if table is None:
        return out
    last_key = None
    while True:
        kwargs: dict[str, Any] = {"FilterExpression": "SK = :sk", "ExpressionAttributeValues": {":sk": "INSTANCE"}}
        if last_key:
            kwargs["ExclusiveStartKey"] = last_key
        resp = table.scan(**kwargs)
        for item in resp.get("Items", []):
            inst = store._item_to_i(item)  # type: ignore[attr-defined]
            if inst.state == "ready":
                out.append(inst)
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
    return out


def snapshot(store: Store, node_id: str, *, templates) -> NodeSnapshot:
    listeners: list[dict[str, Any]] = []
    clusters:  list[dict[str, Any]] = []
    routes:    list[dict[str, Any]] = []
    endpoints: list[dict[str, Any]] = []

    instances = [i for i in _iter_ready_instances(store) if _belongs_to_node(i, node_id)]
    # Deterministic order — important for version stability.
    instances.sort(key=lambda i: i.instance_id)

    for inst in instances:
        ctx = {
            "instance_id": inst.instance_id,
            "service_id": inst.service_id,
            "plan_id": inst.plan_id,
            "parameters": inst.parameters,
            "attributes": inst.attributes,
        }
        if inst.service_id == "svc-edge-lb":
            listeners.append(templates.render("lb_listener.json.j2", ctx))
            routes.append(templates.render("lb_route.json.j2", ctx))
            clusters.append(templates.render("lb_cluster.json.j2", ctx))
            endpoints.append(templates.render("lb_endpoint.json.j2", ctx))
        elif inst.service_id == "svc-edge-cdn":
            listeners.append(templates.render("cdn_listener.json.j2", ctx))
            routes.append(templates.render("cdn_route.json.j2", ctx))
            clusters.append(templates.render("cdn_cluster.json.j2", ctx))
        # edge-dns is data-plane invisible — nothing to render.

    return NodeSnapshot(listeners=listeners, clusters=clusters, routes=routes, endpoints=endpoints)
