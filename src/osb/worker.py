"""Worker.

A single-threaded loop is enough for the reference impl — horizontal
scaling is what SQS gives you for free in the production backend. The
worker is split so unit tests can drive `process_one` deterministically
without spinning a thread.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from . import provisioners
from .models import OperationState
from .queue import TaskHandle, TaskQueue
from .store import Operation, Store

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, store: Store, queue: TaskQueue) -> None:
        self._store = store
        self._queue = queue
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run_forever(self, *, idle_sleep_seconds: float = 1.0) -> None:
        while not self._stop:
            n = self.pump()
            if n == 0:
                time.sleep(idle_sleep_seconds)

    def pump(self) -> int:
        """Drain one batch from the queue. Returns the number of tasks processed."""
        batch = self._queue.receive(wait_seconds=1, visibility_timeout=60)
        for task, handle in batch:
            try:
                self._handle(task)
                self._queue.ack(handle)
            except Exception:
                log.exception("worker handler crashed; task will be redelivered")
        return len(batch)

    # for tests
    def process_one(self, task: dict[str, Any], handle: TaskHandle | None = None) -> None:
        self._handle(task)
        if handle is not None:
            self._queue.ack(handle)

    # ---- handlers ----
    def _handle(self, task: dict[str, Any]) -> None:
        kind = task["kind"]
        if kind == "provision":
            self._provision(task)
        elif kind == "deprovision":
            self._deprovision(task)
        elif kind == "update":
            self._update(task)
        else:
            raise ValueError(f"unknown task kind: {kind!r}")

    def _update(self, task: dict[str, Any]) -> None:
        instance_id = task["instance_id"]
        op_id = task["operation_id"]
        instance = self._store.get_instance(instance_id)
        op = self._store.get_operation(instance_id, op_id)
        if instance is None or op is None:
            log.warning("update task for vanished instance %s; dropping", instance_id)
            return
        if op.state == OperationState.SUCCEEDED:
            return
        try:
            # Re-running the provisioner with the new parameters yields the new
            # attributes. Real providers would diff and call the underlying API.
            attrs = provisioners.provision(task["service_id"], instance_id, task.get("parameters", {}))
        except Exception as e:
            op.state = OperationState.FAILED
            op.description = f"update failed: {e}"
            self._store.put_operation(op)
            log.exception("update failed for %s", instance_id)
            return
        instance.attributes = attrs
        instance.state = "ready"
        instance.plan_id = task["plan_id"]
        self._store.update_instance(instance)
        op.state = OperationState.SUCCEEDED
        op.description = "updated"
        self._store.put_operation(op)

    def _provision(self, task: dict[str, Any]) -> None:
        instance_id = task["instance_id"]
        op_id = task["operation_id"]
        instance = self._store.get_instance(instance_id)
        op = self._store.get_operation(instance_id, op_id)
        if instance is None or op is None:
            log.warning("provision task for vanished instance %s; dropping", instance_id)
            return
        # Idempotency: if a retry arrives after success, do nothing.
        if op.state == OperationState.SUCCEEDED:
            return
        try:
            attrs = provisioners.provision(task["service_id"], instance_id, task.get("parameters", {}))
        except Exception as e:  # business-level failure
            op.state = OperationState.FAILED
            op.description = f"provision failed: {e}"
            self._store.put_operation(op)
            log.exception("provision failed for %s", instance_id)
            return
        instance.attributes = attrs
        instance.state = "ready"
        self._store.update_instance(instance)
        op.state = OperationState.SUCCEEDED
        op.description = "provisioned"
        self._store.put_operation(op)

    def _deprovision(self, task: dict[str, Any]) -> None:
        instance_id = task["instance_id"]
        op_id = task["operation_id"]
        instance = self._store.get_instance(instance_id)
        op = self._store.get_operation(instance_id, op_id)
        if op is None:
            log.warning("deprovision task with no operation row %s; dropping", instance_id)
            return
        if op.state == OperationState.SUCCEEDED:
            return
        try:
            if instance is not None:
                provisioners.deprovision(task["service_id"], instance_id, instance.attributes)
        except Exception as e:
            op.state = OperationState.FAILED
            op.description = f"deprovision failed: {e}"
            self._store.put_operation(op)
            log.exception("deprovision failed for %s", instance_id)
            return
        if instance is not None:
            instance.state = "deleted"
            self._store.update_instance(instance)
            self._store.delete_instance(instance_id)
        op.state = OperationState.SUCCEEDED
        op.description = "deprovisioned"
        self._store.put_operation(op)
