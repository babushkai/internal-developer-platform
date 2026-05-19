from __future__ import annotations

import base64
import time
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from osb.api import create_app
from osb.queue import InMemoryQueue
from osb.service import BrokerService
from osb.store import InMemoryStore
from osb.worker import Worker

AUTH = "Basic " + base64.b64encode(b"broker:broker").decode()
HEADERS = {"X-Broker-API-Version": "2.16", "Authorization": AUTH}


@pytest.fixture
def store() -> InMemoryStore:
    return InMemoryStore()


@pytest.fixture
def queue() -> InMemoryQueue:
    return InMemoryQueue()


@pytest.fixture
def broker(store: InMemoryStore, queue: InMemoryQueue) -> BrokerService:
    return BrokerService(store, queue)


@pytest.fixture
def worker(store: InMemoryStore, queue: InMemoryQueue) -> Worker:
    return Worker(store, queue)


@pytest.fixture
def client(broker: BrokerService) -> Iterator[TestClient]:
    app = create_app(broker)
    with TestClient(app) as c:
        yield c


def drain(worker: Worker, *, max_loops: int = 50) -> int:
    """Run the worker until the queue is empty. Returns number of tasks processed."""
    total = 0
    for _ in range(max_loops):
        n = worker.pump()
        total += n
        if n == 0:
            return total
        time.sleep(0)
    raise AssertionError(f"queue did not drain in {max_loops} loops")
