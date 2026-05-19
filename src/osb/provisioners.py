"""Service-specific provisioners.

Each handler simulates what the corresponding edge platform team owns in
real Atlassian infra: writing a DNS record, allocating a tenant on the
shared LB control plane, declaring a CloudFront distribution, etc.

For this reference implementation, "doing the work" is a small sleep and a
synthesised set of attributes. The point is the *shape* of the contract:
sync handlers, deterministic output for the same inputs, exceptions
propagate as operation failures.
"""

from __future__ import annotations

import hashlib
import time
from typing import Any, Callable

ProvisionFn = Callable[[str, dict[str, Any]], dict[str, Any]]


def _id_from(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def _provision_dns(instance_id: str, params: dict[str, Any]) -> dict[str, Any]:
    hostname = params.get("hostname", f"{instance_id}.edge.example.com")
    time.sleep(0.05)
    return {
        "record_id": _id_from(instance_id, "dns", hostname),
        "hostname": hostname,
        "type": params.get("type", "A"),
        "ttl": params.get("ttl", 60),
    }


def _provision_lb(instance_id: str, params: dict[str, Any]) -> dict[str, Any]:
    time.sleep(0.05)
    return {
        "listener_arn": f"arn:aws:elasticloadbalancing:::listener/{_id_from(instance_id, 'lb')}",
        "target_group_arn": f"arn:aws:elasticloadbalancing:::targetgroup/{_id_from(instance_id, 'tg')}",
        "hostname": params.get("hostname", f"{instance_id}.lb.edge.example.com"),
    }


def _provision_cdn(instance_id: str, params: dict[str, Any]) -> dict[str, Any]:
    origin = params.get("origin")
    if not origin:
        raise ValueError("parameters.origin is required for edge-cdn")
    time.sleep(0.05)
    return {
        "distribution_id": _id_from(instance_id, "cdn", origin).upper(),
        "domain_name": f"d{_id_from(instance_id, 'cdn')}.cloudfront-like.example.net",
        "origin": origin,
    }


PROVISIONERS: dict[str, ProvisionFn] = {
    "svc-edge-dns": _provision_dns,
    "svc-edge-lb":  _provision_lb,
    "svc-edge-cdn": _provision_cdn,
}


def provision(service_id: str, instance_id: str, params: dict[str, Any]) -> dict[str, Any]:
    fn = PROVISIONERS.get(service_id)
    if fn is None:
        raise ValueError(f"unknown service_id: {service_id}")
    return fn(instance_id, params)


def deprovision(service_id: str, instance_id: str, attributes: dict[str, Any]) -> None:
    """Tear-down counterpart. Real systems revoke DNS, delete LBs, etc.
    Here we keep it explicit but cheap so the lifecycle is observable."""
    time.sleep(0.02)


def make_credentials(service_id: str, instance: dict[str, Any]) -> dict[str, Any]:
    """Credentials returned to a bound app."""
    attrs = instance.get("attributes", {})
    if service_id == "svc-edge-dns":
        return {"hostname": attrs.get("hostname")}
    if service_id == "svc-edge-lb":
        return {"hostname": attrs.get("hostname"), "listener_arn": attrs.get("listener_arn")}
    if service_id == "svc-edge-cdn":
        return {"domain_name": attrs.get("domain_name"), "distribution_id": attrs.get("distribution_id")}
    return {}
