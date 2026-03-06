from .core import ErrorHandler, RecoveryError, RetryExhaustedError, ErrorStats, STRATEGIES

_error_handler = None


def get_error_handler(**kwargs):
    """Return (and lazily create) a module-level ErrorHandler singleton."""
    global _error_handler
    if _error_handler is None:
        _error_handler = ErrorHandler(**kwargs)
    return _error_handler


__all__ = [
    "ErrorHandler",
    "RecoveryError",
    "RetryExhaustedError",
    "ErrorStats",
    "STRATEGIES",
    "get_error_handler",
]