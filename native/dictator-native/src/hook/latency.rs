//! How long the hook callbacks take: a lock-free histogram with 1 µs buckets up to 1 ms (and one bucket above).
//!
//! Windows drops a low-level hook whose callback is too slow (`LowLevelHooksTimeout`), so the helper measures every
//! keyboard and mouse callback (from entry to its decision, without `CallNextHookEx`, which runs the other
//! programs' hooks) and `hook.status` reports p50 / p99 / max. Recording is two relaxed atomic adds.

use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};

use serde_json::{Value, json};

/// Buckets 0..1000 hold [n, n+1) µs; the last one holds everything from 1 ms up.
const BUCKETS: usize = 1001;

#[derive(Debug)]
pub struct Latency {
    buckets: [AtomicU32; BUCKETS],
    count: AtomicU64,
    max_ns: AtomicU64,
}

impl Default for Latency {
    fn default() -> Self {
        Self::new()
    }
}

impl Latency {
    pub const fn new() -> Self {
        Self {
            buckets: [const { AtomicU32::new(0) }; BUCKETS],
            count: AtomicU64::new(0),
            max_ns: AtomicU64::new(0),
        }
    }

    pub fn record(&self, ns: u64) {
        let bucket = usize::try_from(ns / 1000).unwrap_or(BUCKETS - 1).min(BUCKETS - 1);
        self.buckets[bucket].fetch_add(1, Ordering::Relaxed);
        self.count.fetch_add(1, Ordering::Relaxed);
        self.max_ns.fetch_max(ns, Ordering::Relaxed);
    }

    pub fn reset(&self) {
        for bucket in &self.buckets {
            bucket.store(0, Ordering::Relaxed);
        }
        self.count.store(0, Ordering::Relaxed);
        self.max_ns.store(0, Ordering::Relaxed);
    }

    /// The upper edge (µs) of the bucket holding the `q` quantile; 1001 means "1 ms or more". None when empty.
    pub fn quantile_us(&self, q: f64) -> Option<u64> {
        let counts: Vec<u64> = self
            .buckets
            .iter()
            .map(|b| u64::from(b.load(Ordering::Relaxed)))
            .collect();
        let total: u64 = counts.iter().sum();
        if total == 0 {
            return None;
        }
        // The rank of the quantile, 1-based, rounded up: p99 of 100 samples is the 99th smallest.
        let rank = ((q.clamp(0.0, 1.0) * total as f64).ceil() as u64).max(1);
        let mut seen = 0;
        for (i, count) in counts.iter().enumerate() {
            seen += count;
            if seen >= rank {
                return Some(i as u64 + 1);
            }
        }
        Some(BUCKETS as u64)
    }

    pub fn to_json(&self) -> Value {
        json!({
            "count": self.count.load(Ordering::Relaxed),
            "p50_us": self.quantile_us(0.50),
            "p99_us": self.quantile_us(0.99),
            "max_us": self.max_ns.load(Ordering::Relaxed) as f64 / 1000.0,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quantiles_come_from_the_buckets() {
        let l = Latency::new();
        assert_eq!(l.quantile_us(0.99), None);
        for _ in 0..98 {
            l.record(3_500); // 3.5 µs -> bucket 3 -> "< 4 µs"
        }
        l.record(250_000);
        l.record(5_000_000); // 5 ms -> overflow bucket
        assert_eq!(l.quantile_us(0.50), Some(4));
        assert_eq!(l.quantile_us(0.98), Some(4));
        assert_eq!(l.quantile_us(0.99), Some(251));
        assert_eq!(l.quantile_us(1.0), Some(1001));
        let j = l.to_json();
        assert_eq!(j["count"], 100);
        assert_eq!(j["max_us"], 5000.0);
        l.reset();
        assert_eq!(l.quantile_us(0.5), None);
        assert_eq!(l.to_json()["count"], 0);
    }
}
