"""Measured numbers the overview figure takes from other tracks, read when
the figure is drawn.

    results/synth/synth_summary.csv            cell areas (campaigns common, extension)
    results/synth/achieved_clock.csv           post-synthesis achieved period (campaign sweep)
    results/synth/achieved_clock_extension.csv the same for the arch-extension rows
    results/synth/critical_paths.csv           what fails first one ladder step below it
    results/synth/variation.csv                how far synthesis alone moves area and period
    results/synth/rtl_sources.csv              SHA-256 of the RTL each synthesis campaign read
    results/pnr/achieved_clock.csv             post-route achieved period (campaign ladder)
    results/pnr/raw/ladder/rtl_hashes.json     SHA-256 of the RTL that campaign implemented
    results/tests/summary_vcs.csv              latency and II observed by the RTL regression
    results/tests/versions_vcs.json            SHA-256 of the sources that regression simulated

Nothing here is a constant copied from those files.  Every file read is
recorded with its SHA-256 (or as absent), and a number is used only when the
campaign that produced it recorded the RTL of this revision: the SHA-256 of
rtl/files.f and of every file it lists, as syn/run_synth.py records them.
Numbers of another revision, of an unrecorded one, or of a file that is
absent are left out, and `Measured.notes` says which and why.  The
throughput, the area comparisons and the spread of the clocks are derived
(from measured and designed values), and labelled so.
"""
from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from parkfx.config import Config

ROOT = Path(__file__).resolve().parents[2]
OVERVIEW_CONFIGS = tuple(Config.from_name(n) for n in
                         ("lut256", "fold14", "pipe14", "rfold14", "rpipe14"))

SYNTH = "results/synth"
PNR = "results/pnr"
SYNTH_SUMMARY = f"{SYNTH}/synth_summary.csv"
SYNTH_ACHIEVED = f"{SYNTH}/achieved_clock.csv"
SYNTH_ACHIEVED_EXT = f"{SYNTH}/achieved_clock_extension.csv"
SYNTH_RTL = f"{SYNTH}/rtl_sources.csv"
SYNTH_CRITICAL = f"{SYNTH}/critical_paths.csv"
SYNTH_VARIATION = f"{SYNTH}/variation.csv"
PNR_ACHIEVED = f"{PNR}/achieved_clock.csv"
PNR_CAMPAIGN = "ladder"
PNR_RTL = f"{PNR}/raw/{PNR_CAMPAIGN}/rtl_hashes.json"
TESTS_SUMMARY = "results/tests/summary_vcs.csv"
TESTS_VERSIONS = "results/tests/versions_vcs.json"
INPUT_FILES = (SYNTH_SUMMARY, SYNTH_ACHIEVED, SYNTH_ACHIEVED_EXT, SYNTH_CRITICAL,
               SYNTH_VARIATION, SYNTH_RTL, PNR_ACHIEVED, PNR_RTL, TESTS_SUMMARY, TESTS_VERSIONS)
# variation.csv sets its thresholds from the areas at the common clock and the
# achieved periods of the ladder sweep: both campaigns must be of this RTL.
VARIATION_CAMPAIGNS = ("common", "sweep")
# Area comparisons the overview states (derived from the areas at the common
# constraint): (configuration, reference, what changes, what stays).
AREA_PAIRS = (("rfold14", "fold14", "rotator", "folded"),
              ("rpipe14", "pipe14", "rotator", "pipelined"),
              ("pipe14", "fold14", "pipelined", "CORDIC + multipliers"),
              ("rpipe14", "rfold14", "pipelined", "rotator"))
AREA_CHANGES = {"rotator": "rotator instead of CORDIC coefficients + 4 multipliers",
                "pipelined": "pipelined instead of folded"}
CURRENT, OTHER, UNRECORDED, ABSENT = ("this revision", "another revision", "not recorded",
                                      "absent")


def _rtl_reason(who: str, status: str, record: str) -> str:
    """Why a campaign's numbers are left out: '<who> measured another revision ...'."""
    if status == OTHER:
        return f"{who} measured another revision of the RTL ({record})."
    return f"{who} has no RTL record in {record}."


# Area columns of synth_summary.csv whose sum is the total cell area.
AREA_PARTS = (("area_datapath_um2", "multiplier datapath (u_dp)"),
              ("area_trig_engine_um2", "trig engine without ROM (u_trig)"),
              ("area_rom_um2", "sine ROMs (u_rom_a, u_rom_b)"),
              ("area_rotator_um2", "rotator (u_rot)"),
              ("area_remainder_um2", "top level"))
AREA_TOLERANCE_UM2 = 0.06   # the parts are rounded to 0.01 um^2 each
# The four multipliers inside u_dp: combinational cells of u_dp in the fan-in of
# the four product registers (the synthesis track's cone, filtered to u_dp, so
# it is part of area_datapath_um2).
MULT_COLUMN = "area_dp_products_um2"


@dataclass(frozen=True)
class Input:
    path: str          # repository-relative
    sha256: str        # of the file's bytes; "" when absent
    describes: str     # the RTL revision(s) the file's numbers belong to
    used_for: str      # what the overview took from it, or why nothing


@dataclass(frozen=True)
class Value:
    config: str
    quantity: str
    value: str         # as written in the source, or as derived here
    unit: str
    kind: str          # measured | derived | constraint
    conditions: str    # stage, corner, constraint: what makes values comparable
    source: str        # file
    row: str           # which row of the file


@dataclass
class Measured:
    inputs: list[Input] = field(default_factory=list)
    values: list[Value] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    rtl_digest: str = ""

    def get(self, config: str, quantity: str) -> Value | None:
        return next((v for v in self.values if v.config == config and v.quantity == quantity),
                    None)

    def number(self, config: str, quantity: str) -> float | None:
        v = self.get(config, quantity)
        return None if v is None else float(v.value)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_rtl(root: Path) -> dict[str, str]:
    """SHA-256 of rtl/files.f and of every file it lists, keyed by the
    repository-relative path (the record of syn/run_synth.py)."""
    lines = (root / "rtl" / "files.f").read_text().splitlines()
    files = ["rtl/files.f"] + [ln.strip() for ln in lines
                               if ln.strip() and not ln.strip().startswith(("#", "//"))]
    return {rel: sha256_file(root / rel) for rel in files}


def rtl_digest(hashes: dict[str, str]) -> str:
    """One digest for a set of file hashes: SHA-256 of the sorted 'path sha' lines."""
    text = "".join(f"{p} {h}\n" for p, h in sorted(hashes.items()))
    return hashlib.sha256(text.encode()).hexdigest()


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _default_hold(row: dict) -> bool:
    """A row of the default build: HOLD_COEF = 1 (or a column that does not apply)."""
    return row.get("hold_coef", "") in ("", "1")


def _fmt_period(text: str) -> str:
    return f"{float(text):.3f}"


class _Omissions:
    """Numbers left out, grouped by reason: 'No area of lut256, fold14: ...'."""

    def __init__(self):
        self.by_reason: dict[tuple[str, str], list[str]] = {}

    def add(self, what: str, config: str, reason: str) -> None:
        self.by_reason.setdefault((what, reason), []).append(config)

    def notes(self) -> list[str]:
        return [f"No {what} of {', '.join(configs)}: {reason}"
                for (what, reason), configs in self.by_reason.items()]


def read_measured(root: Path = ROOT) -> Measured:
    """Everything the overview may draw from results/synth and results/pnr."""
    m = Measured()
    left_out = _Omissions()
    rtl = current_rtl(root)
    m.rtl_digest = rtl_digest(rtl)
    present = {rel: (root / rel).is_file() for rel in INPUT_FILES}
    used: dict[str, list[str]] = {rel: [] for rel in INPUT_FILES}
    describes: dict[str, str] = {rel: "" for rel in INPUT_FILES}

    # ---- which campaigns measured this revision
    synth_status: dict[str, str] = {}
    if present[SYNTH_RTL]:
        recorded: dict[str, dict[str, str]] = {}
        for r in read_csv(root / SYNTH_RTL):
            recorded.setdefault(r["campaign"], {})[r["file"]] = r["sha256"]
        synth_status = {camp: CURRENT if h == rtl else OTHER for camp, h in recorded.items()}
        describes[SYNTH_RTL] = "; ".join(f"campaign {c}: {s}" for c, s in synth_status.items())
        used[SYNTH_RTL].append("RTL check of the synthesis campaigns")

    def campaign_status(camp: str) -> str:
        if not present[SYNTH_RTL]:
            return UNRECORDED
        return synth_status.get(camp, UNRECORDED)

    pnr_status = ABSENT
    if present[PNR_RTL]:
        pnr_status = CURRENT if json.loads((root / PNR_RTL).read_text()) == rtl else OTHER
        describes[PNR_RTL] = f"campaign {PNR_CAMPAIGN}: {pnr_status}"
        used[PNR_RTL].append(f"RTL check of the place-and-route campaign {PNR_CAMPAIGN}")
    elif present[PNR_ACHIEVED]:
        pnr_status = UNRECORDED

    # ---- areas at the common clock constraint
    summary = read_csv(root / SYNTH_SUMMARY) if present[SYNTH_SUMMARY] else []
    if summary:
        campaigns = dict.fromkeys(r["campaign"] for r in summary)
        describes[SYNTH_SUMMARY] = "; ".join(f"campaign {c}: {campaign_status(c)}"
                                             for c in campaigns)
    common = [r for r in summary if r["campaign"] == "common"]
    periods = sorted({r["period_constraint_ns"] for r in common})
    if not present[SYNTH_SUMMARY]:
        m.notes.append(f"No areas: {SYNTH_SUMMARY} is absent.")
    elif len(periods) != 1:
        m.notes.append(f"No areas: {SYNTH_SUMMARY} holds {len(periods)} periods of campaign "
                       "common, not one common clock constraint.")
    else:
        period = periods[0]
        for cfg in OVERVIEW_CONFIGS:
            rows = [r for r in summary if r["config"] == cfg.name and _default_hold(r)
                    and r["campaign"] in ("common", "extension")
                    and r["period_constraint_ns"] == period]
            rows.sort(key=lambda r: r["campaign"] != "common")      # common first
            if not rows:
                left_out.add("area", cfg.name, f"no run at the common constraint "
                             f"{_fmt_period(period)} ns in {SYNTH_SUMMARY}.")
                continue
            row = rows[0]
            status = campaign_status(row["campaign"])
            if status != CURRENT:
                left_out.add("area", cfg.name, _rtl_reason(
                    f"synthesis campaign {row['campaign']}", status, SYNTH_RTL))
                continue
            where = (f"campaign {row['campaign']}, "
                     f"period_constraint_ns {row['period_constraint_ns']}")
            cond = (f"post-synthesis (Design Compiler {row.get('dc_version', '')}), "
                    f"{row.get('library', '')}, clock constraint {_fmt_period(period)} ns")
            m.values.append(Value(cfg.name, "period_constraint_ns", _fmt_period(period), "ns",
                                  "constraint", cond, SYNTH_SUMMARY, where))
            m.values.append(Value(cfg.name, "timing_met", row["met"], "", "measured", cond,
                                  SYNTH_SUMMARY, where))
            m.values.append(Value(cfg.name, "area_total_cell_um2", row["area_total_cell_um2"],
                                  "um^2", "measured", cond, SYNTH_SUMMARY, where))
            parts = {col: row.get(col, "") or "0" for col, _ in AREA_PARTS}
            total = float(row["area_total_cell_um2"])
            if abs(sum(float(v) for v in parts.values()) - total) <= AREA_TOLERANCE_UM2:
                for col, value in parts.items():
                    m.values.append(Value(cfg.name, col, value, "um^2", "measured", cond,
                                          SYNTH_SUMMARY, where))
                _multipliers(m, cfg.name, row, float(parts["area_datapath_um2"]), cond, where)
            else:
                m.notes.append(f"No area breakdown of {cfg.name}: the parts in {SYNTH_SUMMARY} "
                               f"do not add up to its total {row['area_total_cell_um2']} um^2.")
            used[SYNTH_SUMMARY].append(f"{cfg.name} areas ({row['campaign']})")

    # ---- achieved post-synthesis periods and the stage that limits them
    for rel, camp in ((SYNTH_ACHIEVED, "sweep"), (SYNTH_ACHIEVED_EXT, "extension")):
        if present[rel]:
            describes[rel] = f"campaign {camp}: {campaign_status(camp)}"
    critical = read_csv(root / SYNTH_CRITICAL) if present[SYNTH_CRITICAL] else []
    if present[SYNTH_CRITICAL]:
        describes[SYNTH_CRITICAL] = "; ".join(
            f"achieved rows of campaign {c}: {campaign_status(c)}" for c in ("sweep", "extension"))
    for cfg in OVERVIEW_CONFIGS:
        found = None
        for rel, camp in ((SYNTH_ACHIEVED, "sweep"), (SYNTH_ACHIEVED_EXT, "extension")):
            if not present[rel]:
                continue
            rows = [r for r in read_csv(root / rel) if r["config"] == cfg.name and _default_hold(r)
                    and r.get("achieved_period_ns")]
            if rows:
                found = (rel, camp, rows[0])
                break
        if found is None:
            left_out.add("post-synthesis clock", cfg.name,
                         f"no row in {SYNTH_ACHIEVED} or {SYNTH_ACHIEVED_EXT}.")
            continue
        rel, camp, row = found
        status = campaign_status(camp)
        if status != CURRENT:
            left_out.add("post-synthesis clock", cfg.name, _rtl_reason(
                f"synthesis campaign {camp}", status, SYNTH_RTL))
            continue
        cond = row.get("stage", "post-synthesis")
        where = f"config {cfg.name}"
        period = row["achieved_period_ns"]
        m.values.append(Value(cfg.name, "achieved_period_ns", period, "ns", "measured", cond,
                              rel, where))
        fail = row.get("first_fail_below_ns", "")
        if fail:
            m.values.append(Value(cfg.name, "first_fail_below_ns", fail, "ns", "measured", cond,
                                  rel, where))
            limiter = _limiter(critical, cfg.name, period, fail)
            if limiter is None:
                left_out.add("clock limiter", cfg.name,
                             f"no achieved row in {SYNTH_CRITICAL} at {_fmt_period(period)} ns "
                             f"with first failing period {_fmt_period(fail)} ns."
                             if present[SYNTH_CRITICAL] else f"{SYNTH_CRITICAL} is absent.")
            else:
                for col in LIMITER_COLUMNS:
                    m.values.append(Value(
                        cfg.name, col, limiter[col], "", "measured",
                        f"{cond}; endpoints that fail one ladder step below the achieved "
                        f"period, at {_fmt_period(fail)} ns, grouped by pipeline stage, worst "
                        "first; stages or path classes the synthesis track counts as tied are "
                        "joined by '='", SYNTH_CRITICAL, f"config {cfg.name}, clock achieved"))
                used[SYNTH_CRITICAL].append(f"{cfg.name} clock limiter")
        mtps = 1000.0 / (float(period) * cfg.ii)
        m.values.append(Value(cfg.name, "throughput_mtps", f"{mtps:.1f}", "M transforms/s",
                              "derived", f"1 / (achieved_period_ns x II), II = {cfg.ii} (design)",
                              rel, where))
        used[rel].append(f"{cfg.name} achieved period")

    # ---- post-route achieved periods
    if present[PNR_ACHIEVED]:
        describes[PNR_ACHIEVED] = f"campaign {PNR_CAMPAIGN}: {pnr_status}"
        rows = [r for r in read_csv(root / PNR_ACHIEVED) if r.get("campaign") == PNR_CAMPAIGN]
        for cfg in OVERVIEW_CONFIGS:
            row = next((r for r in rows if r["config"] == cfg.name and _default_hold(r)
                        and r.get("achieved_period_ns")), None)
            if row is None:
                left_out.add("post-route clock", cfg.name,
                             f"no row of campaign {PNR_CAMPAIGN} in {PNR_ACHIEVED}.")
                continue
            if pnr_status != CURRENT:
                left_out.add("post-route clock", cfg.name, _rtl_reason(
                    f"place-and-route campaign {PNR_CAMPAIGN}", pnr_status, PNR_RTL))
                continue
            m.values.append(Value(cfg.name, "postroute_period_ns", row["achieved_period_ns"], "ns",
                                  "measured", row.get("stage", "post-route"), PNR_ACHIEVED,
                                  f"campaign {PNR_CAMPAIGN}, config {cfg.name}"))
            used[PNR_ACHIEVED].append(f"{cfg.name} post-route period")
    else:
        m.notes.append(f"No post-route clock: {PNR_ACHIEVED} is absent.")

    _read_variation(root, present, describes, used, campaign_status, m)
    _read_regression(root, rtl, present, describes, used, left_out, m)
    _derive(m)
    m.notes += left_out.notes()
    for rel in INPUT_FILES:
        sha = sha256_file(root / rel) if present[rel] else ""
        what = "; ".join(used[rel]) if used[rel] else ("nothing" if present[rel] else "absent")
        m.inputs.append(Input(rel, sha, describes[rel] or ("" if present[rel] else ABSENT), what))
    return m


def _read_regression(root, rtl, present, describes, used, left_out, m) -> None:
    """Latency and II the RTL regression observed (results/tests), used when
    it simulated the RTL of this revision: every file of rtl/files.f with the
    SHA-256 it has now (the regression records sources, not files.f)."""
    if not present[TESTS_SUMMARY]:
        for cfg in OVERVIEW_CONFIGS:
            left_out.add("observed latency and II", cfg.name, f"{TESTS_SUMMARY} is absent.")
        return
    status = UNRECORDED
    if present[TESTS_VERSIONS]:
        sources = json.loads((root / TESTS_VERSIONS).read_text()).get("sources_sha256", {})
        ran = {f: h for f, h in sources.items() if f.startswith("rtl/")}
        if ran:
            want = {f: h for f, h in rtl.items() if f != "rtl/files.f"}
            status = CURRENT if ran == want else OTHER
        describes[TESTS_VERSIONS] = f"regression (vcs): {status}"
        used[TESTS_VERSIONS].append("RTL check of the regression")
    describes[TESTS_SUMMARY] = f"regression (vcs): {status}"
    rows = {r["config"]: r for r in read_csv(root / TESTS_SUMMARY)}
    for cfg in OVERVIEW_CONFIGS:
        row = rows.get(cfg.name)
        if row is None or not row.get("latency_observed"):
            left_out.add("observed latency and II", cfg.name, f"no row in {TESTS_SUMMARY}.")
            continue
        if status != CURRENT:
            left_out.add("observed latency and II", cfg.name,
                         _rtl_reason("the RTL regression", status, TESTS_VERSIONS))
            continue
        cond = "RTL simulation (VCS regression), every transaction of the configuration"
        for quantity, col in (("latency_observed", "latency_observed"), ("ii_observed",
                                                                         "ii_observed")):
            m.values.append(Value(cfg.name, quantity, row[col], "cycles", "measured", cond,
                                  TESTS_SUMMARY, f"config {cfg.name}"))
        used[TESTS_SUMMARY].append(f"{cfg.name} latency and II")


LIMITER_COLUMNS = ("limiting_stage_at_first_fail", "limiting_class_at_first_fail",
                   "failing_stages_at_first_fail")


def _limiter(critical: list[dict], config: str, period: str, fail: str) -> dict | None:
    """What fails first one ladder step below the achieved period, from the
    achieved row of critical_paths.csv, used only when that row names the
    same achieved and first failing period as achieved_clock*.csv.  (At the
    achieved period itself many paths sit at zero slack, so the worst path
    reported there says little.)"""
    row = next((r for r in critical if r["config"] == config and r["clock"] == "achieved"), None)
    if row is None or not row.get("limiting_stage_at_first_fail"):
        return None
    try:
        same = (abs(float(row["period_constraint_ns"]) - float(period)) < 5e-4
                and abs(float(row["first_fail_below_ns"]) - float(fail)) < 5e-4)
    except ValueError:
        return None
    return {col: row[col] for col in LIMITER_COLUMNS} if same else None


def _multipliers(m: Measured, config: str, row: dict, datapath: float, cond: str,
                 where: str) -> None:
    """Area of the four multipliers inside u_dp, when the synthesis track
    measured it and it lies within u_dp's area."""
    if datapath <= 0:
        return
    text = row.get(MULT_COLUMN, "")
    if not text:
        m.notes.append(f"No multiplier area of {config}: {SYNTH_SUMMARY} has no {MULT_COLUMN}.")
        return
    if not 0 < float(text) <= datapath:
        m.notes.append(f"No multiplier area of {config}: {MULT_COLUMN} {text} um^2 does not lie "
                       f"within u_dp's {datapath:.2f} um^2.")
        return
    m.values.append(Value(config, MULT_COLUMN, text, "um^2", "measured",
                          f"{cond}; combinational cells of u_dp in the fan-in of the four "
                          "product registers", SYNTH_SUMMARY, where))


def _read_variation(root, present, describes, used, campaign_status, m) -> None:
    """The largest spread of area and of achieved period among runs that the
    synthesis track says should be equal (variation.csv): differences below
    it are not resolved.  The spread is recomputed from the set's min and max,
    not taken from the rounded spread_pct."""
    if not present[SYNTH_VARIATION]:
        m.notes.append(f"No synthesis variation: {SYNTH_VARIATION} is absent, so no difference "
                       "drawn here is marked as resolved or not.")
        return
    status = {c: campaign_status(c) for c in VARIATION_CAMPAIGNS}
    describes[SYNTH_VARIATION] = "; ".join(f"campaign {c}: {s}" for c, s in status.items())
    stale = [c for c, s in status.items() if s != CURRENT]
    if stale:
        m.notes.append(f"No synthesis variation: {SYNTH_VARIATION} is derived from campaigns "
                       f"{' and '.join(VARIATION_CAMPAIGNS)}. "
                       + _rtl_reason(f"Synthesis campaign {stale[0]}", status[stale[0]],
                                     SYNTH_RTL))
        return
    rows = read_csv(root / SYNTH_VARIATION)
    for quantity, name, fmt in (("area_um2", "variation_area_pct", "{:.2f}"),
                                ("period_ns", "variation_period_pct", "{:.3f}")):
        sets = [r for r in rows if r["quantity"] == quantity]
        if not sets:
            m.notes.append(f"No synthesis variation of {quantity}: no set in {SYNTH_VARIATION}.")
            continue
        widest = max(sets, key=lambda r: float(r["max"]) / float(r["min"]))
        spread = 100 * (float(widest["max"]) / float(widest["min"]) - 1)
        m.values.append(Value(
            "-", name, f"{spread:.2f}", "%", "derived",
            f"(max - min) / min of the widest set of runs that should be equal: "
            f"{widest['set']}, {widest['min_config']} {widest['min']} to {widest['max_config']} "
            f"{widest['max']}", SYNTH_VARIATION, f"quantity {quantity}, set '{widest['set']}'"))
        used[SYNTH_VARIATION].append(f"largest {quantity} spread")


def _derive(m: Measured) -> None:
    """Comparisons the overview states, computed from the values read."""
    names = [c.name for c in OVERVIEW_CONFIGS]
    area = {n: m.number(n, "area_total_cell_um2") for n in names}
    if all(v is not None for v in area.values()):
        period = m.get(names[0], "period_constraint_ns").value
        cond = (f"cell area at the common clock constraint {period} ns, post-synthesis, "
                "the same script")
        for a, b, change, same in AREA_PAIRS:
            m.values.append(Value(f"{a} / {b}", "area_change_pct",
                                  f"{100 * (area[a] / area[b] - 1):+.1f}", "%", "derived",
                                  f"{AREA_CHANGES[change]}, {same}; {cond}", SYNTH_SUMMARY,
                                  "area_total_cell_um2"))
        pairs = [(a, b) for i, a in enumerate(names) for b in names[i + 1:]]
        a, b = min(pairs, key=lambda p: max(area[p[0]], area[p[1]]) / min(area[p[0]],
                                                                         area[p[1]]))
        hi, lo = (a, b) if area[a] >= area[b] else (b, a)
        m.values.append(Value(f"{hi} / {lo}", "closest_area_difference_pct",
                              f"{100 * (area[hi] / area[lo] - 1):.2f}", "%", "derived",
                              f"the closest pair of the {len(names)}; {cond}", SYNTH_SUMMARY,
                              "area_total_cell_um2"))
    for n in names:
        mult, total = m.number(n, MULT_COLUMN), area.get(n)
        if mult is not None and total:
            m.values.append(Value(n, "multiplier_share_pct", f"{100 * mult / total:.1f}", "%",
                                  "derived", "four multipliers in u_dp over the total cell area, "
                                  "at the common clock constraint", SYNTH_SUMMARY,
                                  f"{MULT_COLUMN} / area_total_cell_um2"))
    clocks = {n: m.number(n, "achieved_period_ns") for n in names}
    if all(v is not None for v in clocks.values()):
        lo, hi = min(clocks.values()), max(clocks.values())
        m.values.append(Value(" ".join(names), "achieved_period_spread_pct",
                              f"{100 * (hi / lo - 1):.2f}", "%", "derived",
                              f"(max - min) / min of the post-synthesis achieved periods, "
                              f"{lo:.3f} to {hi:.3f} ns", f"{SYNTH_ACHIEVED}, {SYNTH_ACHIEVED_EXT}",
                              "achieved_period_ns"))


# --------------------------------------------------------------------------
# CSV records next to the figures
# --------------------------------------------------------------------------

INPUT_FIELDS = ("file", "sha256", "describes", "used_for")
VALUE_FIELDS = ("config", "quantity", "value", "unit", "kind", "conditions", "source", "row")


def write_records(m: Measured, outdir: Path) -> list[Path]:
    """overview_inputs.csv (every file read, its SHA-256 and the RTL it
    describes; first row: this revision's RTL digest) and overview_values.csv
    (every number the overview draws)."""
    inputs = outdir / "overview_inputs.csv"
    with open(inputs, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(INPUT_FIELDS)
        w.writerow(("rtl/files.f and the files it lists", m.rtl_digest, CURRENT,
                    "SHA-256 over the sorted 'path sha256' lines: the revision drawn"))
        for i in m.inputs:
            w.writerow((i.path, i.sha256, i.describes, i.used_for))
    values = outdir / "overview_values.csv"
    with open(values, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(VALUE_FIELDS)
        for v in m.values:
            w.writerow((v.config, v.quantity, v.value, v.unit, v.kind, v.conditions, v.source,
                        v.row))
    return [inputs, values]
