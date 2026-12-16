//! The helper's clock: QueryPerformanceCounter in nanoseconds, computed exactly like CPython's
//! `time.perf_counter_ns()` on Windows (`_PyTime_MulDiv(ticks, 10^9, frequency)` in `Python/pytime.c`).
//!
//! That is the clock Dictator's Python side stamps with (`dictation.clock.now`), so a hook or audio time (`at`,
//! `from_time`, ...) compares directly with Python's. On Python 3.13+ `time.monotonic_ns()` is the same clock; on
//! 3.12 it is `GetTickCount64` (milliseconds), so Python must compare with `perf_counter_ns`.

use std::sync::atomic::{AtomicI64, Ordering};

use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};

const SEC_TO_NS: i64 = 1_000_000_000;

/// Cached `QueryPerformanceFrequency` (fixed at boot; never 0 on Windows XP and later).
static FREQUENCY: AtomicI64 = AtomicI64::new(0);

fn frequency() -> i64 {
    let cached = FREQUENCY.load(Ordering::Relaxed);
    if cached > 0 {
        return cached;
    }
    let mut frequency = 0i64;
    // SAFETY: `frequency` outlives the call.
    let _ = unsafe { QueryPerformanceFrequency(&raw mut frequency) };
    let frequency = frequency.max(1);
    FREQUENCY.store(frequency, Ordering::Relaxed);
    frequency
}

/// `ticks * 10^9 / frequency` in two parts, as CPython does, so the result is bit-for-bit Python's.
pub fn ticks_to_ns(ticks: i64, frequency: i64) -> i64 {
    let intpart = ticks / frequency;
    let remaining = (ticks % frequency).saturating_mul(SEC_TO_NS) / frequency;
    intpart.saturating_mul(SEC_TO_NS).saturating_add(remaining)
}

/// Now, in nanoseconds on Python's `perf_counter_ns` clock. Cheap (no allocation, no lock): fine in a hook callback.
pub fn now_ns() -> u64 {
    let mut ticks = 0i64;
    // SAFETY: `ticks` outlives the call; QueryPerformanceCounter cannot fail on Windows XP and later.
    let _ = unsafe { QueryPerformanceCounter(&raw mut ticks) };
    u64::try_from(ticks_to_ns(ticks, frequency())).unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, Instant};

    #[test]
    fn conversion_matches_cpython_muldiv() {
        // 10 MHz (the usual QPC frequency): exactly 100 ns per tick.
        assert_eq!(ticks_to_ns(123_456_789, 10_000_000), 12_345_678_900);
        // An odd frequency: integer part + remainder part, each truncated like C integer division.
        let (ticks, freq) = (1_000_000_007_i64, 3_579_545_i64);
        let expected = (ticks / freq) * SEC_TO_NS + (ticks % freq) * SEC_TO_NS / freq;
        assert_eq!(ticks_to_ns(ticks, freq), expected);
        assert_eq!(ticks_to_ns(0, freq), 0);
        // Large uptimes do not overflow (100 days at 10 MHz).
        assert_eq!(ticks_to_ns(86_400_000_000_000, 10_000_000), 8_640_000_000_000_000);
    }

    #[test]
    fn the_clock_is_monotonic_and_ticks_at_the_rate_of_instant() {
        let (a, start) = (now_ns(), Instant::now());
        std::thread::sleep(Duration::from_millis(30));
        let (b, elapsed) = (now_ns(), start.elapsed());
        assert!(b > a);
        let diff = i128::from(b - a) - i128::try_from(elapsed.as_nanos()).unwrap();
        assert!(diff.abs() < 1_000_000, "QPC and Instant disagree by {diff} ns");
    }
}
