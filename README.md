# Atlassian-style edge platform — OSB + Sovereign + auth-service

Reference implementation of the three-service edge platform Vasilios Syrakis
walks through in *[I was laid off by Atlassian](https://www.youtube.com/watch?v=55pTFVoclvE)*:

1. **OSB** — Open Service Broker that provisions edge resources (DNS, LBs, CDN distributions) via FastAPI + SQS + DynamoDB.
2. **Sovereign** — Envoy xDS control plane that reads OSB-provisioned LB/CDN instances and renders them into Envoy v3 resources via Jinja2 templates.
3. **auth-service** — Rust/axum HTTP service that fronts the Envoy data plane as an `ext_authz` backend, with HMAC-SHA256 token verification and per-key rate limiting.

```
                  ┌────────────────────────────────────────┐
                  │              control plane              │
                  └────────────────────────────────────────┘
   developer ──PUT /v2/...──►┌─────────┐
                             │   OSB   │── enqueue ─► worker ─► provisions
                             └────┬────┘                          DNS/LB/CDN
                                  │ store (DynamoDB / dict)
                                  ▼
                             ┌──────────────────────────┐
                             │  Sovereign (xDS server)  │ ◄── Envoy data plane
                             └──────────────────────────┘     polls /v3/discovery:*
                                  │ (renders templates)
                                  ▼
                  ┌────────────────────────────────────────┐
                  │  Envoy data plane (operator-deployed)   │
                  │  ext_authz ──► auth-service (Rust)      │
                  └────────────────────────────────────────┘
```

OSB is the single source of truth. Sovereign and auth-service both treat the
broker's state as the platform's declarative description and render data-plane
configuration from it.

## Repository layout

```
src/osb/                  FastAPI broker + worker + provisioners
src/sovereign/            Envoy xDS REST control plane
src/sovereign/envoy_templates/   *.j2 — Jinja2 templates per resource type
auth-service/             Rust crate (cargo) — axum ext_authz endpoint
tests/                    pytest suite for OSB + Sovereign
auth-service/tests/       cargo integration tests
scripts/walkthrough.sh    curl-driven OSB lifecycle demo
```

## OSB — Open Service Broker

Speaks the full [Open Service Broker API v2.16](https://www.openservicebrokerapi.org/):

| Endpoint                                                                  | Status     |
| ------------------------------------------------------------------------- | ---------- |
| `GET  /v2/catalog` (with JSON Schemas per plan)                           | implemented |
| `PUT  /v2/service_instances/{id}` (provision, async)                      | implemented |
| `PATCH /v2/service_instances/{id}` (update plan/params, async)            | implemented |
| `DELETE /v2/service_instances/{id}` (deprovision, async)                  | implemented |
| `GET  /v2/service_instances/{id}` (fetch instance)                        | implemented |
| `GET  /v2/service_instances/{id}/last_operation`                          | implemented |
| `PUT  /v2/service_instances/{id}/service_bindings/{bid}` (bind)           | implemented |
| `GET  /v2/service_instances/{id}/service_bindings/{bid}` (fetch binding)  | implemented |
| `DELETE /v2/service_instances/{id}/service_bindings/{bid}` (unbind)       | implemented |

Headers: HTTP Basic auth + `X-Broker-API-Version` enforced. `X-Broker-API-Originating-Identity` parsed and propagated into worker tasks for downstream audit logging.

Two interchangeable backends, selected by `OSB_BACKEND`:

| Backend  | Store     | Queue | Use case                       |
| -------- | --------- | ----- | ------------------------------ |
| `memory` | dict      | deque | tests, `make demo`             |
| `aws`    | DynamoDB  | SQS   | real deploys, LocalStack, moto |

## Sovereign — Envoy xDS control plane

Endpoints (Envoy [REST xDS](https://www.envoyproxy.io/docs/envoy/latest/api-docs/xds_protocol)):

```
POST /v3/discovery:listeners   →  LDS response
POST /v3/discovery:clusters    →  CDS response
POST /v3/discovery:routes      →  RDS response
POST /v3/discovery:endpoints   →  EDS response
GET  /debug/snapshot/{node}    →  per-node version_info & resource counts
```

Each Envoy node sends `node.id`; Sovereign filters OSB instances by their
`parameters.tier` so a single control plane can serve many fleets. The
`version_info` for a resource set is the sha256 of its rendered bytes —
identical state ⇒ identical version ⇒ a 304 on the next poll.

Templates live in `src/sovereign/envoy_templates/`. Operators can override
them by setting `SOVEREIGN_TEMPLATE_DIR=/path/with/overrides`.

## auth-service — Rust/axum ext_authz backend

Three routes:

| Route                | Purpose                                                |
| -------------------- | ------------------------------------------------------ |
| `POST /check`        | Envoy ext_authz entry point — 200/401/403/429          |
| `POST /admin/keys`   | Register `{key_id, secret}` for HMAC verification      |
| `GET  /healthz`      | Liveness probe                                          |
| (token format)       | `<key_id>.<base64url-payload>.<base64url-signature>`   |

Per-key token-bucket rate limit (default 60-burst, 1/sec sustained). Override
via constructor; for multi-replica deployments swap the `Limiter` for a Redis
backend without touching the routes.

## Running

```bash
make test                    # 33 Python tests
make test-rust               # 15 Rust tests
make test-all                # both
make demo                    # API + worker on :8080 (in-memory)
make demo-walkthrough        # in another shell: curl-driven lifecycle
make platform-up             # OSB + worker + Sovereign + auth-service together
```

### Against AWS (or LocalStack)

```bash
export OSB_BACKEND=aws
export AWS_REGION=us-east-1
# Optional, for LocalStack:
export AWS_ENDPOINT_URL=http://localhost:4566

osb-api      # in one shell
osb-worker   # in another
sovereign    # in a third, reads the same store
```

The factory creates the DynamoDB table and SQS queue on first start;
subsequent starts are no-ops.

## Service catalog

| service_id      | plans                        | parameters                | provisions                          |
| --------------- | ---------------------------- | ------------------------- | ----------------------------------- |
| `svc-edge-dns`  | `…-standard`                 | `hostname`, `type`, `ttl` | DNS A/AAAA record                   |
| `svc-edge-lb`   | `…-shared`, `…-dedicated`    | `hostname`, `backends`    | shared/dedicated L7 LB tenant       |
| `svc-edge-cdn`  | `…-default`                  | `origin` *(required)*     | CloudFront-style distribution       |

The handlers in [`src/osb/provisioners.py`](src/osb/provisioners.py) simulate
the work and return realistically-shaped attributes. Swap them for real boto3
calls (Route53, ELBv2, CloudFront) to make this a real platform.
