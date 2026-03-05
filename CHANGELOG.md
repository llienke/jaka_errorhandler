# Changelog

## v1.0.0 — 2025

Initial release.

### Features
- **Strategy dispatch** — `WARN`, `LOG`, `RAISE`, `RECOVER`, `RETRY`, `IGNORE`
- **`handle(exc, context, strategy, ...)`** — core error handling method
- **`catch()` context manager** — drop-in for `try/except/handle()`
- **Unified callback system** — single registration covers both `handle()` and direct `logger` calls; `strategy=None` distinguishes them
- **Deduplication** — `dedup_window` suppresses repeated identical errors within a time window
- **Statistics** — `eh.stats` snapshot with `total`, `by_type`, `by_strategy`, `suppressed`; `eh.reset_stats()`
- **Input validation** — non-`Exception` values passed to `handle()` are wrapped in `TypeError` rather than crashing
- **`RecoveryError`** — raised when `strategy=RECOVER` and the recovery callback itself fails
- **`RetryExhaustedError`** — raised when `strategy=RETRY` exhausts all attempts
- Built on [jaka_logger v1.1.0](https://github.com/llienke/jaka_logger)
- Thread-safe throughout; compatible with Python 3.5+
