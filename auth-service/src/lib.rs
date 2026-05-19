//! Library surface so integration tests can build the same router as the binary.

use std::sync::Arc;

use axum::{Router, routing::{get, post}};

pub mod auth;
pub mod ratelimit;
pub mod routes;
pub mod state;

pub fn build_router(state: Arc<state::AppState>) -> Router {
    Router::new()
        .route("/check", post(routes::check))
        .route("/healthz", get(routes::healthz))
        .route("/admin/keys", post(routes::add_key))
        .with_state(state)
}
