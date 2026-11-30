"""Shared paths, configuration selection and file helpers of the gate-level track.

The scripts in syn/gls/ import this module; it in turn makes the synthesis
scripts of syn/ (run_synth, parse_reports) and the harness of sim/ importable,
so that the gate-level flow reuses them instead of copying them.
"""
from __future__ import annotations

import csv
import getpass
import json
import re
import socket
import sys
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "syn", ROOT / "sim", ROOT / "model", ROOT / "tests", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from parkfx import Config  # noqa: E402

RESULTS = ROOT / "results" / "gls"
BUILD = ROOT / "build" / "gls"
MANIFEST_PATH = ROOT / "params" / "manifest.json"
SYNTH_RESULTS = ROOT / "results" / "synth"
# Design Compiler runs of this track live next to the synthesis campaigns,
# in build/syn/<NETLIST_CAMPAIGN>/<config>_<period>ps/ (syn/run_synth.py layout).
NETLIST_CAMPAIGN = "gls-netlists"


def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def seeds() -> dict[str, int]:
    return manifest()["seeds"]


def select_configs(names: Iterable[str] | None) -> list[Config]:
    """The configurations named on a command line, or the manifest defaults."""
    chosen = list(names) if names else manifest()["defaults"]
    return [Config.from_name(name) for name in chosen]


def manifest_row(cfg: Config) -> dict:
    """The params/manifest.json row of ``cfg``, or an equivalent one for a
    configuration the manifest does not list (role "other")."""
    for row in manifest()["configs"]:
        if row["name"] == cfg.name:
            return row
    key = "lut_bits" if cfg.arch == "lut" else "n_iter"
    row = {"name": cfg.name, "arch": cfg.arch, key: getattr(cfg, key), "role": "other"}
    if cfg.unroll != 1:            # as the manifest writes it: only when it is not 1
        row["unroll"] = cfg.unroll
    return row


def config_order(cfg: Config) -> tuple[int, int, str]:
    """Sort key: manifest order, then configurations the manifest does not list."""
    names = [row["name"] for row in manifest()["configs"]]
    return (names.index(cfg.name) if cfg.name in names else len(names), cfg.arch_code, cfg.name)


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def common_period_ps() -> int:
    """The synthesis track's common clock period (results/synth/campaigns.csv)."""
    rows = [r for r in read_csv(SYNTH_RESULTS / "campaigns.csv") if r["campaign"] == "common"]
    if len(rows) != 1 or not rows[0]["common_period_ns"]:
        raise SystemExit("results/synth/campaigns.csv has no common clock period")
    return round(float(rows[0]["common_period_ns"]) * 1000)


def committed_synthesis_row(cfg: Config, period_ps: int) -> dict[str, str] | None:
    """The committed results/synth/synth_summary.csv row of ``cfg`` at the common clock."""
    period = f"{period_ps / 1000:.3f}"
    for row in read_csv(SYNTH_RESULTS / "synth_summary.csv"):
        if (row["config"], row["campaign"], row["period_constraint_ns"]) == (cfg.name, "common", period):
            return row
    return None


def netlist_campaign_dir() -> Path:
    return ROOT / "build" / "syn" / NETLIST_CAMPAIGN


def netlist_dir(cfg: Config, period_ps: int) -> Path:
    """Run directory of the Design Compiler run that wrote ``cfg``'s netlist."""
    return netlist_campaign_dir() / f"{cfg.name}_{period_ps}ps"


def netlist_files(cfg: Config, period_ps: int) -> dict[str, Path]:
    """park_core.v, .sdf and .sdc of a finished run; exits when one is missing."""
    run_dir = netlist_dir(cfg, period_ps)
    files = {ext: run_dir / f"park_core.{ext}" for ext in ("v", "sdf", "sdc")}
    missing = [str(p.relative_to(ROOT)) for p in files.values() if not p.is_file()]
    if missing:
        raise SystemExit(f"missing {', '.join(missing)}: run syn/gls/netlists.py {cfg.name} first")
    return files


def write_csv(path: Path, rows: list[dict], columns: list[str] | None = None) -> None:
    """Rows as CSV with ``\\n`` line ends; columns default to the first row's keys."""
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = columns or list(rows[0])
    with open(path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


def scrub(text: str) -> str:
    """``text`` without site paths, license servers, host or user names
    (syn/parse_reports.py's scrubber, which the synthesis results use too)."""
    import parse_reports
    return parse_reports.scrubber()(text)


def assert_clean(paths: Iterable[Path]) -> None:
    """Exit if a file still names a site path, license server, host or user."""
    import parse_reports
    host = socket.gethostname().split(".")[0]
    identity = re.compile(rf"\b({re.escape(host)}|{re.escape(getpass.getuser())})\b")
    for path in paths:
        text = path.read_text(errors="replace")
        found = (parse_reports.SITE_PATH.search(text) or parse_reports.LICENSE_SERVER.search(text)
                 or identity.search(text))
        if found:
            raise SystemExit(f"{path.relative_to(ROOT)} still contains '{found.group(0)}'")


def relative(path: Path) -> str:
    """``path`` relative to the repository root, for logs and CSV files."""
    return str(Path(path).resolve().relative_to(ROOT))
