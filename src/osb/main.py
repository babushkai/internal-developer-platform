"""Entrypoints.

`osb-api`    — runs the FastAPI app under uvicorn.
`osb-worker` — runs a worker loop in the foreground.
"""

from __future__ import annotations

import logging
import os
import threading

import uvicorn

from .api import create_app
from .factory import build_backends
from .service import BrokerService
from .worker import Worker


def _shared_demo_backends():
    """Single in-memory backend instance shared by API + worker in `demo` mode."""
    from .queue import InMemoryQueue
    from .store import InMemoryStore
    return InMemoryStore(), InMemoryQueue()


def run_api() -> None:
    logging.basicConfig(level=logging.INFO)
    store, queue = build_backends()
    broker = BrokerService(store, queue)
    app = create_app(broker)
    uvicorn.run(app,
                host=os.environ.get("OSB_HOST", "0.0.0.0"),
                port=int(os.environ.get("OSB_PORT", "8080")))


def run_worker() -> None:
    logging.basicConfig(level=logging.INFO)
    store, queue = build_backends()
    Worker(store, queue).run_forever()


def run_demo() -> None:
    """Single-process demo: spin a worker thread alongside the HTTP server,
    sharing in-memory backends. Useful for `make demo` and curl walkthroughs."""
    logging.basicConfig(level=logging.INFO)
    store, queue = _shared_demo_backends()
    worker = Worker(store, queue)
    t = threading.Thread(target=worker.run_forever, daemon=True)
    t.start()
    broker = BrokerService(store, queue)
    app = create_app(broker)
    uvicorn.run(app,
                host=os.environ.get("OSB_HOST", "127.0.0.1"),
                port=int(os.environ.get("OSB_PORT", "8080")))


if __name__ == "__main__":
    run_demo()
