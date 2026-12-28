"""The skeletons define the required layout; integration.yaml alone selects kind."""

from pathlib import Path

import pytest
import tomllib
import yaml

from kyvvu_integration_tests.status import discover

ROOT = Path(__file__).resolve().parents[2]
SKELETONS = ROOT / "utilities/skeletons"
PACKAGES = tuple(path.relative_to(ROOT).as_posix() for path in discover(ROOT))


def check_layout(package: Path) -> None:
    metadata_path = package / "integration.yaml"
    assert metadata_path.is_file(), f"{package.name}: missing integration.yaml"
    metadata = yaml.safe_load(metadata_path.read_text())
    assert {"name", "kind", "supported_versions", "certified"} <= metadata.keys() <= {
        "name", "kind", "supported_versions", "certified", "framework", "harness", "recognition",
    }
    assert metadata["kind"] in {"framework", "harness"}
    assert isinstance(metadata["name"], str) and metadata["name"]
    assert isinstance(metadata["supported_versions"], dict) and metadata["supported_versions"]
    assert all(isinstance(value, str) and value for value in metadata["supported_versions"].values())
    assert isinstance(metadata["certified"], bool)
    assert (package / "pyproject.toml").is_file(), "missing pyproject.toml"
    project = tomllib.loads((package / "pyproject.toml").read_text())
    expected_folder = "frameworks" if metadata["kind"] == "framework" else "harnesses"
    assert package.parent.name == expected_folder, f"step 1: {package} belongs in {expected_folder}/"
    module = project["tool"]["setuptools"]["packages"]["find"]["include"][0]
    skeleton = SKELETONS / metadata["kind"]
    assert skeleton.is_dir(), f"missing skeleton: {skeleton}"
    for source in sorted(skeleton.rglob("*")):
        relative = str(source.relative_to(skeleton))
        relative = relative.replace("__module__", module).replace("__name__", metadata["name"])
        relative = relative.replace("__manifest__", "*").replace("__test__", "*")
        matches = list(package.glob(relative))
        assert any(path.is_dir() if source.is_dir() else path.is_file() for path in matches), (
            f"{package.name}: missing {relative} (from {metadata['kind']} skeleton)"
        )
    templates = list((package / module / "templates").glob("*.template.yaml"))
    assert len(templates) == 1, f"{package.name}: expected one behavior template"
    if metadata["kind"] == "harness":
        command = project["project"]["name"]
        assert command in project["project"]["scripts"], f"missing console script {command}"


@pytest.mark.parametrize("name", PACKAGES)
def test_integration_layout(name: str) -> None:
    check_layout(ROOT / name)


def _example_package(directory: Path, kind: str) -> Path:
    if directory.parent.name not in {"frameworks", "harnesses"}:
        directory = directory / ("frameworks" if kind == "framework" else "harnesses") / "example"
    replacements = {
        "__module__": "kyvvu_example", "__name__": "example",
        "__distribution__": "kyvvu-example", "__harness__": "host",
        "__version_range__": ">=1", "__manifest__": "default", "__test__": "example",
    }
    for source in (SKELETONS / kind).rglob("*"):
        if source.is_file():
            name = str(source.relative_to(SKELETONS / kind))
            content = source.read_text()
            for token, value in replacements.items():
                name, content = name.replace(token, value), content.replace(token, value)
            target = directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
    return directory


@pytest.mark.parametrize("kind", ["framework", "harness"])
@pytest.mark.parametrize("missing", [
    "integration.yaml", "pyproject.toml", "README.md", "CHANGELOG.md", "LICENSE",
    "kyvvu_example/mapper.py", "kyvvu_example/templates/example.template.yaml",
    "kyvvu_example/manifests/example.yaml", "examples/offline.py", "events/README.md",
    "docs/index.md", "skill/SKILL.md", "tests/test_example.py",
])
def test_guard_rejects_missing_standard_files(tmp_path: Path, kind: str, missing: str) -> None:
    package = _example_package(tmp_path, kind)
    (package / missing).unlink()
    with pytest.raises(AssertionError, match="missing"):
        check_layout(package)


@pytest.mark.parametrize("kind", ["framework", "harness"])
def test_skeleton_allows_package_specific_additions(tmp_path: Path, kind: str) -> None:
    package = _example_package(tmp_path, kind)
    (package / "extra.py").write_text('"""A host-specific implementation."""\n')
    check_layout(package)


def test_metadata_selects_the_kind(tmp_path: Path) -> None:
    package = _example_package(tmp_path, "framework")
    metadata = package / "integration.yaml"
    metadata.write_text(metadata.read_text().replace("kind: framework", "kind: harness"))
    with pytest.raises(AssertionError, match="step 1.*harnesses"):
        check_layout(package)



@pytest.mark.parametrize("name", PACKAGES)
def test_wheels_contain_standard_resources(name: str, tmp_path: Path) -> None:
    from zipfile import ZipFile

    from wheel_support import _build_wheel

    package = ROOT / name
    metadata = yaml.safe_load((package / "integration.yaml").read_text())
    project = tomllib.loads((package / "pyproject.toml").read_text())
    module = project["tool"]["setuptools"]["packages"]["find"]["include"][0]
    wheel = _build_wheel(name, module, tmp_path)
    with ZipFile(wheel) as archive:
        entries = set(archive.namelist())
    assert f"{module}/templates/{metadata['name']}.template.yaml" in entries
    manifests = list((package / module / "manifests").glob("*.yaml"))
    assert manifests
    for manifest in manifests:
        assert manifest.relative_to(package).as_posix() in entries


def test_every_integration_ships_the_same_example() -> None:
    """Users learn one example: it is one file, copied to every package and skeleton."""
    standard = (ROOT / "utilities/skeletons/framework/__module__/manifests/example.yaml").read_bytes()
    copies = [*ROOT.glob("*/*/kyvvu*/manifests/example.yaml"), *SKELETONS.glob("*/*/manifests/example.yaml")]
    assert len(copies) == len(PACKAGES) + 2
    assert [str(copy.relative_to(ROOT)) for copy in copies if copy.read_bytes() != standard] == []


def test_guard_rejects_a_second_behavior_template(tmp_path: Path) -> None:
    package = _example_package(tmp_path, "framework")
    (package / "kyvvu_example/templates/other.template.yaml").write_text("rules: []\n")
    with pytest.raises(AssertionError, match="expected one behavior template"):
        check_layout(package)


@pytest.mark.parametrize("kind", ["unknown", "agent", "", None])
def test_guard_rejects_an_undeclared_kind(tmp_path: Path, kind: str | None) -> None:
    package = _example_package(tmp_path, "framework")
    path = package / "integration.yaml"
    metadata = yaml.safe_load(path.read_text())
    metadata["kind"] = kind
    path.write_text(yaml.safe_dump(metadata))
    with pytest.raises(AssertionError):
        check_layout(package)


def test_guard_rejects_kind_in_wrong_repository_folder(tmp_path: Path) -> None:
    package = _example_package(tmp_path / "harnesses" / "example", "framework")
    with pytest.raises(AssertionError, match="step 1.*frameworks"):
        check_layout(package)


def test_guard_rejects_retired_display_key(tmp_path: Path) -> None:
    package = _example_package(tmp_path, "harness")
    path = package / "integration.yaml"
    metadata = yaml.safe_load(path.read_text())
    metadata["agent"] = "Legacy display name"
    path.write_text(yaml.safe_dump(metadata))
    with pytest.raises(AssertionError):
        check_layout(package)
