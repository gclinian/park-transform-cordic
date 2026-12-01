"""The synthesis results the cost join reads, with their provenance.

``results/synth`` belongs to the synthesis track and is regenerated there;
the report step of this track reads whatever it holds when it runs, never a
copied number.  Every file it reads is recorded with its SHA-256, and every
synthesis campaign it takes areas from is checked against two RTL revisions:

* the **measured RTL**: the SHA-256 of every RTL source that the accuracy
  run simulated (``run_record.json``, ``sources_sha256``);
* the **checkout**: the RTL files of ``rtl/files.f`` as they are now.

A campaign's RTL is the per-file SHA-256 list of ``rtl_sources.csv`` (the
file list ``rtl/files.f`` itself is left out of the comparison: it only names
the files).  Areas are used only from a campaign whose RTL equals the
measured RTL; a campaign of another revision is named, with the files that
differ, and its areas are left out, so that one comparison never mixes RTL
revisions.

Cost rows come from two campaigns at one clock period: ``common`` (every
UNROLL = 1 configuration at the common period of ``campaigns.csv``) and
``extension`` (the section 9.4 rows over a ladder of periods, from which the
run at that same period is taken).  Both use the same script, library and
constraints.  Ablation runs are not cost points of a configuration and are
skipped: ``HOLD_COEF`` = 0 (``hold_coef`` 0, ``variant`` hold0) and the
unconstrained input paths (``constrain_inputs`` 0, ``variant`` inputs0).

A configuration run at the common period in both campaigns (the rotators,
which the extension ladder also passes through) takes the run of the
measured RTL from ``common`` first, then from ``extension``; the other run is
recorded in ``repeated_runs`` with whether the two give the same total area,
flip-flops, worst slack and timing verdict.  A configuration that a cost
campaign synthesised only at other periods (an UNROLL row whose ladder stops
above the common period) is recorded in ``other_periods``, so that the cost
table can say it was not run at the common clock rather than not synthesised.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from experiments.accuracy_files import read_csv

SYNTH_FILES = ("synth_summary.csv", "campaigns.csv", "rtl_sources.csv")
COMMON = "common"
COST_CAMPAIGNS = (COMMON, "extension")
FILE_LIST = "rtl/files.f"
MEASURED = "measured RTL"
# Fields two runs of one configuration at one period must share to count as the same result.
REPEAT_FIELDS = ("area_total_cell_um2", "ff_count", "worst_slack_ns", "met")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rtl_only(hashes: dict[str, str]) -> dict[str, str]:
    """The RTL sources of a path -> SHA-256 map (``rtl/...``), without the file list."""
    return {k: v for k, v in hashes.items() if k.startswith("rtl/") and k != FILE_LIST}


def compare_rtl(reference: dict[str, str], other: dict[str, str]) -> list[str]:
    """Files whose SHA-256 differs, or that only one side has, sorted; [] when equal."""
    return sorted(k for k in reference.keys() | other.keys() if reference.get(k) != other.get(k))


@dataclass
class SynthInputs:
    """What the cost join reads from ``results/synth``."""
    directory: str                       # as given, for the record
    files: dict[str, str] = field(default_factory=dict)   # file name -> SHA-256 or "missing"
    period: str = ""                     # common clock period (ns, as written)
    campaigns: dict[str, dict] = field(default_factory=dict)  # campaign -> RTL check
    rows: dict[str, dict] = field(default_factory=dict)       # config -> usable row
    stale: dict[str, dict] = field(default_factory=dict)      # config -> row of another revision
    repeats: dict[str, dict] = field(default_factory=dict)    # config -> the run not used
    other_periods: dict[str, list[str]] = field(default_factory=dict)  # config -> periods (ns)

    def status(self, campaign: str) -> str:
        """``measured RTL``, or why the campaign's areas are not used."""
        check = self.campaigns.get(campaign)
        if check is None:
            return f"no campaign {campaign}"
        if check["rtl_matches_measured"] == "yes":
            return MEASURED
        if check["rtl_matches_measured"] == "unknown":
            return "RTL of the campaign not recorded"
        return f"other RTL revision ({len(check['files_differing_from_measured'])} files differ)"

    def record(self) -> dict:
        """The provenance written next to the cost tables (``synth_inputs.json``)."""
        return {"directory": self.directory, "files_sha256": self.files,
                "common_period_ns": self.period, "campaigns": self.campaigns,
                "rows_used": {k: self.rows[k]["campaign"] for k in sorted(self.rows)},
                "rows_of_other_revisions": sorted(self.stale),
                "repeated_runs": {k: self.repeats[k] for k in sorted(self.repeats)},
                "only_at_other_periods": {k: self.other_periods[k]
                                          for k in sorted(self.other_periods)}}


def campaign_rtl(rows: list[dict]) -> dict[str, dict[str, str]]:
    """campaign -> RTL file -> SHA-256, from the rows of ``rtl_sources.csv``."""
    out: dict[str, dict[str, str]] = {}
    for r in rows:
        out.setdefault(r["campaign"], {})[r["file"]] = r["sha256"]
    return {name: rtl_only(files) for name, files in out.items()}


def is_default_hold(row: dict) -> bool:
    """True unless the row is a HOLD_COEF = 0 ablation run (blank: not applicable or
    a summary written before the column existed)."""
    return row.get("hold_coef", "") in ("", "1")


def is_ablation(row: dict) -> bool:
    """True for an ablation run (HOLD_COEF = 0, unconstrained inputs, or any named
    variant); blank columns are summaries written before the column existed."""
    return (not is_default_hold(row) or row.get("variant", "") != ""
            or row.get("constrain_inputs", "") == "0")


def same_result(a: dict, b: dict) -> str:
    """``yes`` when two runs agree in every field of ``REPEAT_FIELDS``."""
    return "yes" if all(a.get(k) == b.get(k) for k in REPEAT_FIELDS) else "no"


def read_synth(synth_dir: Path, measured_rtl: dict[str, str], checkout_rtl: dict[str, str],
               label: str = "results/synth") -> SynthInputs:
    """Read ``synth_dir`` and check each cost campaign's RTL against ``measured_rtl``
    and ``checkout_rtl`` (path -> SHA-256 maps); ``label`` names the directory in
    the record (never an absolute path)."""
    out = SynthInputs(directory=label)
    for name in SYNTH_FILES:
        path = synth_dir / name
        out.files[name] = sha256_file(path) if path.is_file() else "missing"
    if out.files["synth_summary.csv"] == "missing" or out.files["campaigns.csv"] == "missing":
        return out
    campaigns = {r["campaign"]: r for r in read_csv(synth_dir / "campaigns.csv")}
    out.period = campaigns.get(COMMON, {}).get("common_period_ns", "")
    rtl = (campaign_rtl(read_csv(synth_dir / "rtl_sources.csv"))
           if out.files["rtl_sources.csv"] != "missing" else {})
    measured, checkout = rtl_only(measured_rtl), rtl_only(checkout_rtl)
    for name in COST_CAMPAIGNS:
        if name not in campaigns:
            continue
        files = rtl.get(name)
        if files is None:
            out.campaigns[name] = {"rtl_matches_measured": "unknown", "rtl_matches_checkout": "unknown",
                                   "files_differing_from_measured": [],
                                   "files_differing_from_checkout": []}
            continue
        vs_measured, vs_checkout = compare_rtl(measured, files), compare_rtl(checkout, files)
        out.campaigns[name] = {"rtl_matches_measured": "no" if vs_measured else "yes",
                               "rtl_matches_checkout": "no" if vs_checkout else "yes",
                               "files_differing_from_measured": vs_measured,
                               "files_differing_from_checkout": vs_checkout}
    if not out.period:
        return out
    runs: dict[str, dict[str, dict]] = {}       # config -> campaign -> run at the period
    elsewhere: dict[str, set[str]] = {}         # config -> periods of the cost campaigns
    for r in read_csv(synth_dir / "synth_summary.csv"):
        if r["campaign"] not in out.campaigns or is_ablation(r):
            continue
        if r["period_constraint_ns"] != out.period:
            elsewhere.setdefault(r["config"], set()).add(r["period_constraint_ns"])
            continue
        if r["campaign"] in runs.setdefault(r["config"], {}):
            raise ValueError(f"{synth_dir}: two runs of {r['config']} at {out.period} ns "
                             f"in campaign {r['campaign']}")
        runs[r["config"]][r["campaign"]] = r
    for config, by_campaign in runs.items():
        chosen, *others = sorted(by_campaign.values(), key=lambda r: (
            out.status(r["campaign"]) != MEASURED, COST_CAMPAIGNS.index(r["campaign"])))
        (out.rows if out.status(chosen["campaign"]) == MEASURED else out.stale)[config] = chosen
        for other in others:
            out.repeats[config] = {"used": chosen["campaign"], "not_used": other["campaign"],
                                   "same_result": same_result(chosen, other)}
    out.other_periods = {k: sorted(v, key=float) for k, v in elsewhere.items() if k not in runs}
    return out
