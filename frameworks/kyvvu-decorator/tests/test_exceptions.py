"""Tests for Kyvvu custom exceptions.

Tests cover:
- Exception hierarchy
- Exception attributes
- Exception messages

Run with: pytest tests/test_exceptions.py -v
"""
import pytest
from kyvvu.exceptions import (
    KyvvuBlockedError,
    KyvvuError,
    KyvvuAPIError,
    KyvvuConfigError,
    KyvvuKeyRevokedError,
    KyvvuRateLimitError,
    KyvvuTimeoutError,
    KyvvuValidationError,
)


class TestExceptionHierarchy:
    """Test exception inheritance structure."""

    def test_base_exception(self):
        """KyvvuError should inherit from Exception."""
        assert issubclass(KyvvuError, Exception)

    def test_api_error_inheritance(self):
        """KyvvuAPIError should inherit from KyvvuError."""
        assert issubclass(KyvvuAPIError, KyvvuError)
        assert issubclass(KyvvuAPIError, Exception)

    def test_config_error_inheritance(self):
        """KyvvuConfigError should inherit from KyvvuError."""
        assert issubclass(KyvvuConfigError, KyvvuError)

    def test_validation_error_inheritance(self):
        """KyvvuValidationError should inherit from KyvvuError."""
        assert issubclass(KyvvuValidationError, KyvvuError)

    def test_rate_limit_error_inheritance(self):
        """KyvvuRateLimitError should inherit from KyvvuAPIError."""
        assert issubclass(KyvvuRateLimitError, KyvvuAPIError)

    def test_timeout_error_inheritance(self):
        """KyvvuTimeoutError should inherit from KyvvuAPIError."""
        assert issubclass(KyvvuTimeoutError, KyvvuAPIError)


class TestKyvvuError:
    """Test base KyvvuError exception."""

    def test_can_be_raised(self):
        with pytest.raises(KyvvuError):
            raise KyvvuError("Test error")

    def test_error_message(self):
        with pytest.raises(KyvvuError, match="Test message"):
            raise KyvvuError("Test message")


class TestKyvvuAPIError:
    """Test KyvvuAPIError exception."""

    def test_basic_api_error(self):
        with pytest.raises(KyvvuAPIError, match="API call failed"):
            raise KyvvuAPIError("API call failed")

    def test_api_error_with_status_code(self):
        error = KyvvuAPIError("Not found", status_code=404)
        assert error.status_code == 404
        assert str(error) == "Not found"

    def test_api_error_with_response(self):
        response = {"error": "Invalid request", "details": "Missing field"}
        error = KyvvuAPIError("Bad request", status_code=400, response=response)
        assert error.status_code == 400
        assert error.response == response

    def test_api_error_catchable_as_base(self):
        with pytest.raises(KyvvuError):
            raise KyvvuAPIError("Test", status_code=500)


class TestKyvvuConfigError:
    """Test KyvvuConfigError exception."""

    def test_config_error(self):
        with pytest.raises(KyvvuConfigError, match="Missing API key"):
            raise KyvvuConfigError("Missing API key")

    def test_config_error_catchable_as_base(self):
        with pytest.raises(KyvvuError):
            raise KyvvuConfigError("Bad config")


class TestKyvvuKeyRevokedError:
    """Test KyvvuKeyRevokedError exception."""

    def test_key_revoked_error_hierarchy(self):
        assert issubclass(KyvvuKeyRevokedError, KyvvuAPIError)
        assert issubclass(KyvvuKeyRevokedError, KyvvuError)

    def test_key_revoked_status_code(self):
        error = KyvvuKeyRevokedError("API key has been disabled")
        assert error.status_code == 401

    def test_key_revoked_message(self):
        error = KyvvuKeyRevokedError("API key revoked or disabled: API key has been disabled.")
        assert "API key has been disabled" in str(error)

    def test_key_revoked_with_response(self):
        resp = {"detail": "API key has been disabled"}
        error = KyvvuKeyRevokedError("key disabled", response=resp)
        assert error.response == resp

    def test_key_revoked_response_defaults_to_none(self):
        error = KyvvuKeyRevokedError("key disabled")
        assert error.response is None

    def test_key_revoked_catchable_as_api_error(self):
        with pytest.raises(KyvvuAPIError):
            raise KyvvuKeyRevokedError("disabled")

    def test_key_revoked_catchable_as_base(self):
        with pytest.raises(KyvvuError):
            raise KyvvuKeyRevokedError("disabled")


class TestKyvvuRateLimitError:
    """Test KyvvuRateLimitError exception."""

    def test_rate_limit_status_code(self):
        error = KyvvuRateLimitError("too fast")
        assert error.status_code == 429

    def test_rate_limit_retry_after(self):
        error = KyvvuRateLimitError("too fast", retry_after=30)
        assert error.retry_after == 30


class TestKyvvuValidationError:
    """Test KyvvuValidationError exception."""

    def test_validation_error(self):
        with pytest.raises(KyvvuValidationError, match="Invalid data"):
            raise KyvvuValidationError("Invalid data")

    def test_validation_error_catchable_as_base(self):
        with pytest.raises(KyvvuError):
            raise KyvvuValidationError("Validation failed")


class TestKyvvuBlockedError:
    """Test KyvvuBlockedError re-export."""

    def test_blocked_error_importable(self):
        assert KyvvuBlockedError is not None

    def test_blocked_error_is_exception(self):
        assert issubclass(KyvvuBlockedError, Exception)
