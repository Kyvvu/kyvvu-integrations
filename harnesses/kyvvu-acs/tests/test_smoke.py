"""Smoke test: the package imports cleanly, reports its version, and the public
names in ``__all__`` resolve lazily."""

import kyvvu_acs


def test_package_imports() -> None:
    """The package imports without error."""
    assert kyvvu_acs is not None


def test_version() -> None:
    """The package reports its version."""
    assert kyvvu_acs.__version__ == "1.0.3"


def test_public_names_resolve() -> None:
    """Every name in ``__all__`` resolves — including KyvvuGuardian (lazily).

    The engine-touching names resolve via ``__getattr__`` so importing the
    package does not drag in the engine until something is constructed.
    """
    from kyvvu_acs import KyvvuGuardian, create_app  # noqa: F401 - the import is the test

    assert KyvvuGuardian.__name__ == "KyvvuGuardian"
    for name in kyvvu_acs.__all__:
        assert getattr(kyvvu_acs, name) is not None
