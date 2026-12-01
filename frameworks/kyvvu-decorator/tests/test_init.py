"""Tests for kyvvu package initialization.

Tests cover:
- Package imports
- Version number
- __all__ exports
- Public API

Run with: pytest tests/test_init.py -v
"""


class TestPackageImports:
    """Test package-level imports."""

    def test_import_kyvvu(self):
        """Should be able to import main module."""
        import kyvvu
        assert kyvvu is not None

    def test_import_kyvvu_class(self):
        """Should be able to import Kyvvu class."""
        from kyvvu import Kyvvu
        assert Kyvvu is not None

    def test_import_exceptions(self):
        """Should be able to import all exceptions."""
        from kyvvu import (
            KyvvuError,
            KyvvuAPIError,
            KyvvuBlockedError,
            KyvvuConfigError,
            KyvvuValidationError,
        )
        assert KyvvuError is not None
        assert KyvvuAPIError is not None
        assert KyvvuBlockedError is not None
        assert KyvvuConfigError is not None
        assert KyvvuValidationError is not None


class TestPackageVersion:
    """Test package version."""

    def test_has_version(self):
        """Package should have __version__ attribute."""
        import kyvvu
        assert hasattr(kyvvu, "__version__")

    def test_version_format(self):
        """Version should follow semantic versioning."""
        import kyvvu
        version = kyvvu.__version__

        # Should be in format X.Y.Z
        parts = version.split(".")
        assert len(parts) >= 2, f"Invalid version format: {version}"

        # Major and minor should be integers
        assert parts[0].isdigit(), "Major version should be numeric"
        assert parts[1].isdigit(), "Minor version should be numeric"


class TestPackageAll:
    """Test __all__ exports."""

    def test_has_all(self):
        """Package should define __all__."""
        import kyvvu
        assert hasattr(kyvvu, "__all__")

    def test_all_contains_kyvvu(self):
        """__all__ should include Kyvvu class."""
        import kyvvu
        assert "Kyvvu" in kyvvu.__all__

    def test_all_contains_exceptions(self):
        """__all__ should include all exception classes."""
        import kyvvu
        assert "KyvvuError" in kyvvu.__all__
        assert "KyvvuAPIError" in kyvvu.__all__
        assert "KyvvuBlockedError" in kyvvu.__all__
        assert "KyvvuConfigError" in kyvvu.__all__
        assert "KyvvuKeyRevokedError" in kyvvu.__all__
        assert "KyvvuValidationError" in kyvvu.__all__

    def test_all_items_importable(self):
        """All items in __all__ should be importable."""
        import kyvvu

        for name in kyvvu.__all__:
            assert hasattr(kyvvu, name), f"{name} not found in package"


class TestPublicAPI:
    """Test public API surface."""

    def test_kyvvu_class_instantiable(self):
        """Kyvvu class should be instantiable with api_key."""
        from kyvvu import Kyvvu

        kv = Kyvvu(api_key="test-key")
        assert kv is not None
        assert kv._settings.api_key == "test-key"

    def test_exceptions_are_exceptions(self):
        """All exported exceptions should be Exception subclasses."""
        from kyvvu import (
            KyvvuError,
            KyvvuAPIError,
            KyvvuBlockedError,
            KyvvuConfigError,
            KyvvuValidationError,
        )

        assert issubclass(KyvvuError, Exception)
        assert issubclass(KyvvuAPIError, Exception)
        assert issubclass(KyvvuBlockedError, Exception)
        assert issubclass(KyvvuConfigError, Exception)
        assert issubclass(KyvvuValidationError, Exception)

    def test_no_private_exports(self):
        """__all__ should not contain private names."""
        import kyvvu

        for name in kyvvu.__all__:
            # Allow __version__ (standard Python convention)
            if name == "__version__":
                continue
            assert not name.startswith("_"), f"Private name in __all__: {name}"
