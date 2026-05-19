"""Sovereign entrypoint."""

from __future__ import annotations

import logging
import os

import uvicorn

from osb.factory import build_backends

from .xds import create_app


def run() -> None:
    logging.basicConfig(level=logging.INFO)
    store, _queue = build_backends()  # Sovereign reads the same store the OSB writes
    app = create_app(store)
    uvicorn.run(app,
                host=os.environ.get("SOVEREIGN_HOST", "0.0.0.0"),
                port=int(os.environ.get("SOVEREIGN_PORT", "9090")))


if __name__ == "__main__":
    run()
