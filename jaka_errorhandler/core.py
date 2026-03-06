import os
import time
from collections import defaultdict
from contextlib import contextmanager
from threading import Lock
from jaka_logger import Logger

# ---------------------------------------------------------------------------
# Valid strategies
# ---------------------------------------------------------------------------
STRATEGIES = {"WARN", "LOG", "RAISE", "RECOVER", "RETRY", "IGNORE"}

# Map strategy -> log level used when writing the error
_STRATEGY_LEVEL = {
    "WARN":    "warning",
    "LOG":     "warning",
    "RAISE":   "error",
    "RECOVER": "error",
    "RETRY":   "warning",
    # IGNORE never reaches the logger
}


class RecoveryError(Exception):
    """Raised when strategy=RECOVER and the recovery_callback itself fails."""
    def __init__(self, original_exc, recovery_exc):
        self.original_exc  = original_exc
        self.recovery_exc  = recovery_exc
        super(RecoveryError, self).__init__(
            "Recovery failed ({}) while handling: {}".format(recovery_exc, original_exc)
        )


class RetryExhaustedError(Exception):
    """Raised when strategy=RETRY and all attempts have failed."""
    def __init__(self, original_exc, attempts):
        self.original_exc = original_exc
        self.attempts     = attempts
        super(RetryExhaustedError, self).__init__(
            "Retry exhausted after {} attempt(s): {}".format(attempts, original_exc)
        )


class ErrorStats(object):
    """
    Immutable snapshot of error handler statistics.

    Attributes
    ----------
    total        : int   Total number of handle() calls (excluding IGNORE).
    by_type      : dict  {exception_class_name: count}
    by_strategy  : dict  {strategy_string: count}
    suppressed   : int   Errors suppressed by deduplication.
    """
    def __init__(self, total, by_type, by_strategy, suppressed):
        self.total       = total
        self.by_type     = dict(by_type)
        self.by_strategy = dict(by_strategy)
        self.suppressed  = suppressed

    def __repr__(self):
        return (
            "ErrorStats(total={}, suppressed={}, by_type={}, by_strategy={})".format(
                self.total, self.suppressed, self.by_type, self.by_strategy
            )
        )


class ErrorHandler(object):
    """
    Thread-safe error handler built on top of jaka_logger.

    Parameters
    ----------
    log_dir      : str       Directory for log file. Created lazily on first handle().
    log_filename : str|None  Defaults to "<project_name>_error.log".
    project_name : str|None  Inferred from log_dir basename when None.
    min_level    : str       Minimum log level for the internal Logger (default "DEBUG").
    console      : bool      Echo to stdout via Logger (default False).
    dedup_window : float     Seconds to suppress duplicate errors (default 0 = disabled).

    Unified callback system
    -----------------------
    Register once on the error handler. The callback signature is:

        callback(level, message, exc, context, strategy)

    - level    : str        e.g. "WARNING", "ERROR"
    - message  : str        formatted log message
    - exc      : Exception  the original exception (or None for plain log calls)
    - context  : dict       metadata dict (or None)
    - strategy : str|None   e.g. "WARN", "RETRY" -- or None when the call came
                            from a direct eh.logger.info/warning/... call rather
                            than through handle()

    Use `strategy is None` to distinguish direct logger calls from handle() calls.

    Strategies accepted by handle()
    --------------------------------
    "WARN" / "LOG"  -- log at WARNING, return normally            (default)
    "RAISE"         -- log at ERROR, then re-raise
    "RECOVER"       -- log at ERROR, call recovery_callback once;
                       raises RecoveryError if that callback fails
    "RETRY"         -- retry retry_target up to max_retries times with delay;
                       raises RetryExhaustedError if all attempts fail
    "IGNORE"        -- swallow silently (no log, no callbacks, not counted)

    Context manager
    ---------------
    with eh.catch(context={"step": "brew"}, strategy="RECOVER",
                  recovery_callback=safe_home, retry_target=fn):
        cobot.move()

    Statistics
    ----------
    snapshot = eh.stats          # ErrorStats object
    eh.reset_stats()             # zero all counters
    """

    def __init__(
        self,
        log_dir="logs",
        log_filename=None,
        project_name=None,
        min_level="DEBUG",
        console=False,
        dedup_window=0,
    ):
        self._log_dir      = log_dir
        self._project_name = project_name or os.path.basename(os.path.abspath(log_dir))

        if log_filename is None:
            log_filename = "{}_error.log".format(self._project_name)
        self._log_filename = log_filename

        self.logger = Logger(
            log_dir=log_dir,
            log_filename=log_filename,
            console=console,
            min_level=min_level,
        )

        # {original_cb: bridge_cb} -- bridge is what's registered on the Logger
        self._callbacks = {}
        self._lock      = Lock()

        # Deduplication state
        self._dedup_window   = dedup_window
        self._dedup_key      = None
        self._dedup_count    = 0
        self._dedup_first_ts = 0.0

        # Statistics counters
        self._stat_total      = 0
        self._stat_suppressed = 0
        self._stat_by_type     = defaultdict(int)
        self._stat_by_strategy = defaultdict(int)

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def register_callback(self, callback):
        """Register callback(level, message, exc, context, strategy).

        Wired into the logger so it fires on ALL log calls:
        - strategy is None  when triggered by a direct eh.logger.xxx() call
        - strategy is a str when triggered by eh.handle() / eh.catch()

        Registering the same callable twice is a no-op.
        """
        with self._lock:
            if callback in self._callbacks:
                return

            def bridge(level, message, exc, context, _cb=callback):
                try:
                    _cb(level, message, exc, context, None)
                except Exception:
                    pass

            self._callbacks[callback] = bridge
            self.logger.register_callback(bridge)

    def unregister_callback(self, callback):
        """Remove a callback from both the error handler and the logger.
        Safe to call if the callback was never registered.
        """
        with self._lock:
            bridge = self._callbacks.pop(callback, None)
        if bridge is not None:
            self.logger.unregister_callback(bridge)

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    @property
    def stats(self):
        """Return an ErrorStats snapshot of current counters (thread-safe)."""
        with self._lock:
            return ErrorStats(
                total      = self._stat_total,
                by_type    = self._stat_by_type,
                by_strategy= self._stat_by_strategy,
                suppressed = self._stat_suppressed,
            )

    def reset_stats(self):
        """Zero all statistics counters."""
        with self._lock:
            self._stat_total      = 0
            self._stat_suppressed = 0
            self._stat_by_type     = defaultdict(int)
            self._stat_by_strategy = defaultdict(int)

    def _record_stat(self, exc, strategy_upper):
        """Increment counters for a handled (non-suppressed) error."""
        with self._lock:
            self._stat_total += 1
            self._stat_by_type[type(exc).__name__] += 1
            self._stat_by_strategy[strategy_upper] += 1

    def _record_suppressed(self):
        with self._lock:
            self._stat_suppressed += 1

    # ------------------------------------------------------------------
    # Input validation
    # ------------------------------------------------------------------

    @staticmethod
    def _coerce_exc(exc):
        """Ensure exc is an Exception instance.

        If a non-Exception is passed (string, int, None, etc.) wrap it in a
        TypeError so handle() always has a real exception to work with.
        """
        if isinstance(exc, BaseException):
            return exc
        return TypeError(
            "handle() received a non-Exception argument: {!r} ({})".format(
                exc, type(exc).__name__
            )
        )

    # ------------------------------------------------------------------
    # Deduplication helpers
    # ------------------------------------------------------------------

    def _dedup_fingerprint(self, exc):
        return (type(exc).__name__, str(exc))

    def _check_dedup(self, exc):
        """Returns (should_suppress, flush_msg)."""
        if self._dedup_window <= 0:
            return False, ""

        now = time.time()
        key = self._dedup_fingerprint(exc)

        with self._lock:
            if (key == self._dedup_key
                    and now - self._dedup_first_ts < self._dedup_window):
                self._dedup_count += 1
                return True, ""

            flush_msg = ""
            if self._dedup_count > 0:
                flush_msg = (
                    "[dedup] '{}' suppressed {} more time(s) in the last {:.1f}s".format(
                        "{}:{}".format(*self._dedup_key),
                        self._dedup_count,
                        self._dedup_window,
                    )
                )

            self._dedup_key      = key
            self._dedup_count    = 0
            self._dedup_first_ts = now

        return False, flush_msg

    # ------------------------------------------------------------------
    # Internal log + callback dispatch
    # ------------------------------------------------------------------

    def _log_and_notify(self, exc, context, strategy_upper, log_msg):
        """Write to the log file then fire callbacks with the real strategy.

        Bridges are detached before the logger write to prevent double-firing,
        then reattached immediately after. Originals are then called directly
        with the real strategy value.
        """
        with self._lock:
            pairs = list(self._callbacks.items())

        for _orig, bridge in pairs:
            self.logger.unregister_callback(bridge)

        level_method = _STRATEGY_LEVEL.get(strategy_upper, "error")
        getattr(self.logger, level_method)(log_msg, exc=exc, context=context)

        for _orig, bridge in pairs:
            self.logger.register_callback(bridge)

        level_upper = _STRATEGY_LEVEL.get(strategy_upper, "error").upper()
        for original, _bridge in pairs:
            try:
                original(level_upper, log_msg, exc, context, strategy_upper)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Core handler
    # ------------------------------------------------------------------

    def handle(
        self,
        exc,
        context=None,
        strategy="WARN",
        recovery_callback=None,
        max_retries=3,
        retry_delay=1.0,
        retry_target=None,
    ):
        """Handle an exception according to the chosen strategy.

        Parameters
        ----------
        exc               : Exception  (non-Exception values are wrapped in TypeError)
        context           : dict|None
        strategy          : str        one of STRATEGIES (case-insensitive)
        recovery_callback : callable   used by RECOVER
        max_retries       : int        RETRY: maximum attempt count (default 3)
        retry_delay       : float      RETRY: seconds between attempts (default 1.0)
        retry_target      : callable   RETRY: callable to retry; if None,
                            raises RetryExhaustedError immediately.

        Returns
        -------
        True   -- error handled without raising
        result -- return value of retry_target if RETRY succeeded

        Raises
        ------
        ValueError           -- unknown strategy
        exc                  -- strategy=RAISE
        RecoveryError        -- strategy=RECOVER, recovery_callback raised
        RetryExhaustedError  -- strategy=RETRY, all attempts failed
        """
        exc = self._coerce_exc(exc)

        strategy_upper = strategy.upper()
        if strategy_upper not in STRATEGIES:
            raise ValueError(
                "Unknown strategy '{}'. Choose from: {}".format(
                    strategy, ", ".join(sorted(STRATEGIES))
                )
            )

        context = context or {}

        # IGNORE fast-path -- no log, no callbacks, not counted in stats
        if strategy_upper == "IGNORE":
            return True

        # Deduplication check
        suppress, flush_msg = self._check_dedup(exc)
        if flush_msg:
            self.logger.warning(flush_msg, context=context)
        if suppress:
            self._record_suppressed()
            return True

        # Record stat for this error
        self._record_stat(exc, strategy_upper)

        log_msg = "{} | Context: {}".format(repr(exc), context)

        # ---- RETRY -------------------------------------------------------
        if strategy_upper == "RETRY":
            if retry_target is None:
                self._log_and_notify(exc, context, strategy_upper, log_msg)
                raise RetryExhaustedError(exc, 0)

            last_exc = exc
            for attempt in range(1, max_retries + 1):
                try:
                    result = retry_target()
                    self.logger.warning(
                        "Retry succeeded on attempt {}/{}: {}".format(
                            attempt, max_retries, repr(exc)
                        ),
                        context=context,
                    )
                    return result
                except Exception as retry_exc:
                    last_exc = retry_exc
                    msg = "{} | attempt {}/{} | Context: {}".format(
                        repr(retry_exc), attempt, max_retries, context
                    )
                    self._log_and_notify(retry_exc, context, strategy_upper, msg)
                    if attempt < max_retries:
                        time.sleep(retry_delay)

            raise RetryExhaustedError(last_exc, max_retries)

        # ---- All other strategies ----------------------------------------
        self._log_and_notify(exc, context, strategy_upper, log_msg)

        if strategy_upper == "RAISE":
            raise exc

        if strategy_upper == "RECOVER":
            if recovery_callback is not None:
                try:
                    recovery_callback()
                except Exception as rec_exc:
                    self.logger.error(
                        "Recovery failed: {}".format(rec_exc),
                        exc=rec_exc,
                        context=context,
                    )
                    raise RecoveryError(exc, rec_exc)

        return True

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    @contextmanager
    def catch(
        self,
        context=None,
        strategy="WARN",
        recovery_callback=None,
        max_retries=3,
        retry_delay=1.0,
        retry_target=None,
    ):
        """Context manager that calls handle() on any exception in the block.

        with eh.catch(context={"step": "brew"}, strategy="RECOVER",
                      recovery_callback=safe_home):
            cobot.move_to(POUR_POSITION)

        with eh.catch(strategy="RETRY", retry_target=connect, max_retries=5):
            connect()

        strategy=RAISE re-raises after logging; all others swallow.
        """
        try:
            yield
        except Exception as exc:
            self.handle(
                exc,
                context=context,
                strategy=strategy,
                recovery_callback=recovery_callback,
                max_retries=max_retries,
                retry_delay=retry_delay,
                retry_target=retry_target,
            )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self):
        """Unregister all callbacks from the logger and close it."""
        with self._lock:
            pairs = list(self._callbacks.items())
            self._callbacks.clear()
        for _orig, bridge in pairs:
            self.logger.unregister_callback(bridge)
        self.logger.close()

    # ------------------------------------------------------------------
    # Dunder
    # ------------------------------------------------------------------

    def __repr__(self):
        return (
            "ErrorHandler(log_path={!r}, project_name={!r}, dedup_window={!r})".format(
                self.logger.log_path, self._project_name, self._dedup_window
            )
        )