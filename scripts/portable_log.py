#!/usr/bin/env python3
"""Copy stdin to stdout with this machine's locations replaced, for committed logs.

    python -m pytest -v ... 2>&1 | python scripts/portable_log.py | tee results/tests/pytest_vcs.log

Replaced wherever they occur, longest first so that a location inside
another one wins: the repository root (as resolved and as ``$PARK_ROOT``
names it) by ``.``, the interpreter by ``python``, the virtual environment
by ``<venv>``, the Python installation by ``<python>`` and pytest's temporary
directory (which is named after the user) by ``<tmp>``.  pytest prints the
interpreter in its header and library and temporary paths in failure
tracebacks; without this the log would carry the site layout and the user's
name.  Lines are written as they arrive, so a pipeline still shows progress.
"""
from __future__ import annotations

import getpass
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def replacements() -> list[tuple[str, str]]:
    """(location, placeholder) pairs, longest location first."""
    pytest_tmp = Path(tempfile.gettempdir()) / f"pytest-of-{getpass.getuser()}"
    pairs = {sys.base_prefix: "<python>", sys.prefix: "<venv>", sys.executable: "python",
             str(ROOT): ".", str(pytest_tmp): "<tmp>"}
    if os.environ.get("PARK_ROOT"):
        pairs[os.environ["PARK_ROOT"].rstrip("/")] = "."
    return sorted(pairs.items(), key=lambda pair: len(pair[0]), reverse=True)


def portable(line: str, pairs: list[tuple[str, str]]) -> str:
    for location, placeholder in pairs:
        line = line.replace(location, placeholder)
    return line


def main() -> None:
    pairs = replacements()
    for line in sys.stdin:
        sys.stdout.write(portable(line, pairs))
        sys.stdout.flush()


if __name__ == "__main__":
    main()
