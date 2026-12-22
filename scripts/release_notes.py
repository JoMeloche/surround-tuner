#!/usr/bin/env python3
"""Used by CI to publish a release.

release_notes.py version   the app's version
release_notes.py notes     that version's section of CHANGELOG.md
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from surround_tuner import __version__, changelog  # noqa: E402


def main() -> int:
    if sys.argv[1:] == ["version"]:
        print(__version__)
        return 0
    if sys.argv[1:] == ["notes"]:
        for notes in changelog.load():
            if notes.version == __version__:
                print(notes.body)
                return 0
        print(f"CHANGELOG.md has no section for {__version__}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
