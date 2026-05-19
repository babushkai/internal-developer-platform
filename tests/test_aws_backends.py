"""DynamoDB + SQS backends, exercised under moto.

Runs the same lifecycle as the in-memory test, but against the boto3-based
store and queue. If this passes, the AWS code path is real, not aspirational.
"""

from __future__ import annotations

import base64
import os

import pytest

moto = pytest.importorskip("moto")
import boto3  # noqa: E402

from osb.api import create_app  # noqa: E402
from osb.queue import SQSQueue, ensure_sqs_queue  # noqa: E402
from osb.service import BrokerService  # noqa: E402
from osb.store import DynamoDBStore, ensure_dynamodb_table  # noqa: E402
from osb.worker import Worker  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

AUTH = "Basic " + base64.b64encode(b"broker:broker").decode()
HEADERS = {"X-Broker-API-Version": "2.16", "Authorization": AUTH}


@pytest.fixture
def aws():
    # moto 5 unified decorator handles both ddb and sqs.
    with moto.mock_aws():
        os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
        os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
        os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        sqs = boto3.client("sqs", region_name="us-east-1")
        ensure_dynamodb_table("osb-test", dynamodb_resource=ddb)
        queue_url = ensure_sqs_queue("osb-test-q", sqs_client=sqs)
        yield DynamoDBStore("osb-test", dynamodb_resource=ddb), SQSQueue(queue_url, sqs_client=sqs)


def test_aws_lifecycle(aws):
    store, queue = aws
    broker = BrokerService(store, queue)
    worker = Worker(store, queue)
    app = create_app(broker)

    with TestClient(app) as client:
        r = client.put(
            "/v2/service_instances/iaws?accepts_incomplete=true",
            headers=HEADERS,
            json={
                "service_id": "svc-edge-dns",
                "plan_id": "plan-edge-dns-standard",
                "parameters": {"hostname": "aws.example.com"},
            },
        )
        assert r.status_code == 202, r.text

        # Drain the (real boto3-backed) queue.
        for _ in range(20):
            if worker.pump() == 0:
                break

        r = client.get("/v2/service_instances/iaws/last_operation", headers=HEADERS)
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "succeeded"

        # Idempotent re-provision → 200 OK on real DynamoDB conditional check.
        r = client.put(
            "/v2/service_instances/iaws?accepts_incomplete=true",
            headers=HEADERS,
            json={
                "service_id": "svc-edge-dns",
                "plan_id": "plan-edge-dns-standard",
                "parameters": {"hostname": "aws.example.com"},
            },
        )
        assert r.status_code == 200, r.text

        # Conflicting params → 409.
        r = client.put(
            "/v2/service_instances/iaws?accepts_incomplete=true",
            headers=HEADERS,
            json={
                "service_id": "svc-edge-dns",
                "plan_id": "plan-edge-dns-standard",
                "parameters": {"hostname": "different.example.com"},
            },
        )
        assert r.status_code == 409, r.text
