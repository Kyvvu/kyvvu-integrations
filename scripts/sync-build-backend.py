"""Vendor the canonical build adapter so each sdist remains independently buildable."""
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source = (root / 'scripts/build_backend.py').read_bytes()
for backend in [*root.glob('*/*/_build_backend.py'), root / 'rehearsal/_build_backend.py']:
    backend.write_bytes(source)
