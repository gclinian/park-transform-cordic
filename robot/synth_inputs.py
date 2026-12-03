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
3.5) or with ``constrain_inputs`` 0 (input paths untimed, an ablation of
section 9.2) are not used either: the demo simulates the default build.

The synthesis track's derived tables are read as well, to say what sets each
core's clock and to check that both tracks quote the same numbers:

    achieved_clock.csv, achieved_clock_extension.csv
                        achieved period per configuration, its bracket
    critical_paths.csv  the path class and stage that fail first one ladder
                        step below the achieved period, with both slacks
    inputs_ablation.csv the achieved period with every input path untimed
    variation.csv       the spread of identical RTL between synthesis runs,
                        the project's tie thresholds (read through their one
                        definition, syn/variation.py)
    area_common.csv     the cell area at the common clock

These tables combine rows of several campaigns without naming each row's
campaign, so they are used only when every campaign of rtl_sources.csv
synthesised the simulated RTL.  The SHA-256 of every file read is recorded by
:func:`file_record`.
"""
from __future__ import annotations

import csv
import hashlib
from pathlib import Path

from syn import variation as tie_rule

from .params import REPO_ROOT

SYNTH_DIR = Path("results") / "synth"
SUMMARY = SYNTH_DIR / "synth_summary.csv"
RTL_SOURCES = SYNTH_DIR / "rtl_sources.csv"
CAMPAIGNS = SYNTH_DIR / "campaigns.csv"
FILELIST = Path("rtl") / "files.f"
ACHIEVED_TABLES = (SYNTH_DIR / "achieved_clock.csv", SYNTH_DIR / "achieved_clock_extension.csv")
CRITICAL_PATHS = SYNTH_DIR / "critical_paths.csv"
INPUTS_ABLATION = SYNTH_DIR / "inputs_ablation.csv"
VARIATION = SYNTH_DIR / "variation.csv"
AREA_COMMON = SYNTH_DIR / "area_common.csv"
DERIVED_TABLES = (*ACHIEVED_TABLES, CRITICAL_PATHS, INPUTS_ABLATION, VARIATION, AREA_COMMON)
DEFAULT_HOLD_COEF = ("", "1")      # rows without the column, or of the default build
DEFAULT_CONSTRAIN_INPUTS = ("", "1")
COMMON_CAMPAIGN = "common"
AREA_COLUMN = "area_total_cell_um2"
PERIOD_COLUMN = "period_constraint_ns"
# Two periods (ns) or areas closer than this are the same number written twice.
SAME_NUMBER = 1e-9


class SynthNumber(float):
    """A number read from results/synth that keeps the text it was written as.

    It computes like the float it parses to; the report writes ``text`` back
    into its own tables, so "-0.000" (a violation below 0.5 ps) stays
    "-0.000" instead of becoming "-0.0", and "1.750" stays "1.750"."""

    text: str

    def __new__(cls, text: str) -> "SynthNumber":
        value = super().__new__(cls, text)
        value.text = text.strip()
        return value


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
            for rel in (SUMMARY, RTL_SOURCES, CAMPAIGNS, *DERIVED_TABLES)}


def default_build(row: dict[str, str]) -> bool:
    """A run of the build the demo simulates: HOLD_COEF 1, input paths timed."""
    return (row.get("hold_coef", "") in DEFAULT_HOLD_COEF
            and row.get("constrain_inputs", "") in DEFAULT_CONSTRAIN_INPUTS)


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
    rows = [r for r in rows if default_build(r)]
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
    return entry | {"available": True, "area_um2": SynthNumber(row[AREA_COLUMN]), "period_ns": period,
                    "campaign": row.get("campaign"),
                    "stage": "post-synthesis (Design Compiler), before placement"}


# --------------------------------------------------------------------------
# The synthesis track's derived tables
# --------------------------------------------------------------------------

def derived_tables_usable(simulated: dict[str, str] | None, root: Path = REPO_ROOT) -> str | None:
    """None when the derived tables describe the simulated RTL, else the reason
    they are not used (they mix campaigns, so every campaign must match)."""
    if simulated is None:
        return "no simulated RTL to compare results/synth with"
    status = revision_status(simulated, root)
    if not status["known"]:
        return f"cannot tell which RTL results/synth describes ({status['reason']})"
    other = [c for c, s in status["campaigns"].items() if not s["same_rtl"]]
    if other:
        return (f"results/synth combines campaigns of another RTL revision ({', '.join(other)}) "
                "in its derived tables")
    return None


def _row_of(path: Path, config: str, **match: str) -> dict[str, str] | None:
    if not path.is_file():
        return None
    return next((r for r in read_rows(path)[1] if r.get("config") == config
                 and all(r.get(k) == v for k, v in match.items())), None)


def _number(text: str | None) -> SynthNumber | None:
    try:
        return SynthNumber(text) if text not in (None, "") else None
    except ValueError:
        return None


def clock_limit(config: str, simulated: dict[str, str] | None, root: Path = REPO_ROOT) -> dict:
    """What the synthesis track measured about ``config``'s achieved clock.

    From achieved_clock*.csv: the achieved period, the first failing period
    below it and the bracket between them, and the timing stage.  From
    critical_paths.csv (row ``clock`` achieved): the path class
    (reg2reg, in2reg, or a tie written ``a=b``) and the pipeline stage that
    fail first one ladder step below, and the worst register-to-register and
    input-to-register slacks there.  From inputs_ablation.csv, where the
    configuration has a row: the achieved period with every input path
    untimed (another constraint set)."""
    entry: dict = {"available": False}
    reason = derived_tables_usable(simulated, root)
    if reason:
        return entry | {"reason": reason}
    achieved = next((row for path in ACHIEVED_TABLES
                     if (row := _row_of(root / path, config)) is not None), None)
    if achieved is None:
        return entry | {"reason": f"no row for {config!r} in "
                                  + " or ".join(str(p) for p in ACHIEVED_TABLES)}
    entry |= {"available": True,
              "achieved_period_ns": _number(achieved.get("achieved_period_ns")),
              "first_fail_below_ns": _number(achieved.get("first_fail_below_ns")),
              "bracket_pct": _number(achieved.get("bracket_pct")),
              "achieved_campaign": achieved.get("campaign"),
              "stage": achieved.get("stage")}
    path = _row_of(root / CRITICAL_PATHS, config, clock="achieved")
    if path is not None:
        entry |= {"limiting_class_at_first_fail": path.get("limiting_class_at_first_fail") or None,
                  "limiting_stage_at_first_fail": path.get("limiting_stage_at_first_fail") or None,
                  "failing_stages_at_first_fail": path.get("failing_stages_at_first_fail") or None,
                  "reg2reg_slack_at_first_fail_ns": _number(path.get("reg2reg_slack_at_first_fail_ns")),
                  "in2reg_slack_at_first_fail_ns": _number(path.get("in2reg_slack_at_first_fail_ns"))}
    ablation = _row_of(root / INPUTS_ABLATION, config)
    if ablation is not None:
        entry |= {"achieved_period_inputs_false_ns": _number(ablation.get("achieved_period_inputs_false_ns")),
                  "limiting_class_inputs_false": ablation.get("limiting_class_inputs_false") or None}
    return entry


def variation_thresholds(simulated: dict[str, str] | None, root: Path = REPO_ROOT) -> dict:
    """The project's tie thresholds (syn/variation.py, from variation.csv):
    {'period_pct': ..., 'area_pct': ...} in % to three decimals, each None
    when not available, and with each the min and max of the set that defines
    it ('period_set', 'area_set': [min, max] as printed), from which
    :func:`within_variation` decides a tie exactly."""
    out = {"period_pct": None, "area_pct": None}
    if derived_tables_usable(simulated, root) or not (root / VARIATION).is_file():
        return out
    thresholds = tie_rule.read(root / VARIATION)
    for quantity, key in ((tie_rule.PERIOD, "period"), (tie_rule.AREA, "area")):
        if quantity in thresholds:
            out[f"{key}_pct"] = round(thresholds[quantity].pct, 3)
            out[f"{key}_set"] = [thresholds[quantity].min, thresholds[quantity].max]
    return out


def within_variation(a: float | str, b: float | str, bounds: list[str] | None) -> bool | None:
    """Whether two values lie within the threshold whose defining set has
    ``bounds`` = [min, max] (``variation_thresholds``), exactly; None without."""
    if not bounds:
        return None
    threshold = tie_rule.Threshold("", tie_rule.Fraction(bounds[1]) / tie_rule.Fraction(bounds[0]))
    return threshold.tie(a, b)


def agreement(config: str, period_ns: float | None, area_um2: float | None,
              simulated: dict[str, str] | None, root: Path = REPO_ROOT) -> dict:
    """Do the robot's achieved period (from synth_summary.csv by its own rule)
    and area at the common clock equal what the synthesis track's tables state
    for the same configuration?  ``passed`` is None when there is nothing to
    compare (a value or a table not available)."""
    reason = derived_tables_usable(simulated, root)
    if reason:
        return {"passed": None, "reason": reason}
    limit = clock_limit(config, simulated, root)
    area_row = _row_of(root / AREA_COMMON, config)
    theirs_period = limit.get("achieved_period_ns")
    theirs_area = _number(area_row.get(AREA_COLUMN)) if area_row else None
    compared, passed = {}, True
    for name, ours, theirs, table in (("achieved_period_ns", period_ns, theirs_period,
                                       " or ".join(str(p) for p in ACHIEVED_TABLES)),
                                      ("area_common_um2", area_um2, theirs_area, str(AREA_COMMON))):
        if ours is None or theirs is None:
            compared[name] = {"robot": ours, "synthesis": theirs, "table": table, "equal": None}
            continue
        equal = abs(ours - theirs) <= SAME_NUMBER * max(1.0, abs(theirs))
        compared[name] = {"robot": ours, "synthesis": theirs, "table": table, "equal": equal}
        passed = passed and equal
    if all(c["equal"] is None for c in compared.values()):
        return {"passed": None, "compared": compared, "reason": "nothing to compare"}
    return {"passed": passed, "compared": compared}
