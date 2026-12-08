.PHONY: sync lock lock-check version-check check test test-crewai status
sync:
	python3 scripts/prepare-workspace.py
	uv sync --all-packages --all-extras --group lint --locked
lock:
	python3 scripts/prepare-workspace.py
	uv lock
lock-check:
	uv lock --check
version-check:
	uv run --no-sync python scripts/check-versions.py
check: sync lock-check version-check
	uv run --no-sync ruff check .
	python3 scripts/check-naming.py
	python3 scripts/scan-public-content.py .
	python3 scripts/check-packages.py
	uv sync --all-packages --all-extras --group lint --locked
	uv run --no-sync pytest scripts/tests/ -q
	uv run --no-sync python -m kyvvu_integration_tests.status
test: sync
	uv run --no-sync python scripts/test-packages.py
test-crewai: sync
	uv run --no-sync --directory frameworks/kyvvu-crewai pytest tests/ -q
	uv run --no-sync --directory frameworks/kyvvu-crewai pytest stub_tests/ -q

status: sync
	uv run --no-sync python -m kyvvu_integration_tests.status
