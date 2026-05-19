//! End-to-end HTTP tests against the actual axum router.

use std::sync::Arc;

use auth_service::build_router;
use axum::body::Body;
use axum::http::{Request, StatusCode};
use http_body_util::BodyExt;
use tower::ServiceExt;

mod helpers {
    use auth_service::auth::mint;
    pub fn token(key_id: &str, payload: &[u8], secret: &[u8]) -> String {
        mint(key_id, payload, secret)
    }
}

async fn body_json(resp: axum::response::Response) -> serde_json::Value {
    let bytes = resp.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap()
}

fn router_with_key(key_id: &str, secret: &[u8]) -> axum::Router {
    let state = auth_service::state::AppState::new();
    state.keys.write().insert(key_id.to_string(), secret.to_vec());
    build_router(Arc::new(state))
}

#[tokio::test]
async fn allow_valid_bearer() {
    let app = router_with_key("k1", b"shhh");
    let tok = helpers::token("k1", b"{\"sub\":\"u1\"}", b"shhh");
    let req = Request::builder()
        .method("POST")
        .uri("/check")
        .header("authorization", format!("Bearer {tok}"))
        .body(Body::empty())
        .unwrap();
    let r = app.oneshot(req).await.unwrap();
    assert_eq!(r.status(), StatusCode::OK);
    let key_id = r.headers().get("x-key-id").map(|v| v.to_str().unwrap().to_string());
    let body = body_json(r).await;
    assert_eq!(body["allowed"], true);
    assert_eq!(key_id.as_deref(), Some("k1"));
}

#[tokio::test]
async fn allow_via_x_api_key_header() {
    let app = router_with_key("k1", b"shhh");
    let tok = helpers::token("k1", b"x", b"shhh");
    let req = Request::builder()
        .method("POST").uri("/check")
        .header("x-api-key", tok)
        .body(Body::empty()).unwrap();
    let r = app.oneshot(req).await.unwrap();
    assert_eq!(r.status(), StatusCode::OK);
}

#[tokio::test]
async fn missing_credentials_401() {
    let app = router_with_key("k1", b"shhh");
    let req = Request::builder().method("POST").uri("/check").body(Body::empty()).unwrap();
    let r = app.oneshot(req).await.unwrap();
    assert_eq!(r.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn bad_signature_401() {
    let app = router_with_key("k1", b"shhh");
    let tok = helpers::token("k1", b"x", b"different-secret");
    let req = Request::builder()
        .method("POST").uri("/check")
        .header("authorization", format!("Bearer {tok}"))
        .body(Body::empty()).unwrap();
    let r = app.oneshot(req).await.unwrap();
    assert_eq!(r.status(), StatusCode::UNAUTHORIZED);
}

#[tokio::test]
async fn unknown_key_403() {
    let app = router_with_key("k1", b"shhh");
    let tok = helpers::token("k-other", b"x", b"shhh");
    let req = Request::builder()
        .method("POST").uri("/check")
        .header("authorization", format!("Bearer {tok}"))
        .body(Body::empty()).unwrap();
    let r = app.oneshot(req).await.unwrap();
    assert_eq!(r.status(), StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn rate_limit_returns_429() {
    // Tiny limiter so we can exhaust it.
    let state = auth_service::state::AppState {
        keys: parking_lot::RwLock::new(std::collections::HashMap::from([(
            "k1".to_string(), b"shhh".to_vec(),
        )])),
        limiter: auth_service::ratelimit::Limiter::new(2, 0.0),
    };
    let app = build_router(std::sync::Arc::new(state));
    let tok = helpers::token("k1", b"x", b"shhh");

    let make_req = || Request::builder()
        .method("POST").uri("/check")
        .header("authorization", format!("Bearer {tok}"))
        .body(Body::empty()).unwrap();

    assert_eq!(app.clone().oneshot(make_req()).await.unwrap().status(), StatusCode::OK);
    assert_eq!(app.clone().oneshot(make_req()).await.unwrap().status(), StatusCode::OK);
    let third = app.clone().oneshot(make_req()).await.unwrap();
    assert_eq!(third.status(), StatusCode::TOO_MANY_REQUESTS);
    assert_eq!(third.headers().get("retry-after").map(|v| v.to_str().unwrap()), Some("1"));
}

#[tokio::test]
async fn admin_add_key_then_use_it() {
    let app = build_router(Arc::new(auth_service::state::AppState::new()));

    let add = Request::builder()
        .method("POST").uri("/admin/keys")
        .header("content-type", "application/json")
        .body(Body::from(r#"{"key_id":"new","secret":"sekret"}"#))
        .unwrap();
    let r = app.clone().oneshot(add).await.unwrap();
    assert_eq!(r.status(), StatusCode::CREATED);

    let tok = helpers::token("new", b"hi", b"sekret");
    let chk = Request::builder()
        .method("POST").uri("/check")
        .header("authorization", format!("Bearer {tok}"))
        .body(Body::empty()).unwrap();
    let r = app.oneshot(chk).await.unwrap();
    assert_eq!(r.status(), StatusCode::OK);
}

#[tokio::test]
async fn healthz_ok() {
    let app = build_router(Arc::new(auth_service::state::AppState::new()));
    let r = app.oneshot(Request::builder().method("GET").uri("/healthz").body(Body::empty()).unwrap())
        .await.unwrap();
    assert_eq!(r.status(), StatusCode::OK);
}
