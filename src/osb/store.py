"""State store.

Holds three record kinds keyed by instance_id:
  - Instance:  the provisioned service instance (service_id, plan_id, params hash)
  - Operation: an in-flight or terminal async operation
  - Binding:   credentials/handle returned to a bound app

The Store interface is small on purpose — the conditional-put on instances
is the only non-trivial primitive (it's what makes idempotency safe under
concurrent retries).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Protocol


def _floats_to_decimal(obj: Any) -> Any:
    """DynamoDB rejects native floats. Walk a dict/list and replace them with Decimal."""
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: _floats_to_decimal(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_floats_to_decimal(v) for v in obj]
    return obj


def _to_float(x: Any) -> float:
    return float(x) if isinstance(x, Decimal) else x

from .models import OperationState


def _params_hash(params: dict[str, Any]) -> str:
    payload = json.dumps(params, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(payload).hexdigest()


@dataclass
class Instance:
    instance_id: str
    service_id: str
    plan_id: str
    params_hash: str
    state: str  # "creating" | "ready" | "updating" | "deleting" | "deleted"
    parameters: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    dashboard_url: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def new(cls, instance_id: str, service_id: str, plan_id: str, params: dict[str, Any]) -> "Instance":
        return cls(
            instance_id=instance_id,
            service_id=service_id,
            plan_id=plan_id,
            params_hash=_params_hash(params),
            state="creating",
            parameters=dict(params),
        )


@dataclass
class Operation:
    instance_id: str
    operation_id: str
    kind: str  # "provision" | "deprovision" | "bind" | "unbind"
    state: OperationState
    description: str = ""
    updated_at: float = field(default_factory=time.time)

    @classmethod
    def new(cls, instance_id: str, kind: str) -> "Operation":
        return cls(
            instance_id=instance_id,
            operation_id=uuid.uuid4().hex,
            kind=kind,
            state=OperationState.IN_PROGRESS,
            description=f"{kind} accepted",
        )


@dataclass
class Binding:
    instance_id: str
    binding_id: str
    credentials: dict[str, Any]
    state: str  # "ready" | "deleted"
    service_id: str = ""
    plan_id: str = ""
    parameters: dict[str, Any] = field(default_factory=dict)


class AlreadyExists(Exception):
    """Raised when a conditional put detects an existing distinct record."""


class Store(Protocol):
    # Instances
    def get_instance(self, instance_id: str) -> Instance | None: ...
    def create_instance(self, instance: Instance) -> None:
        """Conditional create — raise AlreadyExists if any row exists for this id."""
    def update_instance(self, instance: Instance) -> None: ...
    def delete_instance(self, instance_id: str) -> None: ...

    # Operations
    def get_operation(self, instance_id: str, operation_id: str) -> Operation | None: ...
    def put_operation(self, op: Operation) -> None: ...
    def latest_operation(self, instance_id: str) -> Operation | None: ...

    # Bindings
    def get_binding(self, instance_id: str, binding_id: str) -> Binding | None: ...
    def create_binding(self, binding: Binding) -> None:
        """Conditional create — raise AlreadyExists if a different binding exists."""
    def delete_binding(self, instance_id: str, binding_id: str) -> None: ...


class InMemoryStore:
    """Thread-safe in-memory store. Sufficient for tests, demos, and small fleets."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._instances: dict[str, Instance] = {}
        self._ops: dict[tuple[str, str], Operation] = {}
        self._latest_op: dict[str, Operation] = {}
        self._bindings: dict[tuple[str, str], Binding] = {}

    def get_instance(self, instance_id: str) -> Instance | None:
        with self._lock:
            return self._instances.get(instance_id)

    def create_instance(self, instance: Instance) -> None:
        with self._lock:
            if instance.instance_id in self._instances:
                raise AlreadyExists(instance.instance_id)
            self._instances[instance.instance_id] = instance

    def update_instance(self, instance: Instance) -> None:
        with self._lock:
            self._instances[instance.instance_id] = instance

    def delete_instance(self, instance_id: str) -> None:
        with self._lock:
            self._instances.pop(instance_id, None)

    def get_operation(self, instance_id: str, operation_id: str) -> Operation | None:
        with self._lock:
            return self._ops.get((instance_id, operation_id))

    def put_operation(self, op: Operation) -> None:
        with self._lock:
            op.updated_at = time.time()
            self._ops[(op.instance_id, op.operation_id)] = op
            self._latest_op[op.instance_id] = op

    def latest_operation(self, instance_id: str) -> Operation | None:
        with self._lock:
            return self._latest_op.get(instance_id)

    def get_binding(self, instance_id: str, binding_id: str) -> Binding | None:
        with self._lock:
            return self._bindings.get((instance_id, binding_id))

    def create_binding(self, binding: Binding) -> None:
        with self._lock:
            key = (binding.instance_id, binding.binding_id)
            if key in self._bindings:
                raise AlreadyExists(binding.binding_id)
            self._bindings[key] = binding

    def delete_binding(self, instance_id: str, binding_id: str) -> None:
        with self._lock:
            self._bindings.pop((instance_id, binding_id), None)


class DynamoDBStore:
    """Single-table DynamoDB store.

    Schema:
      PK = instance_id
      SK = "INSTANCE" | "OP#<operation_id>" | "BINDING#<binding_id>" | "LATEST_OP"

    Conditional creates use ConditionExpression="attribute_not_exists(PK)"
    so retries are safe and concurrent duplicate provisions produce a
    deterministic AlreadyExists.
    """

    def __init__(self, table_name: str, *, dynamodb_resource=None) -> None:
        import boto3  # local import — keeps boto3 off the hot path of in-memory tests
        self._table_name = table_name
        self._dynamodb = dynamodb_resource or boto3.resource("dynamodb")
        self._table = self._dynamodb.Table(table_name)

    # ---- helpers ----
    @staticmethod
    def _i_to_item(i: Instance) -> dict:
        item = asdict(i)
        item["PK"] = i.instance_id
        item["SK"] = "INSTANCE"
        return _floats_to_decimal(item)

    @staticmethod
    def _item_to_i(item: dict) -> Instance:
        keys = {f.name for f in Instance.__dataclass_fields__.values()}
        data = {k: item[k] for k in keys if k in item}
        data["created_at"] = _to_float(data.get("created_at", time.time()))
        data["attributes"] = json.loads(json.dumps(data.get("attributes", {}), default=str))
        data["parameters"] = json.loads(json.dumps(data.get("parameters", {}), default=str))
        return Instance(**data)

    @staticmethod
    def _op_to_item(op: Operation, sk: str) -> dict:
        item = asdict(op)
        item["state"] = op.state.value
        item["PK"] = op.instance_id
        item["SK"] = sk
        return _floats_to_decimal(item)

    @staticmethod
    def _item_to_op(item: dict) -> Operation:
        keys = {f.name for f in Operation.__dataclass_fields__.values()}
        data = {k: item[k] for k in keys}
        data["state"] = OperationState(data["state"])
        data["updated_at"] = _to_float(data["updated_at"])
        return Operation(**data)

    # ---- instances ----
    def get_instance(self, instance_id: str) -> Instance | None:
        r = self._table.get_item(Key={"PK": instance_id, "SK": "INSTANCE"})
        item = r.get("Item")
        return self._item_to_i(item) if item else None

    def create_instance(self, instance: Instance) -> None:
        from botocore.exceptions import ClientError
        try:
            self._table.put_item(
                Item=self._i_to_item(instance),
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise AlreadyExists(instance.instance_id) from e
            raise

    def update_instance(self, instance: Instance) -> None:
        self._table.put_item(Item=self._i_to_item(instance))

    def delete_instance(self, instance_id: str) -> None:
        self._table.delete_item(Key={"PK": instance_id, "SK": "INSTANCE"})

    # ---- operations ----
    def get_operation(self, instance_id: str, operation_id: str) -> Operation | None:
        r = self._table.get_item(Key={"PK": instance_id, "SK": f"OP#{operation_id}"})
        item = r.get("Item")
        return self._item_to_op(item) if item else None

    def put_operation(self, op: Operation) -> None:
        op.updated_at = time.time()
        with self._table.batch_writer() as batch:
            batch.put_item(Item=self._op_to_item(op, f"OP#{op.operation_id}"))
            batch.put_item(Item=self._op_to_item(op, "LATEST_OP"))

    def latest_operation(self, instance_id: str) -> Operation | None:
        r = self._table.get_item(Key={"PK": instance_id, "SK": "LATEST_OP"})
        item = r.get("Item")
        return self._item_to_op(item) if item else None

    # ---- bindings ----
    def get_binding(self, instance_id: str, binding_id: str) -> Binding | None:
        r = self._table.get_item(Key={"PK": instance_id, "SK": f"BINDING#{binding_id}"})
        item = r.get("Item")
        if not item:
            return None
        return Binding(
            instance_id=item["instance_id"],
            binding_id=item["binding_id"],
            credentials=json.loads(json.dumps(item["credentials"], default=str)),
            state=item["state"],
            service_id=item.get("service_id", ""),
            plan_id=item.get("plan_id", ""),
            parameters=json.loads(json.dumps(item.get("parameters", {}), default=str)),
        )

    def create_binding(self, binding: Binding) -> None:
        from botocore.exceptions import ClientError
        item = _floats_to_decimal({
            "PK": binding.instance_id,
            "SK": f"BINDING#{binding.binding_id}",
            **asdict(binding),
        })
        try:
            self._table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(SK)",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise AlreadyExists(binding.binding_id) from e
            raise

    def delete_binding(self, instance_id: str, binding_id: str) -> None:
        self._table.delete_item(Key={"PK": instance_id, "SK": f"BINDING#{binding_id}"})


def ensure_dynamodb_table(table_name: str, *, dynamodb_resource=None) -> None:
    """Create the single broker table if it does not exist. Idempotent."""
    import boto3
    from botocore.exceptions import ClientError

    ddb = dynamodb_resource or boto3.resource("dynamodb")
    try:
        ddb.create_table(
            TableName=table_name,
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        ).meta.client.get_waiter("table_exists").wait(TableName=table_name)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceInUseException":
            raise
