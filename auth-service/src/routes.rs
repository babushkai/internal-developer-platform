//! HTTP routes.
//!
//! `/check` is the Envoy ext_authz HTTP service endpoint. Envoy forwards
//! request headers as the body (configurable); we read the auth header
//! directly off the request that Envoy proxies.

use std::sync::Arc;

use axum::{
    extract::State,
    http::{HeaderMap, StatusCode},
    response::IntoResponse,
    Json,
};
use serde::{Deserialize, Serialize};

use crate::auth::{parse_and_verify, TokenError};
use crate::state::AppState;

#[derive(Serialize)]
struct CheckBody<'a> {
    allowed: bool,
    reason: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    key_id: Option<String>,
}

pub async fn healthz() -> impl IntoResponse {
    (StatusCode::OK, Json(serde_json::json!({"ok": true})))
}

pub async fn check(State(state): State<Arc<AppState>>, headers: HeaderMap) -> impl IntoResponse {
    let raw = headers.get("authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .map(|s| s.to_string())
        .or_else(|| headers.get("x-api-key")
            .and_then(|v| v.to_str().ok())
            .map(|s| s.to_string()));

    let token = match raw {
        Some(t) => t,
        None => return (StatusCode::UNAUTHORIZED,
                         Json(CheckBody { allowed: false, reason: "missing credentials", key_id: None })).into_response(),
    };

    let parsed = match parse_and_verify(&token, |k| state.lookup_secret(k)) {
        Ok(p) => p,
        Err(TokenError::Malformed) => return (StatusCode::UNAUTHORIZED,
                                              Json(CheckBody { allowed: false, reason: "malformed token", key_id: None })).into_response(),
        Err(TokenError::BadSignature) => return (StatusCode::UNAUTHORIZED,
                                                 Json(CheckBody { allowed: false, reason: "bad signature", key_id: None })).into_response(),
        Err(TokenError::UnknownKey) => return (StatusCode::FORBIDDEN,
                                               Json(CheckBody { allowed: false, reason: "unknown key", key_id: None })).into_response(),
    };

    if !state.limiter.allow(&parsed.key_id) {
        return (
            StatusCode::TOO_MANY_REQUESTS,
            [("retry-after", "1")],
            Json(CheckBody { allowed: false, reason: "rate limited", key_id: Some(parsed.key_id) }),
        ).into_response();
    }

    let key_id = parsed.key_id.clone();
    (
        StatusCode::OK,
        [("x-key-id", key_id)],
        Json(CheckBody { allowed: true, reason: "ok", key_id: Some(parsed.key_id) }),
    ).into_response()
}

#[derive(Deserialize)]
pub struct AddKey {
    pub key_id: String,
    pub secret: String,
}

#[derive(Serialize)]
pub struct AddKeyResponse {
    pub key_id: String,
}

pub async fn add_key(State(state): State<Arc<AppState>>, Json(body): Json<AddKey>) -> impl IntoResponse {
    state.keys.write().insert(body.key_id.clone(), body.secret.into_bytes());
    (StatusCode::CREATED, Json(AddKeyResponse { key_id: body.key_id }))
}
