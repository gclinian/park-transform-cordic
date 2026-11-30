"""UNROLL and HOLD_COEF change no value: their RTL outputs against the reference build.

docs/DESIGN.md 9.1 says that the number of micro-rotations per clock
(``UNROLL``) changes only the schedule, and section 3.5 that ``HOLD_COEF``
(whether the register after a folded core's rotation loads only with a
result) changes no output value and no cycle.  This module states that as a
measurement on the RTL: a *variant* (a manifest row with UNROLL > 1, or a
folded core built with ``HOLD_COEF = 0``) runs every stimulus set of its
*reference* (the same family and precision at UNROLL = 1, HOLD_COEF = 1), and
the two output sequences are compared code for code.  The variant's own run
is also checked against the integer model by the scoreboard, like every run.

No error rows are made for variants: their outputs are their reference's.
"""
from __future__ import annotations

import dataclasses
import hashlib
from dataclasses import dataclass, field

import numpy as np

from parkfx import Config

from experiments.accuracy_metrics import SetResult

UNROLL, HOLD_COEF = "UNROLL", "HOLD_COEF"
# Folded cores (the only ones HOLD_COEF acts on) compared at HOLD_COEF = 0.
HOLD_COEF_VARIANTS = ("fold14", "rfold14")
OUTPUT_ENCODING = "SHA-256 of the RTL output codes as little-endian int32, all u then all v"

SCHEDULE_COLUMNS = [
    "variant", "config", "arch", "role", "parameter", "value", "reference", "reference_value",
    "stimulus_set", "transactions", "outputs_compared", "outputs_differing", "identical",
    "variant_outputs_sha256", "reference_outputs_sha256", "rtl_vs_oracle_mismatches",
    "latency_errors", "latency_observed", "latency_contract", "accept_interval_observed",
    "ii_contract"]


@dataclass(frozen=True)
class Variant:
    """One schedule variant and the build it is compared with."""
    label: str                    # results key and table name: "fold14u2", "fold14 HOLD_COEF=0"
    cfg: Config                   # the configuration simulated
    role: str
    reference: Config             # UNROLL = 1 and HOLD_COEF = 1, same family and precision
    parameter: str                # UNROLL or HOLD_COEF
    value: int
    reference_value: int
    extra_defines: dict = field(default_factory=dict)   # testbench macros beyond cfg.defines


def unroll_reference(cfg: Config) -> Config:
    return dataclasses.replace(cfg, unroll=1)


def schedule_variants(entries: list[tuple[Config, str]], selected: set[str]) -> list[Variant]:
    """The manifest's UNROLL > 1 rows, then the HOLD_COEF = 0 builds of
    ``HOLD_COEF_VARIANTS``, each only when its reference is among ``selected``."""
    out = [Variant(cfg.name, cfg, role, unroll_reference(cfg), UNROLL, cfg.unroll, 1)
           for cfg, role in entries if cfg.unroll > 1 and unroll_reference(cfg).name in selected]
    roles = dict((cfg.name, role) for cfg, role in entries)
    out += [Variant(f"{name} {HOLD_COEF}=0", Config.from_name(name), roles.get(name, "explicit"),
                    Config.from_name(name), HOLD_COEF, 0, 1, {HOLD_COEF: 0})
            for name in HOLD_COEF_VARIANTS if name in selected]
    return out


def outputs_sha256(u: np.ndarray, v: np.ndarray) -> str:
    """See ``OUTPUT_ENCODING``."""
    return hashlib.sha256(np.concatenate([u, v]).astype("<i4").tobytes()).hexdigest()


def equivalence_row(variant: Variant, result: SetResult, reference: SetResult) -> dict:
    """One stimulus set of a variant against the same set on its reference."""
    same_inputs = all(np.array_equal(getattr(result.stimulus, f), getattr(reference.stimulus, f))
                      for f in ("mode", "theta", "x", "y"))
    if not same_inputs:
        raise ValueError(f"{variant.label}: set {result.stimulus.name} differs from the reference's")
    differing = int(np.sum(result.u != reference.u) + np.sum(result.v != reference.v))
    return {"variant": variant.label, "config": variant.cfg.name, "arch": variant.cfg.arch,
            "role": variant.role, "parameter": variant.parameter, "value": variant.value,
            "reference": variant.reference.name, "reference_value": variant.reference_value,
            "stimulus_set": result.stimulus.name, "transactions": len(result.stimulus),
            "outputs_compared": 2 * len(result.stimulus), "outputs_differing": differing,
            "identical": "yes" if differing == 0 else "no",
            "variant_outputs_sha256": outputs_sha256(result.u, result.v),
            "reference_outputs_sha256": outputs_sha256(reference.u, reference.v),
            "rtl_vs_oracle_mismatches": result.mismatches, "latency_errors": result.latency_errors,
            "latency_observed": " ".join(map(str, result.latencies)),
            "latency_contract": variant.cfg.latency,
            "accept_interval_observed": " ".join(map(str, result.intervals)),
            "ii_contract": variant.cfg.ii}


def identical_variants(rows: list[dict]) -> dict[str, str]:
    """variant -> reference, for every variant whose every set is identical to its
    reference's and whose runs matched the integer model with no latency error."""
    verdict: dict[str, bool] = {}
    reference: dict[str, str] = {}
    for r in rows:
        ok = (r["identical"] == "yes" and str(r["rtl_vs_oracle_mismatches"]) == "0"
              and str(r["latency_errors"]) == "0")
        verdict[r["variant"]] = verdict.get(r["variant"], True) and ok
        reference[r["variant"]] = r["reference"]
    return {k: reference[k] for k, ok in verdict.items() if ok}
