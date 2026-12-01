"""Tests for exception re-exports.

Asserts that KyvvuBlockedError, KyvvuConfigError, etc. are importable
from both kyvvu and kyvvu.exceptions.
"""


def test_blocked_error_from_kyvvu():
    from kyvvu import KyvvuBlockedError
    assert KyvvuBlockedError is not None


def test_blocked_error_from_exceptions():
    from kyvvu.exceptions import KyvvuBlockedError
    assert KyvvuBlockedError is not None


def test_blocked_error_same_class():
    from kyvvu import KyvvuBlockedError as from_pkg
    from kyvvu.exceptions import KyvvuBlockedError as from_exc
    assert from_pkg is from_exc


def test_config_error_from_both():
    from kyvvu import KyvvuConfigError as from_pkg
    from kyvvu.exceptions import KyvvuConfigError as from_exc
    assert from_pkg is from_exc


def test_api_error_from_both():
    from kyvvu import KyvvuAPIError as from_pkg
    from kyvvu.exceptions import KyvvuAPIError as from_exc
    assert from_pkg is from_exc


def test_key_revoked_error_from_both():
    from kyvvu import KyvvuKeyRevokedError as from_pkg
    from kyvvu.exceptions import KyvvuKeyRevokedError as from_exc
    assert from_pkg is from_exc


def test_rate_limit_error_from_both():
    from kyvvu import KyvvuRateLimitError as from_pkg
    from kyvvu.exceptions import KyvvuRateLimitError as from_exc
    assert from_pkg is from_exc


def test_timeout_error_from_both():
    from kyvvu import KyvvuTimeoutError as from_pkg
    from kyvvu.exceptions import KyvvuTimeoutError as from_exc
    assert from_pkg is from_exc


def test_validation_error_from_both():
    from kyvvu import KyvvuValidationError as from_pkg
    from kyvvu.exceptions import KyvvuValidationError as from_exc
    assert from_pkg is from_exc


def test_setup_logging_from_kyvvu():
    from kyvvu import setup_logging
    assert callable(setup_logging)


def test_setup_logging_from_logging_module():
    from kyvvu.logging import setup_logging
    assert callable(setup_logging)


def test_policy_load_error_is_the_engines_class_unchanged():
    from kyvvu import PolicyLoadError as from_pkg
    from kyvvu.exceptions import PolicyLoadError as from_exc
    from kyvvu_engine import PolicyLoadError as from_engine
    assert from_pkg is from_exc is from_engine


def test_task_state_errors_are_the_engines_classes_unchanged():
    import kyvvu
    import kyvvu.exceptions
    import kyvvu_engine
    for name in ("TaskStateError", "TaskClosedError"):
        assert getattr(kyvvu, name) is getattr(kyvvu.exceptions, name) is getattr(kyvvu_engine, name)
    assert issubclass(kyvvu.TaskClosedError, kyvvu.TaskStateError)
