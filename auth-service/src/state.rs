//! Shared application state — the key store and the rate limiter.

use std::collections::HashMap;

use parking_lot::RwLock;

use crate::ratelimit::Limiter;

#[derive(Debug)]
pub struct AppState {
    /// key_id -> shared secret (HMAC key)
    pub keys: RwLock<HashMap<String, Vec<u8>>>,
    pub limiter: Limiter,
}

impl AppState {
    pub fn new() -> Self {
        Self {
            keys: RwLock::new(HashMap::new()),
            limiter: Limiter::new(60, 1.0), // 60 req burst, 1/s sustained
        }
    }

    pub fn from_env() -> Self {
        let state = Self::new();
        // Seed keys from environment: `AUTH_KEYS=k1:secret1,k2:secret2`
        if let Ok(seed) = std::env::var("AUTH_KEYS") {
            for pair in seed.split(',').filter(|p| !p.trim().is_empty()) {
                if let Some((k, s)) = pair.split_once(':') {
                    state.keys.write().insert(k.trim().to_string(), s.trim().as_bytes().to_vec());
                }
            }
        }
        state
    }

    pub fn lookup_secret(&self, key_id: &str) -> Option<Vec<u8>> {
        self.keys.read().get(key_id).cloned()
    }
}
