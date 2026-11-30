"""Provenance and file-writing helpers of the cycle, waveform and workload experiments.

Every text file these experiments commit goes through :func:`write_text`,
which refuses content that names an absolute path, the user or the host, so
no site-specific detail reaches ``results/cycle/``.  The tool records name
simulator versions, the exact compile and run command lines (with the
repository written as ``.``), parameter sets, Python package versions and the
SHA-256 of every RTL source.
"""
from __future__ import annotations

import csv
import getpass
import hashlib
import importlib.metadata
import io
import json
import platform
import re
import socket
from pathlib import Path

import rtlsim
from parkfx import Config

ROOT = Path(__file__).resolve().parents[1]

# An absolute path: a "/" that starts a token (after whitespace, "=", ":",
# a quote or an opening bracket) and is followed by a path character.
_ABSOLUTE_PATH = re.compile(r"""(?:^|[\s=:,"'(\[])(/[\w.~-][^\s"',)\]]*)""", re.MULTILINE)


def portable(text: str) -> str:
    """``text`` with the repository's absolute location written as ``.``."""
    return text.replace(str(ROOT) + "/", "").replace(str(ROOT), ".")


def site_leaks(text: str) -> list[str]:
    """Absolute paths and the user or host name found in ``text``."""
    leaks = [m.group(1) for m in _ABSOLUTE_PATH.finditer(text)]
    names = {getpass.getuser(), socket.gethostname(), socket.gethostname().split(".")[0]}
    leaks += sorted(name for name in names if len(name) >= 3 and name in text)
    return leaks


def scrub(text: str) -> str:
    """``text`` made portable, with any remaining site-specific word replaced
    by ``<site>`` (for tool error messages that quote their own paths)."""
    text = portable(text)
    for leak in sorted(set(site_leaks(text)), key=len, reverse=True):
        text = text.replace(leak, "<site>")
    return text


def write_text(path: Path, text: str) -> None:
    """Write a committed text file after checking it for site-specific content."""
    leaks = site_leaks(text)
    if leaks:
        raise ValueError(f"refusing to write {path.name}: site-specific content {leaks[:5]}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def write_json(path: Path, data: object) -> None:
    write_text(path, json.dumps(data, indent=1) + "\n")


def write_csv(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    write_text(path, buffer.getvalue())


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def relative(path: Path) -> str:
    """``path`` relative to the repository root."""
    return str(path.resolve().relative_to(ROOT))


def python_record() -> dict[str, object]:
    """Python, platform and the versions of the pinned packages."""
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    names = [re.split(r"[=<>~!\s]", line, maxsplit=1)[0] for line in lines
             if line.strip() and not line.lstrip().startswith("#")]
    return {"python": platform.python_version(),
            "packages": {name: importlib.metadata.version(name) for name in names}}


def sources_sha256() -> dict[str, str]:
    """SHA-256 of every RTL file and the testbench, by repository path."""
    return {relative(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [*rtlsim.rtl_sources(), rtlsim.TESTBENCH]}


def compile_command(cfg: Config, sim: str) -> str | None:
    """The command line the harness compiled ``cfg`` with (from its build stamp)."""
    stamp = rtlsim.build_dir(cfg, sim) / "build.json"
    if not stamp.is_file():
        return None
    return portable(" ".join(json.loads(stamp.read_text())["argv"]))


def run_command_template(sim: str, vcd: bool = False) -> str:
    """The harness's simulator run command; ``<config>`` and ``<run>`` stand
    for the configuration and the fresh scratch directory under build/run/."""
    built = Path("build", sim, "<config>", "simv" if sim == "vcs" else "")
    run = Path("<run>")
    plusargs = rtlsim._plusargs(run / "cmd.txt", run / "rsp.txt", None, None)
    if vcd:
        plusargs.append("+vcd=<vcd>")
    return " ".join(map(str, rtlsim._run_command(sim, built, plusargs, run / "sim.log")))
