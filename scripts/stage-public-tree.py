"""Copy only Git publication files into a new directory for content and secret scans."""
import argparse
import shutil
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('destination', type=Path)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
destination = args.destination.resolve()
# Refuse reuse so deleted files cannot survive into a scan.
destination.mkdir(parents=True, exist_ok=False)
files = subprocess.check_output(
    ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=root,
).decode().split('\0')
for name in files:
    if not name or Path(name).parts[0] in {'.agents', '.aws', '.codex'}:
        continue
    source = root / name
    if source.is_file():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
