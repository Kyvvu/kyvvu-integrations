"""Apply a validated run in a clean checkout and list changed pages for the proposal."""
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import status_artifact  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--artifact-dir', type=Path, required=True)
    args = parser.parse_args()
    changes = status_artifact.load(args.repo, args.artifact_dir).changes
    for name, text in changes.items():
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        with os.fdopen(os.open(args.repo / name, flags, 0o644), 'wb') as handle:
            handle.write(text.encode())
    # Every name is a canonical checkout path, with no glob or output syntax.
    print('list<<END_PATHS')
    for name in changes:
        print(name)
    print('END_PATHS')


if __name__ == '__main__':
    main()
