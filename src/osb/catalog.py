"""Static service catalog with JSON Schemas (OSB §2.2 schemas object).

Mirrors the resource types Vasilios called out in the video: DNS records,
load balancers, CDN distributions, edge routing rules.
"""

from __future__ import annotations

_DNS_PARAMS_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {
        "hostname": {"type": "string", "format": "hostname"},
        "type": {"type": "string", "enum": ["A", "AAAA", "CNAME"], "default": "A"},
        "ttl":  {"type": "integer", "minimum": 30, "maximum": 86400, "default": 60},
    },
    "additionalProperties": False,
}

_LB_PARAMS_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {
        "hostname": {"type": "string", "format": "hostname"},
    },
    "additionalProperties": False,
}

_CDN_PARAMS_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "required": ["origin"],
    "properties": {
        "origin": {"type": "string", "format": "uri"},
        "cache_ttl": {"type": "integer", "minimum": 0, "default": 60},
    },
    "additionalProperties": False,
}

_BIND_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {},
    "additionalProperties": True,
}


def _schemas(create_schema: dict, update_schema: dict | None = None) -> dict:
    return {
        "service_instance": {
            "create": {"parameters": create_schema},
            "update": {"parameters": update_schema or create_schema},
        },
        "service_binding": {
            "create": {"parameters": _BIND_SCHEMA},
        },
    }


CATALOG: dict = {
    "services": [
        {
            "id": "svc-edge-dns",
            "name": "edge-dns",
            "description": "Public DNS record managed by the edge platform.",
            "bindable": True,
            "plan_updateable": True,
            "instances_retrievable": True,
            "bindings_retrievable": True,
            "tags": ["dns", "edge"],
            "plans": [
                {
                    "id": "plan-edge-dns-standard",
                    "name": "standard",
                    "description": "Single A/AAAA record with sensible TTL.",
                    "free": True,
                    "schemas": _schemas(_DNS_PARAMS_SCHEMA),
                },
            ],
        },
        {
            "id": "svc-edge-lb",
            "name": "edge-loadbalancer",
            "description": "Internet-facing L7 load balancer with TLS termination.",
            "bindable": True,
            "plan_updateable": True,
            "instances_retrievable": True,
            "bindings_retrievable": True,
            "tags": ["lb", "edge", "tls"],
            "plans": [
                {
                    "id": "plan-edge-lb-shared",
                    "name": "shared",
                    "description": "Shared LB tenant; one listener, one target group.",
                    "free": True,
                    "schemas": _schemas(_LB_PARAMS_SCHEMA),
                },
                {
                    "id": "plan-edge-lb-dedicated",
                    "name": "dedicated",
                    "description": "Dedicated LB; separate listener and capacity pool.",
                    "free": False,
                    "schemas": _schemas(_LB_PARAMS_SCHEMA),
                },
            ],
        },
        {
            "id": "svc-edge-cdn",
            "name": "edge-cdn",
            "description": "CloudFront-style CDN distribution with WAF + cache rules.",
            "bindable": True,
            "plan_updateable": True,
            "instances_retrievable": True,
            "bindings_retrievable": True,
            "tags": ["cdn", "edge", "cache"],
            "plans": [
                {
                    "id": "plan-edge-cdn-default",
                    "name": "default",
                    "description": "Single origin, default cache behaviour.",
                    "free": True,
                    "schemas": _schemas(_CDN_PARAMS_SCHEMA),
                },
            ],
        },
    ]
}


_PLAN_TO_SERVICE: dict[str, str] = {
    plan["id"]: svc["id"]
    for svc in CATALOG["services"]
    for plan in svc["plans"]
}

_SERVICE_BY_ID: dict[str, dict] = {svc["id"]: svc for svc in CATALOG["services"]}


def is_valid(service_id: str, plan_id: str) -> bool:
    return _PLAN_TO_SERVICE.get(plan_id) == service_id


def service_name(service_id: str) -> str | None:
    svc = _SERVICE_BY_ID.get(service_id)
    return svc["name"] if svc else None


def plan_updateable(service_id: str) -> bool:
    svc = _SERVICE_BY_ID.get(service_id)
    return bool(svc and svc.get("plan_updateable"))


def get_schema(service_id: str, plan_id: str, *, kind: str) -> dict | None:
    """kind ∈ {"create","update","bind"}."""
    svc = _SERVICE_BY_ID.get(service_id)
    if not svc:
        return None
    plan = next((p for p in svc["plans"] if p["id"] == plan_id), None)
    if not plan:
        return None
    schemas = plan.get("schemas", {})
    if kind == "bind":
        return schemas.get("service_binding", {}).get("create", {}).get("parameters")
    return schemas.get("service_instance", {}).get(kind, {}).get("parameters")
