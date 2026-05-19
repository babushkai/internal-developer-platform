"""FastAPI app — the HTTP face of the broker.

Maps Outcome enum from the service layer to OSB-compliant status codes.
The translation table is small and the only place HTTP semantics live; the
service layer is HTTP-agnostic.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from . import auth
from .catalog import CATALOG
from .identity import from_header as identity_from_header
from .models import (
    BindRequest,
    BindResponse,
    FetchBindingResponse,
    FetchInstanceResponse,
    LastOperationResponse,
    ProvisionRequest,
    ProvisionResponse,
    UpdateRequest,
    UpdateResponse,
)
from .service import BrokerService, Outcome

_basic = HTTPBasic()


def _auth(creds: HTTPBasicCredentials = Depends(_basic)) -> None:
    auth.check_credentials(creds)


def create_app(broker: BrokerService) -> FastAPI:
    app = FastAPI(title="Open Service Broker", version="2.16",
                  dependencies=[Depends(_auth), Depends(auth.check_api_version)])

    @app.get("/v2/catalog")
    def get_catalog():
        return CATALOG

    # ---------- Provision ----------
    @app.put("/v2/service_instances/{instance_id}")
    def provision(instance_id: str, body: ProvisionRequest, response: Response,
                  accepts_incomplete: bool = Query(False),
                  identity: dict[str, Any] | None = Depends(identity_from_header)):
        r = broker.provision(instance_id, body.service_id, body.plan_id,
                             body.parameters, accepts_incomplete, identity=identity)
        if r.outcome == Outcome.BAD_REQUEST:
            code = (status.HTTP_422_UNPROCESSABLE_ENTITY
                    if "asynchronous" in r.message
                    else status.HTTP_400_BAD_REQUEST)
            raise HTTPException(code, detail=r.message)
        if r.outcome == Outcome.CONFLICT:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=r.message)
        if r.outcome == Outcome.EXISTS_IDENTICAL:
            response.status_code = status.HTTP_200_OK
            return ProvisionResponse(operation=r.operation.operation_id if r.operation else None)
        response.status_code = status.HTTP_202_ACCEPTED
        return ProvisionResponse(operation=r.operation.operation_id)

    # ---------- Update (PATCH) ----------
    @app.patch("/v2/service_instances/{instance_id}")
    def update(instance_id: str, body: UpdateRequest, response: Response,
               accepts_incomplete: bool = Query(False),
               identity: dict[str, Any] | None = Depends(identity_from_header)):
        r = broker.update(instance_id, body.service_id, body.plan_id,
                          body.parameters, accepts_incomplete, identity=identity)
        if r.outcome == Outcome.GONE:
            raise HTTPException(status.HTTP_410_GONE)
        if r.outcome == Outcome.BAD_REQUEST:
            code = (status.HTTP_422_UNPROCESSABLE_ENTITY
                    if "asynchronous" in r.message or "updateable" in r.message
                    else status.HTTP_400_BAD_REQUEST)
            raise HTTPException(code, detail=r.message)
        if r.outcome == Outcome.EXISTS_IDENTICAL:
            response.status_code = status.HTTP_200_OK
            return UpdateResponse(operation=r.operation.operation_id if r.operation else None)
        response.status_code = status.HTTP_202_ACCEPTED
        return UpdateResponse(operation=r.operation.operation_id)

    # ---------- Deprovision ----------
    @app.delete("/v2/service_instances/{instance_id}")
    def deprovision(instance_id: str, response: Response,
                    service_id: str = Query(...), plan_id: str = Query(...),
                    accepts_incomplete: bool = Query(False),
                    identity: dict[str, Any] | None = Depends(identity_from_header)):
        r = broker.deprovision(instance_id, service_id, plan_id, accepts_incomplete, identity=identity)
        if r.outcome == Outcome.GONE:
            raise HTTPException(status.HTTP_410_GONE)
        if r.outcome == Outcome.BAD_REQUEST:
            code = (status.HTTP_422_UNPROCESSABLE_ENTITY
                    if "asynchronous" in r.message
                    else status.HTTP_400_BAD_REQUEST)
            raise HTTPException(code, detail=r.message)
        response.status_code = status.HTTP_202_ACCEPTED
        return {"operation": r.operation.operation_id}

    # ---------- Fetch instance ----------
    @app.get("/v2/service_instances/{instance_id}", response_model=FetchInstanceResponse)
    def fetch_instance(instance_id: str):
        r = broker.fetch_instance(instance_id)
        if r.outcome == Outcome.NOT_FOUND:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        if r.outcome == Outcome.BAD_REQUEST:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=r.message)
        assert r.instance is not None
        return FetchInstanceResponse(
            service_id=r.instance.service_id,
            plan_id=r.instance.plan_id,
            dashboard_url=r.instance.dashboard_url,
            parameters=r.instance.parameters,
        )

    # ---------- Last operation ----------
    @app.get("/v2/service_instances/{instance_id}/last_operation",
             response_model=LastOperationResponse)
    def last_operation(instance_id: str,
                       service_id: str | None = Query(None),
                       plan_id: str | None = Query(None),
                       operation: str | None = Query(None)):
        r = broker.last_operation(instance_id, operation)
        if r.outcome == Outcome.GONE:
            raise HTTPException(status.HTTP_410_GONE)
        assert r.operation is not None
        return LastOperationResponse(state=r.operation.state, description=r.operation.description)

    # ---------- Bind ----------
    @app.put("/v2/service_instances/{instance_id}/service_bindings/{binding_id}")
    def bind(instance_id: str, binding_id: str, body: BindRequest, response: Response,
             identity: dict[str, Any] | None = Depends(identity_from_header)):
        r = broker.bind(instance_id, binding_id, body.service_id, body.plan_id, body.parameters)
        if r.outcome == Outcome.BAD_REQUEST:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=r.message)
        if r.outcome == Outcome.CONFLICT:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=r.message)
        if r.outcome == Outcome.EXISTS_IDENTICAL:
            response.status_code = status.HTTP_200_OK
        else:
            response.status_code = status.HTTP_201_CREATED
        return BindResponse(credentials=r.credentials)

    # ---------- Fetch binding ----------
    @app.get("/v2/service_instances/{instance_id}/service_bindings/{binding_id}",
             response_model=FetchBindingResponse)
    def fetch_binding(instance_id: str, binding_id: str):
        r = broker.fetch_binding(instance_id, binding_id)
        if r.outcome == Outcome.NOT_FOUND:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        assert r.binding is not None
        return FetchBindingResponse(
            credentials=r.binding.credentials,
            parameters=r.binding.parameters or None,
        )

    # ---------- Unbind ----------
    @app.delete("/v2/service_instances/{instance_id}/service_bindings/{binding_id}")
    def unbind(instance_id: str, binding_id: str,
               service_id: str = Query(...), plan_id: str = Query(...),
               identity: dict[str, Any] | None = Depends(identity_from_header)):
        r = broker.unbind(instance_id, binding_id)
        if r.outcome == Outcome.GONE:
            raise HTTPException(status.HTTP_410_GONE)
        return {}

    return app
