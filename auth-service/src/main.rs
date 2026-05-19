//! Edge auth + rate limiting service.
//!
//! Envoy's `ext_authz` HTTP filter calls `POST /check` for every request that
//! traverses an OSB-provisioned load balancer. This service:
//!
//!   1. Extracts a bearer token from `Authorization: Bearer <t>` (or `x-api-key`).
//!   2. Verifies an HMAC-SHA256 signature carried inside the token
//!      (`<key_id>.<base64-payload>.<base64-signature>`) against a shared secret.
//!   3. Applies a per-token token-bucket rate limit.
//!   4. Returns `200 OK` on allow, `401` on missing/invalid auth, `403` on
//!      revoked/unknown key, and `429` when the bucket is empty — all in
//!      Envoy ext_authz HTTP-service-compatible shape (the body is propagated
//!      to the downstream client).
//!
//! Inspired by the Rust-based auth service Vasilios mentioned at 26:00 in
//! https://www.youtube.com/watch?v=55pTFVoclvE.

use std::net::SocketAddr;
use std::sync::Arc;

use tracing_subscriber::EnvFilter;

use auth_service::{build_router, state::AppState};

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")))
        .init();

    let app_state = AppState::from_env();
    let app = build_router(Arc::new(app_state));

    let addr: SocketAddr = std::env::var("AUTH_LISTEN")
        .unwrap_or_else(|_| "0.0.0.0:7070".to_string())
        .parse()
        .expect("AUTH_LISTEN must be a host:port");

    tracing::info!("auth-service listening on {addr}");
    let listener = tokio::net::TcpListener::bind(addr).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}
