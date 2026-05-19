"""Wire-up.

Reads the backend choice from `OSB_BACKEND` (`memory` | `aws`) and returns
a `(store, queue)` pair. AWS mode also honours `AWS_ENDPOINT_URL` so it
works against LocalStack and moto without code changes.
"""

from __future__ import annotations

import os
from typing import Tuple

from .queue import InMemoryQueue, SQSQueue, TaskQueue, ensure_sqs_queue
from .store import DynamoDBStore, InMemoryStore, Store, ensure_dynamodb_table


def build_backends() -> Tuple[Store, TaskQueue]:
    backend = os.environ.get("OSB_BACKEND", "memory").lower()
    if backend == "memory":
        store = InMemoryStore()
        queue = InMemoryQueue()
        return store, queue
    if backend == "aws":
        import boto3
        endpoint = os.environ.get("AWS_ENDPOINT_URL")
        kwargs = {"endpoint_url": endpoint} if endpoint else {}
        ddb = boto3.resource("dynamodb", **kwargs)
        sqs = boto3.client("sqs", **kwargs)

        table_name = os.environ.get("OSB_TABLE", "osb-broker")
        queue_name = os.environ.get("OSB_QUEUE", "osb-tasks")

        ensure_dynamodb_table(table_name, dynamodb_resource=ddb)
        queue_url = ensure_sqs_queue(queue_name, sqs_client=sqs)

        return (DynamoDBStore(table_name, dynamodb_resource=ddb),
                SQSQueue(queue_url, sqs_client=sqs))
    raise ValueError(f"unknown OSB_BACKEND: {backend!r}")
