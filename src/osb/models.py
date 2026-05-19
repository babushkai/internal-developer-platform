"""Pydantic models mirroring the Open Service Broker API v2.16 wire format.

Only the subset the broker actually implements is modelled. Update (PATCH),
fetch-instance, fetch-binding, schemas, and originating-identity are
intentionally omitted — see README "Scope".
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class OperationState(str, Enum):
    IN_PROGRESS = "in progress"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class _OSBModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class ProvisionRequest(_OSBModel):
    service_id: str
    plan_id: str
    organization_guid: str | None = None
    space_guid: str | None = None
    context: dict[str, Any] | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)


class ProvisionResponse(_OSBModel):
    operation: str | None = None
    dashboard_url: str | None = None


class UpdatePreviousValues(_OSBModel):
    plan_id: str | None = None
    service_id: str | None = None
    organization_id: str | None = None
    space_id: str | None = None
    maintenance_info: dict[str, Any] | None = None


class UpdateRequest(_OSBModel):
    service_id: str
    plan_id: str | None = None
    parameters: dict[str, Any] | None = None
    previous_values: UpdatePreviousValues | None = None
    context: dict[str, Any] | None = None
    maintenance_info: dict[str, Any] | None = None


class UpdateResponse(_OSBModel):
    operation: str | None = None
    dashboard_url: str | None = None


class BindRequest(_OSBModel):
    service_id: str
    plan_id: str
    app_guid: str | None = None
    bind_resource: dict[str, Any] | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] | None = None


class BindResponse(_OSBModel):
    operation: str | None = None
    credentials: dict[str, Any] | None = None


class FetchInstanceResponse(_OSBModel):
    service_id: str | None = None
    plan_id: str | None = None
    dashboard_url: str | None = None
    parameters: dict[str, Any] | None = None


class FetchBindingResponse(_OSBModel):
    credentials: dict[str, Any] | None = None
    parameters: dict[str, Any] | None = None
    syslog_drain_url: str | None = None
    route_service_url: str | None = None
    volume_mounts: list[dict[str, Any]] | None = None
    endpoints: list[dict[str, Any]] | None = None


class LastOperationResponse(_OSBModel):
    state: OperationState
    description: str | None = None


class ErrorResponse(_OSBModel):
    error: str | None = None
    description: str
