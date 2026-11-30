"""What the robot report reads from the synthesis track's ``results/synth``.

The report converts cycle counts to time with a post-synthesis clock and
quotes each core's post-synthesis cell area.  Both are read from the files
the synthesis track committed, when the report runs, never copied:

    synth_summary.csv   one row per Design Compiler run (configuration,
                        campaign, clock period, met / violated, area, ...)
    rtl_sources.csv     SHA-256 of every RTL file each campaign synthesised
    campaigns.csv       the common clock period of the ``common`` campaign

A row is used only when the RTL its campaign synthesised is the RTL the
robot's traces were simulated from (every file of ``rtl/files.f`` and the
list itself, compared by SHA-256).  A row of another RTL revision is never
mixed in: the value is then reported as not available, with the reason.
Rows of a non-default ``hold_coef`` (an ablation of docs/DESIGN.md section
3.5; the demo runs the default build) are not used either.  The SHA-256 of
every file read is recorded by :func:`file_record`.
"""
from __future__ import annotations

import csv
import hashlib
from pathlib import Path

from .params import REPO_ROOT

SYNTH_DIR = Path("results") / "synth"
SUMMARY = SYNTH_DIR / "synth_summary.csv"
RTL_SOURCES = SYNTH_DIR / "rtl_sources.csv"
CAMPAIGNS = SYNTH_DIR / "campaigns.csv"
FILELIST = Path("rtl") / "files.f"
DEFAULT_HOLD_COEF = ("", "1")      # rows without the column, or of the default build
COMMON_CAMPAIGN = "common"
AREA_COLUMN = "area_total_cell_um2"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rtl_hashes(root: Path = REPO_ROOT) -> dict[str, str]:
    """SHA-256 of ``rtl/files.f`` and of every file it lists, by repository path."""
    listed = [line.strip() for line in (root / FILELIST).read_text().splitlines()
              if line.strip() and not line.strip().startswith(("#", "//"))]
    return {rel: sha256_file(root / rel) for rel in [str(FILELIST), *listed]}


def differing_files(a: dict[str, str], b: dict[str, str]) -> list[str]:
    return sorted(f for f in set(a) | set(b) if a.get(f) != b.get(f))


def read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or ()), list(reader)


def file_record(root: Path = REPO_ROOT) -> dict[str, str | None]:
    """SHA-256 of each results/synth file the report reads (None when absent)."""
    return {str(rel): (sha256_file(root / rel) if (root / rel).is_file() else None)
            for rel in (SUMMARY, RTL_SOURCES, CAMPAIGNS)}


def campaign_rtl(root: Path = REPO_ROOT) -> dict[str, dict[str, str]] | None:
    """RTL hashes per synthesis campaign, or None without rtl_sources.csv."""
    path = root / RTL_SOURCES
    if not path.is_file():
        return None
    campaigns: dict[str, dict[str, str]] = {}
    for row in read_rows(path)[1]:
        campaigns.setdefault(row["campaign"], {})[row["file"]] = row["sha256"]
    return campaigns


def revision_status(simulated: dict[str, str], root: Path = REPO_ROOT) -> dict:
    """Per campaign of results/synth: does it describe the simulated RTL?"""
    campaigns = campaign_rtl(root)
    if campaigns is None:
        return {"known": False, "reason": f"{RTL_SOURCES} not found", "campaigns": {}}
    return {"known": True, "campaigns": {
        name: {"same_rtl": not differing_files(hashes, simulated),
               "differing_files": differing_files(hashes, simulated)}
        for name, hashes in sorted(campaigns.items())}}


def usable_rows(rows: list[dict[str, str]], simulated: dict[str, str] | None,
                root: Path) -> tuple[list[dict[str, str]], str | None]:
    """Rows of the default build whose campaign synthesised ``simulated``.

    With ``simulated`` None no revision check is made (the caller has no RTL
    to compare with).  Returns the rows and, when rows were dropped because of
    their revision and none is left, the reason."""
    rows = [r for r in rows if r.get("hold_coef", "") in DEFAULT_HOLD_COEF]
    if simulated is None or not rows:
        return rows, None
    status = revision_status(simulated, root)
    if not status["known"]:
        return [], f"cannot tell which RTL results/synth describes ({status['reason']})"
    same = {c for c, s in status["campaigns"].items() if s["same_rtl"]}
    kept = [r for r in rows if r.get("campaign") in same]
    if kept:
        return kept, None
    other = sorted({r.get("campaign", "?") for r in rows})
    files = sorted({f for c in other for f in status["campaigns"].get(c, {}).get("differing_files", [])})
    return [], (f"results/synth describes another RTL revision (campaign {', '.join(other)}: "
                f"{len(files)} RTL file(s) differ from the simulated RTL)")


def common_period_ns(root: Path = REPO_ROOT) -> str | None:
    """The period of the ``common`` campaign in campaigns.csv, as written."""
    path = root / CAMPAIGNS
    if not path.is_file():
        return None
    for row in read_rows(path)[1]:
        if row.get("campaign") == COMMON_CAMPAIGN and row.get("common_period_ns"):
            return row["common_period_ns"]
    return None


def area_at_common_period(config: str, simulated: dict[str, str] | None,
                          root: Path = REPO_ROOT) -> dict:
    """Post-synthesis cell area of ``config`` at the common clock period.

    The row is a run at exactly that period that met timing, of the default
    build and of the simulated RTL; a ``common`` campaign row is preferred over
    one of another campaign at the same period."""
    entry = {"quantity": f"{AREA_COLUMN} of {SUMMARY}", "available": False, "area_um2": None}
    period = common_period_ns(root)
    if not (root / SUMMARY).is_file():
        return entry | {"reason": f"{SUMMARY} not found"}
    if period is None:
        return entry | {"reason": f"no common period in {CAMPAIGNS}"}
    fields, rows = read_rows(root / SUMMARY)
    missing = [c for c in ("config", "period_constraint_ns", "met", AREA_COLUMN) if c not in fields]
    if missing:
        return entry | {"reason": f"{SUMMARY} has no column {', '.join(map(repr, missing))}"}
    rows = [r for r in rows if r["config"] == config and r["met"] == "yes"
            and float(r["period_constraint_ns"]) == float(period)]
    if not rows:
        return entry | {"period_ns": period,
                        "reason": f"no run of {config!r} at {period} ns that met timing"}
    rows, reason = usable_rows(rows, simulated, root)
    if not rows:
        return entry | {"period_ns": period, "reason": reason}
    row = next((r for r in rows if r.get("campaign") == COMMON_CAMPAIGN), rows[0])
    return entry | {"available": True, "area_um2": float(row[AREA_COLUMN]), "period_ns": period,
                    "campaign": row.get("campaign"),
                    "stage": "post-synthesis (Design Compiler), before placement"}
