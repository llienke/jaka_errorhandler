# jaka_errorhandler

Thread-safe error handler built on top of [jaka_logger](https://github.com/llienke/jaka_logger).

Whereas the logger is a **recording tool** (it writes what happened), the error handler is a **decision tool** — it decides what to do about an exception: log it, re-raise it, attempt recovery, retry the operation, or swallow it entirely.

---

## Installation

```bash
pip install git+https://github.com/llienke/jaka_logger.git@v1.1.0
pip install -e .
```

---

## Quick start

```python
from jaka_error_handler import ErrorHandler

eh = ErrorHandler(log_dir="logs", project_name="my_project")

try:
    risky_operation()
except Exception as e:
    eh.handle(e, context={"step": "risky_operation"}, strategy="WARN")
```

Or with the context manager:

```python
with eh.catch(context={"step": "risky_operation"}, strategy="WARN"):
    risky_operation()
```

---

## Strategies

| Strategy        | Log level | Behaviour                                                    |
|-----------------|-----------|--------------------------------------------------------------|
| `"WARN"` / `"LOG"` | WARNING | Log and return normally (default)                         |
| `"RAISE"`       | ERROR     | Log, then re-raise the original exception                    |
| `"RECOVER"`     | ERROR     | Log, call `recovery_callback`; raises `RecoveryError` if it fails |
| `"RETRY"`       | WARNING   | Retry `retry_target` up to `max_retries` times with `retry_delay` seconds between attempts; raises `RetryExhaustedError` on exhaustion |
| `"IGNORE"`      | —         | Swallow silently — no log, no callbacks, not counted in stats |

All strategy strings are case-insensitive.

---

## handle()

```python
eh.handle(
    exc,                    # Exception to handle (non-Exception values are wrapped)
    context=None,           # Optional dict of metadata written to the log
    strategy="WARN",        # One of the strategies above
    recovery_callback=None, # Callable used by RECOVER
    retry_target=None,      # Callable to retry, used by RETRY
    max_retries=3,          # RETRY: maximum number of attempts
    retry_delay=1.0,        # RETRY: seconds between attempts
)
```

Returns `True` on success, or the return value of `retry_target` if RETRY succeeded.

---

## catch() — context manager

Drop-in replacement for `try / except / handle()`:

```python
# WARN — log and continue
with eh.catch(context={"step": "brew"}, strategy="WARN"):
    cobot.move_to(POUR_POSITION)

# RECOVER — attempt fallback
with eh.catch(strategy="RECOVER", recovery_callback=cobot.safe_home):
    cobot.move_to(POUR_POSITION)

# RETRY — retry the same callable
with eh.catch(strategy="RETRY", retry_target=connect, max_retries=5, retry_delay=2.0):
    connect()

# RAISE — log then propagate
with eh.catch(strategy="RAISE"):
    critical_operation()
```

---

## Unified callbacks

Register once — the callback fires for **both** `handle()` calls and direct `eh.logger` calls:

```python
def my_callback(level, message, exc, context, strategy):
    if strategy is None:
        # Triggered by a direct eh.logger.info/warning/... call
        sse_queue.put({"level": level, "msg": message})
    else:
        # Triggered by eh.handle() / eh.catch()
        sse_queue.put({"level": level, "msg": message, "strategy": strategy})

eh.register_callback(my_callback)
eh.unregister_callback(my_callback)
```

Callback signature: `(level: str, message: str, exc: Exception|None, context: dict|None, strategy: str|None)`

---

## Deduplication

Suppress repeated identical errors within a time window:

```python
eh = ErrorHandler(log_dir="logs", dedup_window=5.0)  # 5-second window

# Only the first call writes to the log; the next 99 are suppressed.
for _ in range(100):
    eh.handle(ConnectionError("timeout"))

# When a different error arrives (or the window expires), a summary is logged:
# [dedup] 'ConnectionError:timeout' suppressed 99 more time(s) in the last 5.0s
```

---

## Statistics

```python
eh.handle(ValueError("a"), strategy="WARN")
eh.handle(ConnectionError("b"), strategy="RETRY", retry_target=fn, max_retries=2)

s = eh.stats          # ErrorStats snapshot — thread-safe, non-destructive
s.total               # 2  (IGNORE calls are not counted)
s.by_type             # {"ValueError": 1, "ConnectionError": 1}
s.by_strategy         # {"WARN": 1, "RETRY": 1}
s.suppressed          # number of dedup-suppressed calls

eh.reset_stats()      # zero all counters
```

---

## Input validation

Passing a non-Exception to `handle()` does not crash the handler. The value is
wrapped in a `TypeError` and handled normally so the rest of the pipeline
(logging, callbacks, stats) continues to work:

```python
eh.handle("oops, not an exception", strategy="WARN")
# Logs: TypeError: handle() received a non-Exception argument: 'oops, not an exception' (str)
```

---

## Lifecycle

```python
eh.close()   # flushes and closes the internal logger, clears all callbacks
repr(eh)     # ErrorHandler(log_path='...', project_name='...', dedup_window=0)
```

---

## Running tests

```bash
python tests/unit_test.py
```