"""Tests for the public API surface of the kyvvu package.

Asserts that __all__ matches the documented public API, that every name in it
is importable, and that names outside it are absent from the module.
"""
import kyvvu

EXPECTED_PUBLIC_SYMBOLS = {
    "__version__",
    "Kyvvu",
    "FrameworkAdapter",
    "get_current_task_id",
    "setup_logging",
    "default_template",
    "BehaviorTemplate",
    "KyvvuError",
    "KyvvuAPIError",
    "KyvvuBlockedError",
    "GateDenied",
    "PolicyLoadError",
    "KyvvuClientUpgradeRequired",
    "TaskStateError",
    "TaskClosedError",
    "KyvvuConfigError",
    "KyvvuKeyRevokedError",
    "KyvvuRateLimitError",
    "KyvvuTimeoutError",
    "KyvvuValidationError",
    "ActionKind",
    "Verb",
    "TASK_BOUNDARY_KINDS",
    "Behavior",
    "EvalContext",
    "EvalResult",
    "PolicyResult",
    "Action",
    # Policy load state — what is, and is not, being enforced
    "PolicyStatus",
    "PolicyLoadState",
    "PolicySourceKind",
    # Client/platform compatibility
    "StaleCause",
    "register_client",
    # Offline policy source: a manifest of your own, beside the baseline
    "load_manifest_policies",
    "Environment",
    "RiskClassification",
}


def test_all_matches_expected_surface():
    """kyvvu.__all__ contains exactly the documented public symbols."""
    assert set(kyvvu.__all__) == EXPECTED_PUBLIC_SYMBOLS


def test_framework_integrations_can_import_adapter_and_template_type_from_kyvvu():
    """The integration contract is available without importing decorator integration internals."""
    from kyvvu_templates import BehaviorTemplate

    from kyvvu import FrameworkAdapter

    assert FrameworkAdapter.__name__ == "FrameworkAdapter"
    assert kyvvu.BehaviorTemplate is BehaviorTemplate


def test_all_symbols_importable():
    """Every symbol in __all__ is actually importable from kyvvu."""
    for name in kyvvu.__all__:
        assert hasattr(kyvvu, name), f"{name} listed in __all__ but not importable"


def test_kyvvu_policy_violation_error_removed():
    """KyvvuPolicyViolationError must not exist on the kyvvu module."""
    assert not hasattr(kyvvu, "KyvvuPolicyViolationError")


def test_api_version_removed():
    """__api_version__ must not exist on the kyvvu module."""
    assert not hasattr(kyvvu, "__api_version__")
