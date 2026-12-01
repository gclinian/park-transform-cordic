"""Reading the committed results: file hashes and RTL revisions.

Every file the analysis reads goes through :class:`Sources`, which records
its SHA-256, so that ``results/summary/sources.csv`` lists exactly what a
build read. :func:`check_rtl` compares the RTL revision that each results
directory records with the RTL of the checkout and refuses to continue when
one differs: the joined table must describe one revision.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class RevisionMismatch(RuntimeError):
    """Two results directories, or a results directory and the checkout,
    describe different RTL."""


@dataclass
class Sources:
    """Reads files below ``root`` and records the SHA-256 of each one read."""

    root: Path = ROOT
    read: dict[str, str] = field(default_factory=dict)

    def bytes(self, rel: str) -> bytes:
        data = (self.root / rel).read_bytes()
        self.read[rel] = hashlib.sha256(data).hexdigest()
        return data

    def text(self, rel: str) -> str:
        return self.bytes(rel).decode("utf-8")

    def csv(self, rel: str) -> list[dict[str, str]]:
        return list(csv.DictReader(io.StringIO(self.text(rel))))

    def json(self, rel: str):
        return json.loads(self.text(rel))

    def exists(self, rel: str) -> bool:
        return (self.root / rel).is_file()


def rtl_files(src: Sources) -> list[str]:
    """``rtl/files.f`` and every file it lists, in its order."""
    listed = [line.strip() for line in src.text("rtl/files.f").splitlines()]
    return ["rtl/files.f"] + [f for f in listed if f and not f.startswith(("#", "//"))]


def checkout_rtl(src: Sources) -> dict[str, str]:
    """SHA-256 of the checkout's RTL (read through ``src``, so recorded)."""
    out = {}
    for rel in rtl_files(src):
        src.bytes(rel)
        out[rel] = src.read[rel]
    return out


@dataclass(frozen=True)
class RtlRecord:
    """The RTL hashes one results directory recorded for what it measured."""

    track: str
    record: str          # file (and key) holding the hashes
    used_for: str        # which part of the joined table rests on it
    hashes: dict


def _rtl_keys(d: dict) -> dict[str, str]:
    return {k: v for k, v in d.items() if k.startswith("rtl/")}


def rtl_records(src: Sources) -> list[RtlRecord]:
    """The RTL record of every results directory the joined table reads."""
    out = []

    def add(track, rel, key, used_for, hashes):
        out.append(RtlRecord(track, f"{rel}: {key}", used_for, _rtl_keys(hashes)))

    add("tests", "results/tests/versions_vcs.json", "sources_sha256", "regression outcome",
        src.json("results/tests/versions_vcs.json")["sources_sha256"])
    add("accuracy", "results/accuracy/run_record.json", "sources_sha256", "accuracy columns",
        src.json("results/accuracy/run_record.json")["sources_sha256"])
    add("cycle", "results/cycle/cycle_record.json", "sources_sha256", "cycle columns",
        src.json("results/cycle/cycle_record.json")["sources_sha256"])
    rows = src.csv("results/synth/rtl_sources.csv")
    for campaign in sorted({r["campaign"] for r in rows}):
        add("synth", "results/synth/rtl_sources.csv", f"campaign {campaign}",
            "synthesis columns" if campaign in SYNTH_CAMPAIGNS_USED else "not used here",
            {r["file"]: r["sha256"] for r in rows if r["campaign"] == campaign})
    add("gls", "results/gls/compare_record.json", "measured_rtl_sha256", "gate-level energy and power columns",
        src.json("results/gls/compare_record.json")["measured_rtl_sha256"])
    add("pnr", "results/pnr/raw/ladder/rtl_hashes.json", "campaign ladder", "place-and-route columns",
        src.json("results/pnr/raw/ladder/rtl_hashes.json"))
    add("robot", "results/robot/simulation_record.json", "rtl_sha256", "robot columns",
        src.json("results/robot/simulation_record.json")["rtl_sha256"])
    return out


SYNTH_CAMPAIGNS_USED = ("common", "sweep", "extension", "hold", "inputs")


def compare_rtl(record: RtlRecord, current: dict[str, str]) -> tuple[list[str], list[str]]:
    """(files that differ, files the record lacks). ``rtl/files.f`` may be
    absent from a record (several tracks hash only the source files); every
    listed source file must be present."""
    differ = sorted(k for k, v in record.hashes.items() if current.get(k) != v)
    missing = sorted(k for k in current if k != "rtl/files.f" and k not in record.hashes)
    return differ, missing


def check_rtl(src: Sources) -> list[dict[str, str]]:
    """One row per RTL record; raises :class:`RevisionMismatch` when a record
    the table uses differs from the checkout (and therefore from the others)."""
    current = checkout_rtl(src)
    rows, bad = [], []
    for rec in rtl_records(src):
        differ, missing = compare_rtl(rec, current)
        equal = not differ and not missing
        rows.append({"track": rec.track, "record": rec.record, "used_for": rec.used_for,
                     "files_compared": str(len(rec.hashes)),
                     "equals_checkout": "yes" if equal else "no",
                     "files_differing": " ".join(differ), "files_missing": " ".join(missing)})
        if not equal and rec.used_for != "not used here":
            bad.append(f"{rec.record} ({rec.used_for}): differing {differ or 'none'}, missing {missing or 'none'}")
    if bad:
        raise RevisionMismatch(
            "results describe different RTL revisions; rerun the tracks named before joining:\n  "
            + "\n  ".join(bad))
    return rows


# Hashes that one track recorded for another track's files. A mismatch does
# not change a value in the joined table (every track measured the same RTL,
# check_rtl), but it means that track's own report was built from older
# files; the summary lists these instead of failing.
CROSS_TRACK_RECORDS = (
    ("accuracy", "results/accuracy/synth_inputs.json", ("files_sha256",), "results/synth/"),
    ("cycle", "results/cycle/workload_record.json", ("inputs_sha256",), ""),
    ("gls", "results/gls/compare_record.json", ("inputs_sha256",), ""),
    ("robot", "results/robot/metrics.json", ("synthesis_inputs", "files_sha256"), ""),
)


def cross_track_inputs(src: Sources) -> list[dict[str, str]]:
    """Every recorded hash of another results directory's file, against the
    file as it is now."""
    rows = []
    for track, rel, keys, prefix in CROSS_TRACK_RECORDS:
        d = src.json(rel)
        for k in keys:
            d = d[k]
        for name, recorded in sorted(d.items()):
            path = prefix + name
            if path.startswith(f"results/{track}/") or not path.startswith("results/"):
                continue
            current = hashlib.sha256((src.root / path).read_bytes()).hexdigest() if src.exists(path) else ""
            rows.append({"consumer": track, "record": rel, "file": path, "recorded_sha256": recorded,
                         "current_sha256": current, "equal": "yes" if current == recorded else "no"})
    gls_power = src.json("results/gls/power_record.json")
    for config, entry in sorted(gls_power["configs"].items()):
        sl = entry.get("robot_slice") or {}
        if "trace_sha256" in sl and sl.get("trace"):
            path = sl["trace"]
            current = hashlib.sha256((src.root / path).read_bytes()).hexdigest() if src.exists(path) else ""
            rows.append({"consumer": "gls", "record": f"results/gls/power_record.json: configs.{config}.robot_slice",
                         "file": path, "recorded_sha256": sl["trace_sha256"], "current_sha256": current,
                         "equal": "yes" if current == sl["trace_sha256"] else "no"})
    return rows
