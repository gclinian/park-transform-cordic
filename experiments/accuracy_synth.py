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
baseline configuration at the common period of ``campaigns.csv``) and
``extension`` (the section 9.4 rows over a ladder of periods, from which the
run at that same period is taken).  Both use the same script, library and
constraints; ``HOLD_COEF`` ablation runs (``hold_coef`` 0) are not cost
points of a configuration and are skipped.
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
                "rows_used": sorted(self.rows), "rows_of_other_revisions": sorted(self.stale)}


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
    for r in read_csv(synth_dir / "synth_summary.csv"):
        if (r["campaign"] not in out.campaigns or r["period_constraint_ns"] != out.period
                or not is_default_hold(r)):
            continue
        target = out.rows if out.status(r["campaign"]) == MEASURED else out.stale
        if r["config"] in out.rows or r["config"] in out.stale:
            raise ValueError(f"{synth_dir}: two runs of {r['config']} at {out.period} ns")
        target[r["config"]] = r
    return out
