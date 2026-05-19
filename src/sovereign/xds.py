"""Envoy REST xDS server.

Speaks the four discovery endpoints (LDS, CDS, RDS, EDS) over POST/JSON.
Each request carries the data plane's current `version_info`; if our
freshly-built snapshot has the same hash, we return 304 to signal "no
change" (Envoy treats an empty discovery response the same way). On
change, we return a DiscoveryResponse with a unique nonce so the client
can ACK or NACK it.

Spec: https://www.envoyproxy.io/docs/envoy/latest/api-docs/xds_protocol
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, status

from osb.store import Store

from .snapshot import NodeSnapshot, snapshot
from .templates import Templates

_TYPE_URLS = {
    "listeners": "type.googleapis.com/envoy.config.listener.v3.Listener",
    "clusters":  "type.googleapis.com/envoy.config.cluster.v3.Cluster",
    "routes":    "type.googleapis.com/envoy.config.route.v3.RouteConfiguration",
    "endpoints": "type.googleapis.com/envoy.config.endpoint.v3.ClusterLoadAssignment",
}


def _resources_for(snap: NodeSnapshot, kind: str) -> list[dict[str, Any]]:
    return getattr(snap, kind)


def _discovery_response(snap: NodeSnapshot, kind: str) -> dict[str, Any]:
    version = snap.version_for(kind)
    return {
        "version_info": version,
        "resources": _resources_for(snap, kind),
        "type_url": _TYPE_URLS[kind],
        "nonce": secrets.token_hex(8),
        # control_plane is informational only — Envoy logs it.
        "control_plane": {"identifier": "sovereign"},
    }


def create_app(store: Store, templates: Templates | None = None) -> FastAPI:
    tpl = templates or Templates()
    app = FastAPI(title="Sovereign", version="0.1.0")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/debug/snapshot/{node_id}")
    def debug_snapshot(node_id: str):
        snap = snapshot(store, node_id, templates=tpl)
        return {
            kind: {
                "version": snap.version_for(kind),
                "count": len(_resources_for(snap, kind)),
            }
            for kind in _TYPE_URLS
        }

    @app.post("/v3/discovery:{kind}")
    async def discover(kind: str, request: Request, response: Response):
        if kind not in _TYPE_URLS:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown discovery kind: {kind}")

        body = await request.json()
        node_id = (body.get("node") or {}).get("id", "")
        client_version = body.get("version_info", "")
        error_detail = body.get("error_detail")
        response_nonce = body.get("response_nonce")
        if error_detail:
            # Envoy NACK — log and keep the previous version.
            print(f"sovereign: NACK from node={node_id} kind={kind} "
                  f"nonce={response_nonce} detail={error_detail}")

        snap = snapshot(store, node_id, templates=tpl)
        version = snap.version_for(kind)
        if client_version == version:
            response.status_code = status.HTTP_304_NOT_MODIFIED
            return None
        return _discovery_response(snap, kind)

    return app
