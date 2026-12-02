"""Repository-wide rules that no single track's tests cover.

* No committed file names this site: its host, its user, the home directory,
  the checkout's top-level mount or the tool tree (CAD_ROOT and the tool
  roots env.sh found).  Every string is found at run time, so this file names
  none of them (docs/DESIGN.md 1).
"""
from __future__ import annotations

import getpass
import gzip
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Tool roots env.sh exports (docs/DESIGN.md 1); their site prefixes must not
# reach a committed file.
TOOL_VARIABLES = ("CAD_ROOT", "VCS_HOME", "SYN_HOME", "XCELIUM_HOME", "ICC_HOME", "PT_HOME",
                  "ICC2_HOME", "INNOVUS_HOME", "SAED32_ROOT")


# Top-level directories every Unix machine has: a checkout there (a scratch
# worktree under /tmp) says nothing about the site, and committed text may
# name them (scrub patterns, documentation).
GENERIC_TOP = {"tmp", "usr", "opt", "home", "var", "srv", "mnt"}


def committed_files() -> list[Path]:
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    return [ROOT / name for name in out.stdout.decode().split("\0") if name]


def _prefix(path: str, parts: int) -> str:
    """The first ``parts`` components of an absolute path, e.g. /a/b."""
    pieces = Path(path).parts[1:parts + 1]
    return "/" + "/".join(pieces) if pieces else ""


def site_pattern() -> re.Pattern:
    """Host, user, home, the checkout's mount and the tool trees of this machine."""
    words = {socket.gethostname().split(".")[0], getpass.getuser()}
    paths = {str(Path.home()), str(ROOT.resolve())}
    mount = ROOT.resolve().parts[1]
    if mount not in GENERIC_TOP:
        paths.add(f"/{mount}/")
    for var in TOOL_VARIABLES:
        value = os.environ.get(var, "")
        if value.startswith("/"):
            # Two components name the site's tree (e.g. <mount>/<cad>), not a
            # generic directory such as /usr or /opt alone.
            paths |= {_prefix(value, 2), _prefix(os.path.realpath(value), 2)}
    alternatives = [rf"\b{re.escape(w)}\b" for w in words if len(w) >= 3]
    alternatives += [re.escape(p) for p in paths if p.count("/") >= 2]
    return re.compile("|".join(alternatives))


def _text(path: Path) -> str | None:
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    if b"\0" in data[:8192]:
        return None                     # binary (images, NumPy archives)
    return data.decode(errors="replace")


def test_site_pattern_finds_the_strings_it_is_built_from():
    pattern = site_pattern()
    assert pattern.search(f"run by {getpass.getuser()} on this host")
    assert pattern.search(str(Path.home()) + "/x")
    assert not pattern.search("build/vcs/lut256-gls-0123abcd and ./tests/test_gls.py")


def test_committed_files_name_no_site_path_host_or_user():
    pattern = site_pattern()
    found = []
    for path in committed_files():
        if path.is_symlink() or not path.is_file():
            continue
        text = _text(path)
        if text is None:
            continue
        match = pattern.search(text)
        if match:
            found.append(f"{path.relative_to(ROOT)}: {match.group(0)!r}")
    assert not found, found[:10]
