"""Shared paths, configuration selection and file helpers of the gate-level track.

The scripts in syn/gls/ import this module; it in turn makes the synthesis
scripts of syn/ (run_synth, parse_reports) and the harness of sim/ importable,
so that the gate-level flow reuses them instead of copying them.
"""
from __future__ import annotations

import csv
import getpass
import hashlib
import json
import re
import socket
import sys
from dataclasses import dataclass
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
# What the track measures by default: the manifest's default configurations,
# their rotator counterparts (docs/DESIGN.md 9.4) and the two folded cores
# without the hold of the register after the rotation (HOLD_COEF = 0,
# sections 3.5 and 9.2), which exist only so that the hold can be measured.
TRACK_CONFIGS = ("lut256", "fold14", "pipe14", "rfold14", "rpipe14", "fold14-hold0", "rfold14-hold0")
# Suffix of a HOLD_COEF = 0 build: the synthesis track's variant name
# (syn/run_synth.py VARIANTS), so both tracks name the same netlist alike.
HOLD0_SUFFIX = "-hold0"
# Campaigns of results/synth/synth_summary.csv that hold the committed
# synthesis row of a netlist at the common clock: "common" for every
# configuration, "hold" for the HOLD_COEF = 0 variants.
SYNTH_CAMPAIGNS = ("common", "hold")


@dataclass(frozen=True)
class Design(Config):
    """A configuration as this track builds it: a parkfx :class:`Config`
    plus ``hold_coef``, the HOLD_COEF parameter of park_core (docs/DESIGN.md
    3.5, 9.2), which changes no value and no cycle and is therefore no part
    of a Config.  Everything a Config has (latency, II, family, defines) is
    the base configuration's; ``name`` adds ``-hold0`` when ``hold_coef`` is 0."""
    hold_coef: int = 1

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.hold_coef not in (0, 1):
            raise ValueError(f"hold_coef must be 0 or 1, got {self.hold_coef!r}")
        if self.hold_coef == 0 and not self.folded:
            raise ValueError(f"HOLD_COEF changes only the folded cores, not {self.base.name}")

    @property
    def base(self) -> Config:
        """The configuration without HOLD_COEF."""
        return Config(self.arch, lut_bits=self.lut_bits, n_iter=self.n_iter, unroll=self.unroll)

    @property
    def name(self) -> str:
        return self.base.name + ("" if self.hold_coef else HOLD0_SUFFIX)

    @property
    def is_variant(self) -> bool:
        return self.hold_coef == 0

    @property
    def extra_defines(self) -> dict[str, int] | None:
        """Testbench macros of an RTL build of this design (rtlsim's
        ``extra_defines``); None for the default HOLD_COEF = 1."""
        return None if self.hold_coef else {"HOLD_COEF": 0}

    @classmethod
    def from_name(cls, name: str) -> "Design":
        base_name, hold0 = (name[:-len(HOLD0_SUFFIX)], True) if name.endswith(HOLD0_SUFFIX) else (name, False)
        cfg = Config.from_name(base_name)
        return cls(cfg.arch, lut_bits=cfg.lut_bits, n_iter=cfg.n_iter, unroll=cfg.unroll,
                   hold_coef=0 if hold0 else 1)

    def __str__(self) -> str:
        return self.name


def design(name: str) -> Design:
    return Design.from_name(name)


def manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text())


def seeds() -> dict[str, int]:
    return manifest()["seeds"]


def select_configs(names: Iterable[str] | None) -> list[Design]:
    """The configurations named on a command line, or TRACK_CONFIGS."""
    return [Design.from_name(name) for name in (list(names) if names else TRACK_CONFIGS)]


def manifest_row(cfg: Config) -> dict:
    """The params/manifest.json row of ``cfg`` as syn/run_synth.py builds its
    runs: the manifest row, a ``-hold0`` variant of one (role "ablation",
    settings HOLD_COEF = 0), or an equivalent row for a configuration the
    manifest does not list (role "other")."""
    import run_synth
    return run_synth.config_row(cfg.name, manifest())


def config_order(cfg: Config) -> tuple[int, int, int, str]:
    """Sort key: manifest order, a HOLD_COEF = 0 variant right after its base
    configuration, then configurations the manifest does not list."""
    names = [row["name"] for row in manifest()["configs"]]
    base = cfg.base.name if isinstance(cfg, Design) else cfg.name
    variant = int(isinstance(cfg, Design) and cfg.is_variant)
    return (names.index(base) if base in names else len(names), variant, cfg.arch_code, cfg.name)


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def common_period_ps() -> int:
    """The synthesis track's common clock period (results/synth/campaigns.csv)."""
    rows = [r for r in read_csv(SYNTH_RESULTS / "campaigns.csv") if r["campaign"] == "common"]
    if len(rows) != 1 or not rows[0]["common_period_ns"]:
        raise SystemExit("results/synth/campaigns.csv has no common clock period")
    return round(float(rows[0]["common_period_ns"]) * 1000)


def committed_synthesis_row(cfg: Config, period_ps: int,
                            rows: list[dict[str, str]] | None = None) -> dict[str, str] | None:
    """The committed results/synth/synth_summary.csv row of ``cfg`` at
    ``period_ps``: of campaign common, else (a HOLD_COEF = 0 variant) of
    campaign hold; None when neither has one."""
    period = f"{period_ps / 1000:.3f}"
    rows = read_csv(SYNTH_RESULTS / "synth_summary.csv") if rows is None else rows
    for campaign in SYNTH_CAMPAIGNS:
        for row in rows:
            if (row["config"], row["campaign"], row["period_constraint_ns"]) == (cfg.name, campaign, period):
                return row
    return None


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def current_rtl() -> dict[str, str]:
    """SHA-256 of rtl/files.f and the files it lists, as they are now."""
    files = ["rtl/files.f"] + [line.strip() for line in (ROOT / "rtl" / "files.f").read_text().splitlines()
                               if line.strip() and not line.strip().startswith(("#", "//"))]
    return {rel: sha256_file(ROOT / rel) for rel in files}


def synth_rtl(campaign: str) -> dict[str, str]:
    """SHA-256 of the RTL files a results/synth campaign synthesised
    (results/synth/rtl_sources.csv)."""
    return {r["file"]: r["sha256"] for r in read_csv(SYNTH_RESULTS / "rtl_sources.csv")
            if r["campaign"] == campaign}


def measured_rtl() -> dict[str, str]:
    """SHA-256 of the RTL files the measured netlists were synthesised from:
    results/synth/rtl_sources.csv of the campaign each netlist was compared
    with (results/gls/netlist_check.csv), which the check found equal to the
    snapshot of the netlist rerun for every configuration."""
    rows = read_csv(RESULTS / "netlist_check.csv")
    checks = [r for r in rows if r["quantity"] == "rtl_sha256"]
    if not checks or any(r["equal"] != "yes" for r in checks):
        raise SystemExit("netlist_check.csv does not tie every netlist to results/synth/rtl_sources.csv")
    campaigns = sorted({r["committed"] for r in rows if r["quantity"] == "synth_campaign"} or {"common"})
    tables = [synth_rtl(c) for c in campaigns]
    if any(t != tables[0] for t in tables):
        raise SystemExit(f"the campaigns {campaigns} of results/synth synthesised different RTL")
    return tables[0]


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
