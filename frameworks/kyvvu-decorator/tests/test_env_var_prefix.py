"""Tests that no KYVVU_ prefixed env vars remain in the codebase.

The decorator integration standardises on KV_ prefix. Any KYVVU_ reference is stale.
"""
import pathlib


SDK_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_no_kyvvu_prefix_in_source():
    """No KYVVU_ prefixed env var references in kyvvu/ or tests/."""
    this_file = pathlib.Path(__file__).resolve()
    violations = []
    for directory in ("kyvvu", "tests"):
        base = SDK_ROOT / directory
        for path in base.rglob("*.py"):
            if path.resolve() == this_file:
                continue
            lines = path.read_text().splitlines()
            for lineno, line in enumerate(lines, 1):
                if "KYVVU_" in line:
                    violations.append(f"{path.relative_to(SDK_ROOT)}:{lineno}: {line.strip()}")

    assert violations == [], (
        "Found KYVVU_ prefix references (should be KV_):\n"
        + "\n".join(violations)
    )


def test_no_kyvvu_prefix_in_env_example():
    """No KYVVU_ prefixed env var references in .env.example."""
    env_file = SDK_ROOT / ".env.example"
    if not env_file.exists():
        return  # no env file to check
    content = env_file.read_text()
    assert "KYVVU_" not in content, (
        ".env.example contains KYVVU_ prefix (should be KV_)"
    )
