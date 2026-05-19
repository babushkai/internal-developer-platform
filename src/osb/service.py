"""Broker service layer.

Sits between the HTTP layer and the storage/queue plumbing. Encodes the OSB
contract: idempotency on PUT, terminal-state checks on DELETE, async vs
sync responses. The HTTP layer (api.py) does nothing but translate between
these outcomes and OSB status codes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from . import catalog
from .models import OperationState
from .provisioners import make_credentials
from .queue import TaskQueue
from .store import AlreadyExists, Binding, Instance, Operation, Store, _params_hash


class Outcome(Enum):
    CREATED = "created"            # 201 — finished synchronously (we don't use this path, but the spec permits it)
    ACCEPTED = "accepted"          # 202 — async work scheduled
    EXISTS_IDENTICAL = "ok"        # 200 — provision called again with same params
    CONFLICT = "conflict"          # 409 — same id, different params
    GONE = "gone"                  # 410 — DELETE / GET on a vanished resource
    NOT_FOUND = "not_found"        # 404 — binding lookup miss
    BAD_REQUEST = "bad_request"    # 400 — catalog mismatch, missing params, etc.


@dataclass
class ServiceResult:
    outcome: Outcome
    operation: Operation | None = None
    instance: Instance | None = None
    binding: Binding | None = None
    credentials: dict[str, Any] | None = None
    message: str = ""


class BrokerService:
    def __init__(self, store: Store, queue: TaskQueue) -> None:
        self._store = store
        self._queue = queue

    # ---------- Provision ----------
    def provision(self, instance_id: str, service_id: str, plan_id: str,
                  params: dict[str, Any], accepts_incomplete: bool,
                  identity: dict[str, Any] | None = None) -> ServiceResult:
        if not catalog.is_valid(service_id, plan_id):
            return ServiceResult(Outcome.BAD_REQUEST, message="unknown service_id/plan_id")
        if not accepts_incomplete:
            # Per OSB spec, async-only brokers must refuse sync requests with 422.
            return ServiceResult(Outcome.BAD_REQUEST,
                                 message="this broker only supports asynchronous provisioning")

        new = Instance.new(instance_id, service_id, plan_id, params)
        try:
            self._store.create_instance(new)
        except AlreadyExists:
            existing = self._store.get_instance(instance_id)
            if existing is None:
                # Lost the race; treat as conflict.
                return ServiceResult(Outcome.CONFLICT, message="instance vanished mid-create")
            if (existing.service_id == service_id
                    and existing.plan_id == plan_id
                    and existing.params_hash == _params_hash(params)):
                # Same identity, same params. Return the in-flight or finished op.
                op = self._store.latest_operation(instance_id)
                return ServiceResult(Outcome.EXISTS_IDENTICAL, operation=op, instance=existing)
            return ServiceResult(Outcome.CONFLICT,
                                 message="instance_id already exists with different parameters")

        op = Operation.new(instance_id, "provision")
        self._store.put_operation(op)
        self._queue.send({
            "kind": "provision",
            "instance_id": instance_id,
            "operation_id": op.operation_id,
            "service_id": service_id,
            "plan_id": plan_id,
            "parameters": params,
            "identity": identity,
        })
        return ServiceResult(Outcome.ACCEPTED, operation=op, instance=new)

    # ---------- Deprovision ----------
    def deprovision(self, instance_id: str, service_id: str, plan_id: str,
                    accepts_incomplete: bool, identity: dict[str, Any] | None = None) -> ServiceResult:
        if not accepts_incomplete:
            return ServiceResult(Outcome.BAD_REQUEST,
                                 message="this broker only supports asynchronous deprovisioning")
        existing = self._store.get_instance(instance_id)
        if existing is None or existing.state == "deleted":
            return ServiceResult(Outcome.GONE)
        if existing.service_id != service_id or existing.plan_id != plan_id:
            return ServiceResult(Outcome.BAD_REQUEST,
                                 message="service_id/plan_id do not match provisioned instance")

        existing.state = "deleting"
        self._store.update_instance(existing)

        op = Operation.new(instance_id, "deprovision")
        self._store.put_operation(op)
        self._queue.send({
            "kind": "deprovision",
            "instance_id": instance_id,
            "operation_id": op.operation_id,
            "service_id": service_id,
            "plan_id": plan_id,
            "identity": identity,
        })
        return ServiceResult(Outcome.ACCEPTED, operation=op, instance=existing)

    # ---------- Last operation ----------
    def last_operation(self, instance_id: str, operation_id: str | None) -> ServiceResult:
        instance = self._store.get_instance(instance_id)
        op = (self._store.get_operation(instance_id, operation_id) if operation_id
              else self._store.latest_operation(instance_id))

        # OSB spec: after successful deprovision, GET last_operation must 410.
        if op is None:
            return ServiceResult(Outcome.GONE)
        if (op.kind == "deprovision"
                and op.state == OperationState.SUCCEEDED
                and (instance is None or instance.state == "deleted")):
            return ServiceResult(Outcome.GONE, operation=op)
        return ServiceResult(Outcome.ACCEPTED, operation=op, instance=instance)

    # ---------- Update (PATCH) ----------
    def update(self, instance_id: str, service_id: str, plan_id: str | None,
               params: dict[str, Any] | None, accepts_incomplete: bool,
               identity: dict[str, Any] | None = None) -> ServiceResult:
        if not accepts_incomplete:
            return ServiceResult(Outcome.BAD_REQUEST,
                                 message="this broker only supports asynchronous updates")
        instance = self._store.get_instance(instance_id)
        if instance is None or instance.state == "deleted":
            return ServiceResult(Outcome.GONE)
        if instance.service_id != service_id:
            return ServiceResult(Outcome.BAD_REQUEST, message="service_id mismatch")
        if instance.state not in {"ready", "updating"}:
            return ServiceResult(Outcome.BAD_REQUEST, message="instance is not in a stable state")

        new_plan = plan_id or instance.plan_id
        if not catalog.is_valid(service_id, new_plan):
            return ServiceResult(Outcome.BAD_REQUEST, message="unknown plan_id for service")
        if plan_id is not None and plan_id != instance.plan_id and not catalog.plan_updateable(service_id):
            return ServiceResult(Outcome.BAD_REQUEST, message="plan is not updateable")

        new_params = instance.parameters if params is None else {**instance.parameters, **params}
        new_hash = _params_hash(new_params)
        if new_plan == instance.plan_id and new_hash == instance.params_hash:
            # No-op update: spec allows 200 OK without queuing work.
            op = self._store.latest_operation(instance_id)
            return ServiceResult(Outcome.EXISTS_IDENTICAL, operation=op, instance=instance)

        instance.plan_id = new_plan
        instance.parameters = new_params
        instance.params_hash = new_hash
        instance.state = "updating"
        self._store.update_instance(instance)

        op = Operation.new(instance_id, "update")
        self._store.put_operation(op)
        self._queue.send({
            "kind": "update",
            "instance_id": instance_id,
            "operation_id": op.operation_id,
            "service_id": service_id,
            "plan_id": new_plan,
            "parameters": new_params,
            "identity": identity,
        })
        return ServiceResult(Outcome.ACCEPTED, operation=op, instance=instance)

    # ---------- Fetch instance ----------
    def fetch_instance(self, instance_id: str) -> ServiceResult:
        instance = self._store.get_instance(instance_id)
        if instance is None or instance.state == "deleted":
            return ServiceResult(Outcome.NOT_FOUND)
        if instance.state in {"creating", "updating", "deleting"}:
            return ServiceResult(Outcome.BAD_REQUEST,
                                 message="instance still has an operation in progress")
        return ServiceResult(Outcome.CREATED, instance=instance)

    # ---------- Bind ----------
    def bind(self, instance_id: str, binding_id: str, service_id: str, plan_id: str,
             params: dict[str, Any]) -> ServiceResult:
        instance = self._store.get_instance(instance_id)
        if instance is None or instance.state == "deleted":
            return ServiceResult(Outcome.BAD_REQUEST, message="instance does not exist")
        if instance.state != "ready":
            # Per OSB §6, bindings on not-yet-ready instances are 422; we surface as bad_request.
            return ServiceResult(Outcome.BAD_REQUEST, message="instance is not yet ready")

        existing = self._store.get_binding(instance_id, binding_id)
        creds = make_credentials(instance.service_id, {"attributes": instance.attributes})
        if existing is not None:
            if existing.credentials == creds:
                return ServiceResult(Outcome.EXISTS_IDENTICAL, binding=existing, credentials=creds)
            return ServiceResult(Outcome.CONFLICT, message="binding_id already exists")

        binding = Binding(instance_id=instance_id, binding_id=binding_id,
                          credentials=creds, state="ready",
                          service_id=service_id, plan_id=plan_id,
                          parameters=dict(params))
        try:
            self._store.create_binding(binding)
        except AlreadyExists:
            return ServiceResult(Outcome.CONFLICT, message="binding_id already exists")
        return ServiceResult(Outcome.CREATED, binding=binding, credentials=creds)

    # ---------- Fetch binding ----------
    def fetch_binding(self, instance_id: str, binding_id: str) -> ServiceResult:
        binding = self._store.get_binding(instance_id, binding_id)
        if binding is None:
            return ServiceResult(Outcome.NOT_FOUND)
        return ServiceResult(Outcome.CREATED, binding=binding, credentials=binding.credentials)

    # ---------- Unbind ----------
    def unbind(self, instance_id: str, binding_id: str) -> ServiceResult:
        existing = self._store.get_binding(instance_id, binding_id)
        if existing is None:
            return ServiceResult(Outcome.GONE)
        self._store.delete_binding(instance_id, binding_id)
        return ServiceResult(Outcome.CREATED)  # 200 OK for sync unbind
