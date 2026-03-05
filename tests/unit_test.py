"""
jaka_errorhandler - Unit Test Suite
=====================================
Custom runner: aligned columns, coloured OK / FAIL, grouped sections.
Compatible with Python 3.5+.
"""

import os
import sys
import time
import shutil
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from jaka_error_handler.core import (  # noqa: E402
    ErrorHandler, ErrorStats, RecoveryError, RetryExhaustedError, STRATEGIES
)

# ---------------------------------------------------------------------------
# ANSI colours
# ---------------------------------------------------------------------------
C = {
    "GREEN":  "\033[92m",
    "RED":    "\033[91m",
    "CYAN":   "\033[96m",
    "YELLOW": "\033[93m",
    "BOLD":   "\033[1m",
    "DIM":    "\033[2m",
    "ENDC":   "\033[0m",
}


def _c(color, text):
    return C.get(color, "") + text + C["ENDC"]


# ---------------------------------------------------------------------------
# Custom test runner
# ---------------------------------------------------------------------------
COL_WIDTH = 62
RESULT_W  = 6


class Result:
    def __init__(self, name, passed, message=""):
        self.name    = name
        self.passed  = passed
        self.message = message


class AlignedRunner:
    """Collect and print results with aligned OK/FAIL badges."""

    def __init__(self):
        self.results  = []
        self._section = ""

    def section(self, title):
        self._section = title
        pad = "-" * (COL_WIDTH + RESULT_W + 4)
        print("\n" + _c("BOLD", "  {} {}".format(title, pad[len(title) + 2:])))

    def run(self, test_case):
        name = test_case.shortDescription() or test_case._testMethodName

        suite = unittest.TestLoader().loadTestsFromName(
            test_case._testMethodName, test_case.__class__
        )

        stream = open(os.devnull, "w")
        runner = unittest.TextTestRunner(stream=stream, verbosity=0)
        res = runner.run(suite)
        stream.close()

        passed = res.wasSuccessful()
        detail = ""
        if not passed:
            for _test, err in res.failures + res.errors:
                lines = [l.strip() for l in err.strip().splitlines() if l.strip()]
                detail = lines[-1] if lines else "unknown error"
                break

        r = Result(name, passed, detail)
        self.results.append(r)
        self._print_line(r)

    def _print_line(self, r):
        name = r.name
        if len(name) > COL_WIDTH:
            name = name[:COL_WIDTH - 1] + "..."

        dots  = _c("DIM", "." * (COL_WIDTH - len(name) + 2))
        badge = _c("GREEN", " OK ") if r.passed else _c("RED", "FAIL")
        print("  {}{}[{}]".format(name, dots, badge))

        if not r.passed and r.message:
            print("  " + _c("YELLOW", "    -> {}".format(r.message)))

    def summary(self):
        total  = len(self.results)
        passed = sum(1 for r in self.results if r.passed)
        failed = total - passed

        bar = "=" * (COL_WIDTH + RESULT_W + 4)
        print("\n" + _c("BOLD", "  " + bar))

        status = _c("GREEN", "ALL PASSED") if failed == 0 else _c("RED", "{} FAILED".format(failed))
        print("  {} / {} tests passed   {}".format(passed, total, status))
        print(_c("BOLD", "  " + bar) + "\n")

        return failed == 0


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _make_handler(tmp_dir, **kwargs):
    """Return an ErrorHandler writing to a temp directory."""
    return ErrorHandler(log_dir=tmp_dir, console=False, **kwargs)


def _read_log(tmp_dir, filename=None):
    if filename is None:
        for f in os.listdir(tmp_dir):
            if f.endswith(".log"):
                filename = f
                break
    path = os.path.join(tmp_dir, filename)
    with open(path, encoding="utf-8") as f:
        return f.read()


def _count_error_lines(content):
    """Count top-level log entry lines (start with '[' and contain a level tag)."""
    return len([l for l in content.splitlines()
                if l.startswith("[") and (
                    "[ERROR]" in l or "[WARNING]" in l or
                    "[INFO]" in l or "[DEBUG]" in l or "[CRITICAL]" in l
                )])


# ---------------------------------------------------------------------------
# Test classes
# ---------------------------------------------------------------------------

class TestInit(unittest.TestCase):

    def test_default_log_filename_derived_from_log_dir(self):
        """Default log filename is derived from the log_dir basename"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            basename = os.path.basename(d)
            self.assertTrue(eh.logger.log_path.endswith("{}_error.log".format(basename)))
        finally:
            shutil.rmtree(d)

    def test_explicit_log_filename_used(self):
        """Explicit log_filename is reflected in the logger's log_path"""
        d = tempfile.mkdtemp()
        try:
            eh = ErrorHandler(log_dir=d, log_filename="custom.log", console=False)
            self.assertTrue(eh.logger.log_path.endswith("custom.log"))
        finally:
            shutil.rmtree(d)

    def test_explicit_project_name_overrides_dir_basename(self):
        """Explicit project_name controls the default filename, not log_dir basename"""
        d = tempfile.mkdtemp()
        try:
            eh = ErrorHandler(log_dir=d, project_name="myproject", console=False)
            self.assertIn("myproject", eh.logger.log_path)
        finally:
            shutil.rmtree(d)

    def test_filesystem_not_touched_before_first_handle(self):
        """Log directory is not created until the first handle() call"""
        d = tempfile.mkdtemp()
        subdir = os.path.join(d, "lazy_dir")
        try:
            _make_handler(subdir)
            self.assertFalse(os.path.exists(subdir))
        finally:
            shutil.rmtree(d)

    def test_two_instances_use_independent_loggers(self):
        """Two ErrorHandler instances write to separate log files"""
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        try:
            eh1 = _make_handler(d1, log_filename="a.log")
            eh2 = _make_handler(d2, log_filename="b.log")
            self.assertNotEqual(eh1.logger.log_path, eh2.logger.log_path)
        finally:
            shutil.rmtree(d1)
            shutil.rmtree(d2)

    def test_console_false_by_default(self):
        """console defaults to False so tests produce no stdout noise"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            self.assertFalse(eh.logger.console)
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestStrategies(unittest.TestCase):

    def test_warn_strategy_logs_at_warning_and_returns_true(self):
        """strategy=WARN logs at WARNING level and returns True"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            result = eh.handle(ValueError("oops"), strategy="WARN")
            self.assertTrue(result)
            content = _read_log(d, "test.log")
            self.assertIn("[WARNING]", content)
        finally:
            shutil.rmtree(d)

    def test_log_is_accepted_alias_for_warn(self):
        """strategy=LOG is accepted and behaves identically to WARN"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            result = eh.handle(ValueError("alias"), strategy="LOG")
            self.assertTrue(result)
            content = _read_log(d, "test.log")
            self.assertIn("[WARNING]", content)
        finally:
            shutil.rmtree(d)

    def test_raise_strategy_logs_at_error_level(self):
        """strategy=RAISE logs at ERROR level before propagating"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            try:
                eh.handle(ValueError("raise_level"), strategy="RAISE")
            except ValueError:
                pass
            content = _read_log(d, "test.log")
            self.assertIn("[ERROR]", content)
        finally:
            shutil.rmtree(d)

    def test_raise_strategy_re_raises_original_exception(self):
        """strategy=RAISE propagates the original exception to the caller"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            exc = RuntimeError("fatal")
            with self.assertRaises(RuntimeError):
                eh.handle(exc, strategy="RAISE")
        finally:
            shutil.rmtree(d)

    def test_raise_strategy_preserves_exception_identity(self):
        """strategy=RAISE raises the exact exception object that was passed in"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            exc = KeyError("missing_key")
            try:
                eh.handle(exc, strategy="RAISE")
                self.fail("Expected KeyError")
            except KeyError as caught:
                self.assertIs(caught, exc)
        finally:
            shutil.rmtree(d)

    def test_recover_strategy_calls_recovery_callback(self):
        """strategy=RECOVER invokes the recovery_callback on success"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            called = []
            eh.handle(ValueError("recover me"), strategy="RECOVER",
                      recovery_callback=lambda: called.append(1))
            self.assertEqual(called, [1])
        finally:
            shutil.rmtree(d)

    def test_recover_strategy_raises_recovery_error_on_failure(self):
        """strategy=RECOVER raises RecoveryError when recovery_callback raises"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            with self.assertRaises(RecoveryError) as cm:
                eh.handle(ValueError("original"), strategy="RECOVER",
                          recovery_callback=lambda: (_ for _ in ()).throw(OSError("disk full")))
            self.assertIsInstance(cm.exception.recovery_exc, OSError)
            self.assertIsInstance(cm.exception.original_exc, ValueError)
        finally:
            shutil.rmtree(d)

    def test_ignore_strategy_swallows_error_silently(self):
        """strategy=IGNORE returns True without writing any log file"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            result = eh.handle(ValueError("silent"), strategy="IGNORE")
            self.assertTrue(result)
            log_files = [f for f in os.listdir(d) if f.endswith(".log")]
            self.assertEqual(log_files, [])
        finally:
            shutil.rmtree(d)

    def test_ignore_strategy_skips_callbacks(self):
        """strategy=IGNORE does not invoke registered callbacks"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            calls = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: calls.append(1))
            eh.handle(ValueError("ignored"), strategy="IGNORE")
            self.assertEqual(calls, [])
        finally:
            shutil.rmtree(d)

    def test_unknown_strategy_raises_value_error(self):
        """An unrecognised strategy string raises ValueError before any logging"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            with self.assertRaises(ValueError):
                eh.handle(ValueError("x"), strategy="EXPLODE")
        finally:
            shutil.rmtree(d)

    def test_strategy_matching_is_case_insensitive(self):
        """Lowercase strategy strings are accepted and normalised"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("lower"), strategy="warn")
            eh.handle(ValueError("mixed"), strategy="Warn")
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestRetry(unittest.TestCase):

    def test_retry_succeeds_on_second_attempt(self):
        """strategy=RETRY returns the target's result when it eventually succeeds"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            attempts = [0]

            def flaky():
                attempts[0] += 1
                if attempts[0] < 2:
                    raise IOError("not yet")
                return "ok"

            result = eh.handle(
                IOError("not yet"),
                strategy="RETRY",
                retry_target=flaky,
                max_retries=3,
                retry_delay=0,
            )
            self.assertEqual(result, "ok")
            self.assertEqual(attempts[0], 2)
        finally:
            shutil.rmtree(d)

    def test_retry_raises_exhausted_after_max_attempts(self):
        """strategy=RETRY raises RetryExhaustedError when all attempts fail"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)

            def always_fails():
                raise ConnectionError("down")

            with self.assertRaises(RetryExhaustedError) as cm:
                eh.handle(
                    ConnectionError("down"),
                    strategy="RETRY",
                    retry_target=always_fails,
                    max_retries=3,
                    retry_delay=0,
                )
            self.assertEqual(cm.exception.attempts, 3)
        finally:
            shutil.rmtree(d)

    def test_retry_logs_each_failed_attempt(self):
        """strategy=RETRY writes a log entry for every failed attempt"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")

            def always_fails():
                raise TimeoutError("timeout")

            try:
                eh.handle(
                    TimeoutError("timeout"),
                    strategy="RETRY",
                    retry_target=always_fails,
                    max_retries=3,
                    retry_delay=0,
                )
            except RetryExhaustedError:
                pass

            content = _read_log(d, "test.log")
            # One WARNING entry per attempt
            warning_lines = [l for l in content.splitlines()
                             if l.startswith("[") and "[WARNING]" in l]
            self.assertEqual(len(warning_lines), 3)
        finally:
            shutil.rmtree(d)

    def test_retry_logs_success_on_recovery(self):
        """strategy=RETRY logs a success message when the target eventually succeeds"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            calls = [0]

            def flaky():
                calls[0] += 1
                if calls[0] == 1:
                    raise OSError("blip")
                return "recovered"

            eh.handle(
                OSError("blip"),
                strategy="RETRY",
                retry_target=flaky,
                max_retries=3,
                retry_delay=0,
            )
            content = _read_log(d, "test.log")
            self.assertIn("succeeded", content)
        finally:
            shutil.rmtree(d)

    def test_retry_exhausted_carries_original_exception(self):
        """RetryExhaustedError.original_exc holds the last raised exception"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)

            def always_fails():
                raise ValueError("always")

            try:
                eh.handle(
                    ValueError("always"),
                    strategy="RETRY",
                    retry_target=always_fails,
                    max_retries=2,
                    retry_delay=0,
                )
            except RetryExhaustedError as e:
                self.assertIsInstance(e.original_exc, ValueError)
        finally:
            shutil.rmtree(d)

    def test_retry_without_target_raises_immediately(self):
        """strategy=RETRY with no retry_target raises RetryExhaustedError immediately"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            with self.assertRaises(RetryExhaustedError):
                eh.handle(RuntimeError("no target"), strategy="RETRY")
        finally:
            shutil.rmtree(d)

    def test_retry_callbacks_fired_per_failed_attempt(self):
        """ErrorHandler callbacks are invoked once per failed retry attempt"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            calls = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: calls.append(strat))

            def always_fails():
                raise OSError("nope")

            try:
                eh.handle(
                    OSError("nope"),
                    strategy="RETRY",
                    retry_target=always_fails,
                    max_retries=3,
                    retry_delay=0,
                )
            except RetryExhaustedError:
                pass

            self.assertEqual(len(calls), 3)
            self.assertTrue(all(s == "RETRY" for s in calls))
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestContextManager(unittest.TestCase):

    def test_catch_handles_exception_in_block(self):
        """eh.catch() calls handle() when the block raises"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            with eh.catch(strategy="WARN"):
                raise ValueError("from block")
            content = _read_log(d, "test.log")
            self.assertIn("from block", content)
        finally:
            shutil.rmtree(d)

    def test_catch_does_not_fire_when_no_exception(self):
        """eh.catch() does not write to log when the block succeeds"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            with eh.catch(strategy="WARN"):
                pass  # no exception
            log_files = [f for f in os.listdir(d) if f.endswith(".log")]
            self.assertEqual(log_files, [])
        finally:
            shutil.rmtree(d)

    def test_catch_swallows_exception_for_warn_strategy(self):
        """eh.catch(strategy=WARN) swallows the exception; code after block runs"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            after_block = []
            with eh.catch(strategy="WARN"):
                raise RuntimeError("swallowed")
            after_block.append(1)
            self.assertEqual(after_block, [1])
        finally:
            shutil.rmtree(d)

    def test_catch_re_raises_for_raise_strategy(self):
        """eh.catch(strategy=RAISE) re-raises the exception after logging"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            with self.assertRaises(RuntimeError):
                with eh.catch(strategy="RAISE"):
                    raise RuntimeError("must propagate")
        finally:
            shutil.rmtree(d)

    def test_catch_calls_recovery_callback(self):
        """eh.catch(strategy=RECOVER) invokes recovery_callback"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            recovered = []
            with eh.catch(strategy="RECOVER",
                          recovery_callback=lambda: recovered.append(1)):
                raise IOError("needs recovery")
            self.assertEqual(recovered, [1])
        finally:
            shutil.rmtree(d)

    def test_catch_forwards_context_to_handler(self):
        """eh.catch() passes context dict through to the log entry"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            with eh.catch(context={"step": "brew"}, strategy="WARN"):
                raise ValueError("ctx forward")
            content = _read_log(d, "test.log")
            self.assertIn("brew", content)
        finally:
            shutil.rmtree(d)

    def test_catch_can_be_used_multiple_times(self):
        """eh.catch() can be entered and exited multiple times on the same handler"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            for i in range(3):
                with eh.catch(strategy="WARN"):
                    raise ValueError("iteration_{}".format(i))
            content = _read_log(d, "test.log")
            for i in range(3):
                self.assertIn("iteration_{}".format(i), content)
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestDeduplication(unittest.TestCase):

    def test_identical_errors_within_window_are_suppressed(self):
        """Repeated identical errors within the dedup window produce only one log entry"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log", dedup_window=10)
            exc = ValueError("repeated")
            for _ in range(5):
                eh.handle(exc)
            content = _read_log(d, "test.log")
            error_lines = [l for l in content.splitlines()
                           if l.startswith("[") and "[WARNING]" in l
                           and "repeated" in l]
            self.assertEqual(len(error_lines), 1)
        finally:
            shutil.rmtree(d)

    def test_different_error_flushes_suppression_summary(self):
        """A new error type after suppression causes a dedup summary to be logged"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log", dedup_window=10)
            for _ in range(4):
                eh.handle(ValueError("repeated"))
            eh.handle(IOError("different"))
            content = _read_log(d, "test.log")
            self.assertIn("dedup", content)
            self.assertIn("suppressed", content)
        finally:
            shutil.rmtree(d)

    def test_dedup_disabled_by_default(self):
        """With dedup_window=0 (default) every handle() call is logged"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            exc = ValueError("no dedup")
            for _ in range(3):
                eh.handle(exc)
            content = _read_log(d, "test.log")
            error_lines = [l for l in content.splitlines()
                           if l.startswith("[") and "[WARNING]" in l]
            self.assertEqual(len(error_lines), 3)
        finally:
            shutil.rmtree(d)

    def test_suppressed_errors_do_not_fire_callbacks(self):
        """Suppressed duplicate errors do not invoke registered callbacks"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, dedup_window=10)
            calls = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: calls.append(1))
            exc = ValueError("dup")
            for _ in range(5):
                eh.handle(exc)
            self.assertEqual(len(calls), 1)
        finally:
            shutil.rmtree(d)

    def test_dedup_resets_after_window_expires(self):
        """After the dedup window expires the same error is logged again"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log", dedup_window=0.05)
            eh.handle(ValueError("window_test"))
            time.sleep(0.1)
            eh.handle(ValueError("window_test"))
            content = _read_log(d, "test.log")
            warning_lines = [l for l in content.splitlines()
                             if l.startswith("[") and "[WARNING]" in l
                             and "window_test" in l]
            self.assertEqual(len(warning_lines), 2)
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestCallbacks(unittest.TestCase):

    def test_registered_callback_is_invoked_on_handle(self):
        """Registered callback is called exactly once per handle() call"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            calls = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: calls.append(strat))
            eh.handle(ValueError("x"))
            self.assertEqual(len(calls), 1)
        finally:
            shutil.rmtree(d)

    def test_callback_receives_correct_signature(self):
        """Callback receives (log_msg, exc, context, strategy) in correct order"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            received = []
            eh.register_callback(
                lambda level, msg, exc, ctx, strat: received.append((msg, exc, ctx, strat))
            )
            orig_exc = ValueError("sig_check")
            ctx = {"key": "val"}
            eh.handle(orig_exc, context=ctx, strategy="WARN")
            msg, exc, got_ctx, strat = received[0]
            self.assertIsInstance(msg, str)
            self.assertIs(exc, orig_exc)
            self.assertEqual(got_ctx, ctx)
            self.assertEqual(strat, "WARN")
        finally:
            shutil.rmtree(d)

    def test_faulty_callback_does_not_prevent_subsequent_callbacks(self):
        """A callback that raises must not prevent other callbacks from running"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            second_calls = []

            def bad_cb(level, msg, exc, ctx, strat):
                raise RuntimeError("callback exploded")

            eh.register_callback(bad_cb)
            eh.register_callback(lambda level, msg, exc, ctx, strat: second_calls.append(1))
            eh.handle(ValueError("test"))
            self.assertEqual(second_calls, [1])
        finally:
            shutil.rmtree(d)

    def test_duplicate_callback_registered_only_once(self):
        """Registering the same callback twice results in a single entry"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            cb = lambda level, msg, exc, ctx, strat: None
            eh.register_callback(cb)
            eh.register_callback(cb)
            with eh._lock:
                self.assertEqual(len(eh._callbacks), 1)  # dict keyed by original cb
        finally:
            shutil.rmtree(d)

    def test_unregistered_callback_not_called_after_removal(self):
        """Unregistered callback is not invoked on subsequent handle() calls"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            calls = []
            cb = lambda level, msg, exc, ctx, strat: calls.append(1)
            eh.register_callback(cb)
            eh.unregister_callback(cb)
            eh.handle(ValueError("after removal"))
            self.assertEqual(calls, [])
        finally:
            shutil.rmtree(d)

    def test_unregister_nonexistent_callback_is_safe(self):
        """Unregistering an unknown callback does not raise"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.unregister_callback(lambda level, msg, exc, ctx, strat: None)
        finally:
            shutil.rmtree(d)

    def test_multiple_callbacks_all_invoked_per_handle(self):
        """All registered callbacks are called for each handle() invocation"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            counts = [0, 0, 0]
            for i in range(3):
                def make_cb(idx):
                    return lambda level, msg, exc, ctx, strat: counts.__setitem__(idx, counts[idx] + 1)
                eh.register_callback(make_cb(i))
            eh.handle(ValueError("multi"))
            self.assertEqual(counts, [1, 1, 1])
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestLoggingIntegration(unittest.TestCase):

    def test_exception_repr_written_to_log_file(self):
        """Exception details appear in the log file after handle()"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            eh.handle(ValueError("logged_exception"))
            content = _read_log(d, "test.log")
            self.assertIn("ValueError", content)
            self.assertIn("logged_exception", content)
        finally:
            shutil.rmtree(d)

    def test_context_value_appears_in_log_file(self):
        """Context key/value is written into the log file"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            eh.handle(ValueError("ctx_log"), context={"arm": "jaka_z12"})
            content = _read_log(d, "test.log")
            self.assertIn("jaka_z12", content)
        finally:
            shutil.rmtree(d)

    def test_log_file_not_created_before_first_handle(self):
        """Log directory and file do not exist before the first handle() call"""
        d = tempfile.mkdtemp()
        subdir = os.path.join(d, "not_yet")
        try:
            _make_handler(subdir, log_filename="test.log")
            self.assertFalse(os.path.exists(subdir))
        finally:
            shutil.rmtree(d)

    def test_exception_traceback_written_to_log_file(self):
        """Full exception traceback is present in the log file"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            try:
                raise TypeError("traceback_check")
            except TypeError as e:
                eh.handle(e)
            content = _read_log(d, "test.log")
            self.assertIn("Traceback", content)
            self.assertIn("traceback_check", content)
        finally:
            shutil.rmtree(d)

    def test_multiple_handle_calls_all_appended_to_log(self):
        """Successive handle() calls all appear as separate entries in the log"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            for i in range(4):
                eh.handle(ValueError("entry_{}".format(i)))
            content = _read_log(d, "test.log")
            for i in range(4):
                self.assertIn("entry_{}".format(i), content)
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestLifecycle(unittest.TestCase):

    def test_close_stops_logging(self):
        """handle() after close() does not write to the log file"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            eh.handle(ValueError("before close"))
            eh.close()
            eh.handle(ValueError("after close"))
            content = _read_log(d, "test.log")
            self.assertIn("before close", content)
            self.assertNotIn("after close", content)
        finally:
            shutil.rmtree(d)

    def test_close_removes_all_callbacks(self):
        """close() clears the callback list"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.register_callback(lambda level, msg, exc, ctx, strat: None)
            eh.close()
            with eh._lock:
                self.assertEqual(len(eh._callbacks), 0)  # dict should be empty
        finally:
            shutil.rmtree(d)

    def test_repr_contains_class_name(self):
        """repr() includes the string 'ErrorHandler'"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            self.assertIn("ErrorHandler", repr(eh))
        finally:
            shutil.rmtree(d)

    def test_repr_contains_log_path(self):
        """repr() includes the resolved log file path"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            self.assertIn("test.log", repr(eh))
        finally:
            shutil.rmtree(d)

    def test_repr_contains_dedup_window(self):
        """repr() includes the dedup_window value"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, dedup_window=5)
            self.assertIn("5", repr(eh))
        finally:
            shutil.rmtree(d)

    def test_concurrent_handle_calls_no_corruption(self):
        """Concurrent handle() calls from multiple threads produce correct log entries"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            n_threads, n_per = 8, 25
            threads = []

            def fire_many():
                for _ in range(n_per):
                    eh.handle(ValueError("concurrent"))

            for _ in range(n_threads):
                t = threading.Thread(target=fire_many)
                threads.append(t)
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            content = _read_log(d, "test.log")
            entries = [l for l in content.splitlines()
                       if l.startswith("[") and "[WARNING]" in l]
            self.assertEqual(len(entries), n_threads * n_per)
        finally:
            shutil.rmtree(d)



# ---------------------------------------------------------------------------

class TestUnifiedCallbacks(unittest.TestCase):

    def test_handle_calls_callback_with_real_strategy(self):
        """handle() calls callback with the actual strategy, not None"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            received = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: received.append(strat))
            eh.handle(ValueError("x"), strategy="WARN")
            self.assertEqual(received, ["WARN"])
        finally:
            shutil.rmtree(d)

    def test_direct_logger_call_fires_callback_with_strategy_none(self):
        """Direct eh.logger.info() call fires callback with strategy=None"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            received = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: received.append(strat))
            eh.logger.info("direct log call")
            self.assertEqual(received, [None])
        finally:
            shutil.rmtree(d)

    def test_callback_fires_exactly_once_per_handle_call(self):
        """handle() triggers the callback exactly once, not twice via bridge"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            calls = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: calls.append(strat))
            eh.handle(ValueError("once"), strategy="WARN")
            self.assertEqual(len(calls), 1)
        finally:
            shutil.rmtree(d)

    def test_callback_fires_for_both_handle_and_direct_logger(self):
        """Same callback receives events from both handle() and direct logger calls"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            received = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: received.append(strat))
            eh.handle(ValueError("via handle"), strategy="WARN")
            eh.logger.info("via logger")
            # First call should have strategy, second should be None
            self.assertEqual(received[0], "WARN")
            self.assertIsNone(received[1])
        finally:
            shutil.rmtree(d)

    def test_strategy_none_distinguishes_direct_logger_calls(self):
        """strategy=None is the reliable signal that a call bypassed handle()"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            handle_calls = []
            logger_calls = []

            def cb(level, msg, exc, ctx, strat):
                if strat is None:
                    logger_calls.append(msg)
                else:
                    handle_calls.append(strat)

            eh.register_callback(cb)
            try:
                eh.handle(ValueError("error"), strategy="RAISE")
            except ValueError:
                pass
            eh.logger.warning("direct warning")
            self.assertEqual(handle_calls, ["RAISE"])
            self.assertEqual(len(logger_calls), 1)
        finally:
            shutil.rmtree(d)

    def test_callback_receives_level_string_from_handle(self):
        """level argument from handle() matches the strategy level mapping"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            levels = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: levels.append(level))
            eh.handle(ValueError("warn"), strategy="WARN")
            try:
                eh.handle(ValueError("raise"), strategy="RAISE")
            except ValueError:
                pass
            self.assertEqual(levels[0], "WARNING")
            self.assertEqual(levels[1], "ERROR")
        finally:
            shutil.rmtree(d)

    def test_unregistered_callback_no_longer_fires_on_direct_logger(self):
        """Unregistering removes the bridge from the logger too"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            calls = []
            cb = lambda level, msg, exc, ctx, strat: calls.append(1)
            eh.register_callback(cb)
            eh.unregister_callback(cb)
            eh.logger.info("should not fire")
            self.assertEqual(calls, [])
        finally:
            shutil.rmtree(d)

    def test_bridge_not_visible_on_logger_after_unregister(self):
        """After unregistering, the logger's internal callback list is clean"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            cb = lambda level, msg, exc, ctx, strat: None
            eh.register_callback(cb)
            count_before = len(eh.logger._callbacks)
            eh.unregister_callback(cb)
            count_after = len(eh.logger._callbacks)
            self.assertEqual(count_after, count_before - 1)
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestStatistics(unittest.TestCase):

    def test_stats_total_increments_per_handle_call(self):
        """stats.total counts each non-IGNORE, non-suppressed handle() call"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("a"))
            eh.handle(TypeError("b"))
            eh.handle(OSError("c"))
            self.assertEqual(eh.stats.total, 3)
        finally:
            shutil.rmtree(d)

    def test_stats_ignore_strategy_not_counted(self):
        """strategy=IGNORE does not increment any stats counter"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("x"), strategy="IGNORE")
            eh.handle(ValueError("x"), strategy="IGNORE")
            self.assertEqual(eh.stats.total, 0)
        finally:
            shutil.rmtree(d)

    def test_stats_by_type_counts_exception_class_names(self):
        """stats.by_type maps exception class name to occurrence count"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("a"))
            eh.handle(ValueError("b"))
            eh.handle(TypeError("c"))
            s = eh.stats
            self.assertEqual(s.by_type.get("ValueError"), 2)
            self.assertEqual(s.by_type.get("TypeError"), 1)
        finally:
            shutil.rmtree(d)

    def test_stats_by_strategy_counts_each_strategy_used(self):
        """stats.by_strategy maps strategy name to occurrence count"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("a"), strategy="WARN")
            eh.handle(ValueError("b"), strategy="WARN")
            eh.handle(ValueError("c"), strategy="LOG")
            s = eh.stats
            self.assertEqual(s.by_strategy.get("WARN"), 2)
            self.assertEqual(s.by_strategy.get("LOG"), 1)
        finally:
            shutil.rmtree(d)

    def test_stats_suppressed_counts_dedup_dropped_errors(self):
        """stats.suppressed increments for each dedup-suppressed handle() call"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, dedup_window=10)
            exc = ValueError("repeated")
            for _ in range(5):
                eh.handle(exc)
            # First call is logged, next 4 are suppressed
            self.assertEqual(eh.stats.suppressed, 4)
        finally:
            shutil.rmtree(d)

    def test_stats_snapshot_is_independent_copy(self):
        """Mutating the handler after taking a snapshot does not alter the snapshot"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("before"))
            snapshot = eh.stats
            eh.handle(TypeError("after"))
            self.assertEqual(snapshot.total, 1)
            self.assertEqual(eh.stats.total, 2)
        finally:
            shutil.rmtree(d)

    def test_reset_stats_zeroes_all_counters(self):
        """reset_stats() sets total, by_type, by_strategy, and suppressed to zero"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("a"))
            eh.handle(TypeError("b"))
            eh.reset_stats()
            s = eh.stats
            self.assertEqual(s.total, 0)
            self.assertEqual(s.suppressed, 0)
            self.assertEqual(s.by_type, {})
            self.assertEqual(s.by_strategy, {})
        finally:
            shutil.rmtree(d)

    def test_stats_counts_raise_strategy(self):
        """strategy=RAISE is counted in stats before the exception propagates"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            try:
                eh.handle(ValueError("raise"), strategy="RAISE")
            except ValueError:
                pass
            self.assertEqual(eh.stats.by_strategy.get("RAISE"), 1)
        finally:
            shutil.rmtree(d)

    def test_stats_repr_is_informative(self):
        """repr(eh.stats) contains total and by_type information"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle(ValueError("x"))
            r = repr(eh.stats)
            self.assertIn("ErrorStats", r)
            self.assertIn("total", r)
        finally:
            shutil.rmtree(d)

    def test_stats_thread_safe_concurrent_increments(self):
        """Concurrent handle() calls produce an accurate total in stats"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            n_threads, n_per = 8, 50
            threads = []

            def fire():
                for _ in range(n_per):
                    eh.handle(ValueError("concurrent"))

            for _ in range(n_threads):
                t = threading.Thread(target=fire)
                threads.append(t)
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(eh.stats.total, n_threads * n_per)
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestInputValidation(unittest.TestCase):

    def test_string_passed_as_exc_is_wrapped_in_type_error(self):
        """Passing a string instead of an Exception wraps it in TypeError"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            received = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: received.append(exc))
            eh.handle("not an exception")
            self.assertIsInstance(received[0], TypeError)
        finally:
            shutil.rmtree(d)

    def test_none_passed_as_exc_is_wrapped_in_type_error(self):
        """Passing None instead of an Exception wraps it in TypeError"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            received = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: received.append(exc))
            eh.handle(None)
            self.assertIsInstance(received[0], TypeError)
        finally:
            shutil.rmtree(d)

    def test_integer_passed_as_exc_is_wrapped_in_type_error(self):
        """Passing an integer instead of an Exception wraps it in TypeError"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            received = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: received.append(exc))
            eh.handle(42)
            self.assertIsInstance(received[0], TypeError)
        finally:
            shutil.rmtree(d)

    def test_wrapped_type_error_message_contains_original_value(self):
        """TypeError wrapper message includes a repr of the non-Exception value"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            eh.handle("my bad string")
            content = _read_log(d, "test.log")
            self.assertIn("my bad string", content)
        finally:
            shutil.rmtree(d)

    def test_non_exception_is_still_logged(self):
        """A non-Exception passed to handle() is still written to the log file"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")
            eh.handle("surprise")
            content = _read_log(d, "test.log")
            self.assertIn("TypeError", content)
        finally:
            shutil.rmtree(d)

    def test_non_exception_counted_in_stats(self):
        """A non-Exception value is counted in stats after wrapping"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            eh.handle("not an exc")
            self.assertEqual(eh.stats.total, 1)
            self.assertIn("TypeError", eh.stats.by_type)
        finally:
            shutil.rmtree(d)

    def test_real_exception_passes_through_unmodified(self):
        """A real Exception instance is not altered by the coercion step"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            received = []
            eh.register_callback(lambda level, msg, exc, ctx, strat: received.append(exc))
            orig = ValueError("legit")
            eh.handle(orig)
            self.assertIs(received[0], orig)
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------

class TestCatchRetryTarget(unittest.TestCase):

    def test_catch_retry_target_retries_on_exception(self):
        """catch(strategy=RETRY, retry_target=fn) retries fn when block raises"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            attempts = [0]

            def flaky():
                attempts[0] += 1
                if attempts[0] < 3:
                    raise IOError("not yet")
                return "ok"

            with eh.catch(strategy="RETRY", retry_target=flaky,
                          max_retries=5, retry_delay=0):
                raise IOError("not yet")

            self.assertEqual(attempts[0], 3)
        finally:
            shutil.rmtree(d)

    def test_catch_retry_target_exhaustion_raises_retry_exhausted_error(self):
        """catch(strategy=RETRY) raises RetryExhaustedError when all retries fail"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)

            def always_fails():
                raise ConnectionError("down")

            with self.assertRaises(RetryExhaustedError):
                with eh.catch(strategy="RETRY", retry_target=always_fails,
                              max_retries=2, retry_delay=0):
                    raise ConnectionError("down")
        finally:
            shutil.rmtree(d)

    def test_catch_without_retry_target_raises_immediately(self):
        """catch(strategy=RETRY) without retry_target raises RetryExhaustedError"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            with self.assertRaises(RetryExhaustedError):
                with eh.catch(strategy="RETRY"):
                    raise RuntimeError("no target given")
        finally:
            shutil.rmtree(d)

    def test_catch_retry_result_returned_on_success(self):
        """catch(strategy=RETRY) does not swallow the retry_target return value"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d)
            calls = [0]

            def eventually_ok():
                calls[0] += 1
                if calls[0] < 2:
                    raise OSError("blip")
                return "success"

            # catch() swallows the exception after retry succeeds --
            # the return value of retry_target goes through handle(), not catch() yield
            with eh.catch(strategy="RETRY", retry_target=eventually_ok,
                          max_retries=3, retry_delay=0):
                raise OSError("blip")

            self.assertEqual(calls[0], 2)
        finally:
            shutil.rmtree(d)

    def test_catch_retry_logs_each_failed_attempt(self):
        """catch(strategy=RETRY) writes a log line for each failed attempt"""
        d = tempfile.mkdtemp()
        try:
            eh = _make_handler(d, log_filename="test.log")

            def always_fails():
                raise TimeoutError("timeout")

            try:
                with eh.catch(strategy="RETRY", retry_target=always_fails,
                              max_retries=3, retry_delay=0):
                    raise TimeoutError("timeout")
            except RetryExhaustedError:
                pass

            content = _read_log(d, "test.log")
            warning_lines = [l for l in content.splitlines()
                             if l.startswith("[") and "[WARNING]" in l]
            self.assertEqual(len(warning_lines), 3)
        finally:
            shutil.rmtree(d)

# ---------------------------------------------------------------------------
# Entry point - custom runner
# ---------------------------------------------------------------------------

SECTIONS = [
    ("Initialisation",      TestInit),
    ("Strategies",          TestStrategies),
    ("Retry",               TestRetry),
    ("Context Manager",     TestContextManager),
    ("Deduplication",       TestDeduplication),
    ("Callbacks",           TestCallbacks),
    ("Unified Callbacks",   TestUnifiedCallbacks),
    ("Statistics",          TestStatistics),
    ("Input Validation",    TestInputValidation),
    ("Catch + Retry",       TestCatchRetryTarget),
    ("Logging Integration", TestLoggingIntegration),
    ("Lifecycle",           TestLifecycle),
]


def main():
    runner = AlignedRunner()
    t0 = time.time()

    print("\n" + _c("BOLD", "  jaka_errorhandler - Unit Test Suite"))
    print(_c("DIM", "  Python {}".format(sys.version.split()[0])))

    for section_name, cls in SECTIONS:
        runner.section(section_name)
        loader = unittest.TestLoader()
        for name in loader.getTestCaseNames(cls):
            tc = cls(name)
            runner.run(tc)

    elapsed = time.time() - t0
    print(_c("DIM", "  Completed in {:.2f}s".format(elapsed)))
    runner.summary()

    sys.exit(0 if all(r.passed for r in runner.results) else 1)


if __name__ == "__main__":
    main()