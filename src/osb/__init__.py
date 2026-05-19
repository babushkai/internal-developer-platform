"""Open Service Broker — async edge-provisioning platform.

Reference implementation of the architecture described by Vasilios Syrakis,
"I was laid off by Atlassian" (https://www.youtube.com/watch?v=55pTFVoclvE),
chapter at 07:43.

Components:
  - FastAPI app speaks the Open Service Broker API v2.16
    (https://www.openservicebrokerapi.org/), returning 202 for async ops.
  - A task queue carries the work item to a pool of workers.
  - Workers execute the provisioner for the requested service and write
    operation state to a key/value store.
  - Clients poll GET .../last_operation until the state is terminal.

The queue and store are interfaces with two implementations: an in-memory
pair for tests and demos, and a boto3 pair (SQS + DynamoDB) for production.
"""

__version__ = "0.1.0"
