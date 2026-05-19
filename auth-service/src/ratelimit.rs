//! Per-token token-bucket rate limiter.
//!
//! In-memory; fine for a single-replica edge auth service. For multi-replica
//! deployments swap the inner state for Redis or a shared sketch; the trait
//! boundary stays the same.

use std::collections::HashMap;
use std::time::Instant;

use parking_lot::Mutex;

#[derive(Debug)]
pub struct Bucket {
    /// Tokens currently available (fractional — refilled continuously).
    tokens: f64,
    /// Maximum capacity.
    capacity: f64,
    /// Refill rate per second.
    refill_per_sec: f64,
    /// Last time tokens were refilled.
    last: Instant,
}

impl Bucket {
    pub fn new(capacity: u32, refill_per_sec: f64) -> Self {
        Self {
            tokens: capacity as f64,
            capacity: capacity as f64,
            refill_per_sec,
            last: Instant::now(),
        }
    }

    /// Try to consume one token. Returns `true` on success.
    pub fn take(&mut self) -> bool {
        let now = Instant::now();
        let elapsed = now.duration_since(self.last).as_secs_f64();
        self.tokens = (self.tokens + elapsed * self.refill_per_sec).min(self.capacity);
        self.last = now;
        if self.tokens >= 1.0 {
            self.tokens -= 1.0;
            true
        } else {
            false
        }
    }
}

#[derive(Debug)]
pub struct Limiter {
    buckets: Mutex<HashMap<String, Bucket>>,
    default_capacity: u32,
    default_refill: f64,
}

impl Limiter {
    pub fn new(default_capacity: u32, default_refill_per_sec: f64) -> Self {
        Self {
            buckets: Mutex::new(HashMap::new()),
            default_capacity,
            default_refill: default_refill_per_sec,
        }
    }

    pub fn allow(&self, key: &str) -> bool {
        let mut buckets = self.buckets.lock();
        let cap = self.default_capacity;
        let refill = self.default_refill;
        let b = buckets.entry(key.to_string()).or_insert_with(|| Bucket::new(cap, refill));
        b.take()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::thread::sleep;
    use std::time::Duration;

    #[test]
    fn allows_up_to_capacity() {
        let l = Limiter::new(3, 0.0); // No refill — easy to count.
        assert!(l.allow("k"));
        assert!(l.allow("k"));
        assert!(l.allow("k"));
        assert!(!l.allow("k"));
    }

    #[test]
    fn refills_over_time() {
        let l = Limiter::new(1, 100.0); // 100 tokens/sec.
        assert!(l.allow("k"));
        assert!(!l.allow("k"));
        sleep(Duration::from_millis(30));
        assert!(l.allow("k")); // ~3 tokens refilled in 30ms.
    }

    #[test]
    fn buckets_are_independent_per_key() {
        let l = Limiter::new(1, 0.0);
        assert!(l.allow("a"));
        assert!(!l.allow("a"));
        assert!(l.allow("b"));
    }
}
