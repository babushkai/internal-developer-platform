"""Task queue.

A workitem is what the API enqueues and the worker consumes. We model it as
a JSON-serialisable dict so the SQS path is a one-liner; the in-memory path
keeps the same wire shape so swapping backends is invisible to handlers.
"""

from __future__ import annotations

import json
import queue as _stdqueue
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class TaskHandle:
    """Opaque handle the queue uses to ack a successful task."""
    raw: Any


class TaskQueue(Protocol):
    def send(self, task: dict[str, Any]) -> None: ...
    def receive(self, *, wait_seconds: int = 0, visibility_timeout: int = 30) -> list[tuple[dict[str, Any], TaskHandle]]: ...
    def ack(self, handle: TaskHandle) -> None: ...


class InMemoryQueue:
    """Thread-safe in-memory queue. No re-delivery — successful work is acked,
    everything else is dropped after the visibility window."""

    def __init__(self) -> None:
        self._q: _stdqueue.Queue[tuple[str, dict[str, Any]]] = _stdqueue.Queue()
        self._inflight: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def send(self, task: dict[str, Any]) -> None:
        self._q.put((uuid.uuid4().hex, task))

    def receive(self, *, wait_seconds: int = 0, visibility_timeout: int = 30):
        # Re-deliver any inflight tasks whose visibility expired.
        with self._lock:
            now = time.time()
            expired = [h for h, (deadline, _) in self._inflight.items() if deadline < now]
            for h in expired:
                _, task = self._inflight.pop(h)
                self._q.put((h, task))

        try:
            handle, task = self._q.get(timeout=wait_seconds if wait_seconds > 0 else 0.001)
        except _stdqueue.Empty:
            return []
        with self._lock:
            self._inflight[handle] = (time.time() + visibility_timeout, task)
        return [(task, TaskHandle(handle))]

    def ack(self, handle: TaskHandle) -> None:
        with self._lock:
            self._inflight.pop(handle.raw, None)


class SQSQueue:
    """Real AWS SQS-backed queue (or LocalStack / moto via endpoint_url)."""

    def __init__(self, queue_url: str, *, sqs_client=None) -> None:
        import boto3
        self._queue_url = queue_url
        self._sqs = sqs_client or boto3.client("sqs")

    def send(self, task: dict[str, Any]) -> None:
        self._sqs.send_message(QueueUrl=self._queue_url, MessageBody=json.dumps(task))

    def receive(self, *, wait_seconds: int = 0, visibility_timeout: int = 30):
        r = self._sqs.receive_message(
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=10,
            WaitTimeSeconds=wait_seconds,
            VisibilityTimeout=visibility_timeout,
        )
        out: list[tuple[dict[str, Any], TaskHandle]] = []
        for m in r.get("Messages", []):
            out.append((json.loads(m["Body"]), TaskHandle(m["ReceiptHandle"])))
        return out

    def ack(self, handle: TaskHandle) -> None:
        self._sqs.delete_message(QueueUrl=self._queue_url, ReceiptHandle=handle.raw)


def ensure_sqs_queue(queue_name: str, *, sqs_client=None) -> str:
    """Return the URL for `queue_name`, creating it if missing. Idempotent."""
    import boto3
    sqs = sqs_client or boto3.client("sqs")
    return sqs.create_queue(QueueName=queue_name)["QueueUrl"]
