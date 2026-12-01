"""Error metrics of RTL outputs against the float64 oracle.

The measured quantity is ``rtl_code / 2**F - park_float(mode, theta, x, y)``
for both output components of every transaction: the RTL output against a
float64 rotation of the exactly decoded input codes.  Rows are plain dicts
with formatted strings, ready for CSV.

The worst-case input is the first transaction, in stimulus order, whose error
is within a relative ``TIE_TOLERANCE`` of the peak.  Inputs related by the
quadrant symmetry of the engines reach the same error exactly, and float64
noise alone must not pick among them, so the number of tied components is
reported with it.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import numpy as np

from parkfx import Config, park_float_vec, park_int_vec
from parkfx.fixed import F, PHASE_CODES

from experiments.accuracy_bounds import E_OUT, Bounds
from experiments.accuracy_stimulus import (CODE_MAX, CODE_MIN, Stimulus, joined, stimulus_sha256,
                                           union_sha256)

SCALE = float(1 << F)
TIE_TOLERANCE = 1e-12        # relative; float64 evaluation noise is about 1e-16


@dataclass(frozen=True)
class SetResult:
    """RTL outputs of one stimulus set on one configuration, with its scoreboard counts."""
    cfg: Config
    role: str
    stimulus: Stimulus
    u: np.ndarray                 # RTL output codes, in stimulus order
    v: np.ndarray
    mismatches: int               # outputs differing from the integer oracle
    latency_errors: int           # transactions whose latency differs from cfg.latency
    latencies: tuple[int, ...]    # distinct observed latencies
    intervals: tuple[int, ...]    # distinct accept intervals (a request on every cycle)
    parts: tuple[tuple[str, int], ...] = ()   # (set name, transactions) of a union of sets
    parts_sha256: tuple[str, ...] = ()        # stimulus_sha256 of each part of a union


def concatenate(name: str, parts: list[SetResult]) -> SetResult:
    """Several sets of one configuration as one (the ``combined`` row)."""
    first = parts[0]
    stim = joined(name, [p.stimulus for p in parts])
    return SetResult(first.cfg, first.role, stim,
                     np.concatenate([p.u for p in parts]), np.concatenate([p.v for p in parts]),
                     sum(p.mismatches for p in parts), sum(p.latency_errors for p in parts),
                     tuple(sorted(set().union(*(p.latencies for p in parts)))),
                     tuple(sorted(set().union(*(p.intervals for p in parts)))),
                     tuple((p.stimulus.name, len(p.stimulus)) for p in parts),
                     tuple(stimulus_sha256(p.stimulus) for p in parts))


def set_of(result: SetResult, index: int) -> str:
    """The stimulus set that transaction ``index`` of ``result`` came from."""
    for name, size in result.parts:
        if index < size:
            return name
        index -= size
    return result.stimulus.name


def float_outputs(stim: Stimulus) -> tuple[np.ndarray, np.ndarray]:
    return park_float_vec(stim.mode, stim.theta, stim.x, stim.y)


def component_errors(result: SetResult) -> tuple[np.ndarray, np.ndarray]:
    """Signed errors (p.u.) of u and v: RTL output minus float64 oracle."""
    fu, fv = float_outputs(result.stimulus)
    return result.u / SCALE - fu, result.v / SCALE - fv


def clip_flags(result: SetResult) -> tuple[np.ndarray, np.ndarray]:
    """Saturation flags of the integer oracle (the RTL matched it bit for bit)."""
    s = result.stimulus
    return park_int_vec(result.cfg, s.mode, s.theta, s.x, s.y)[2:]


def peak_and_rmse(eu: np.ndarray, ev: np.ndarray) -> tuple[float, float]:
    both = np.concatenate([eu, ev])
    return float(np.max(np.abs(both))), float(np.sqrt(np.mean(both * both)))


def worst_case(eu: np.ndarray, ev: np.ndarray) -> tuple[int, str, int]:
    """Index and component (``u``/``v``) of the first transaction whose |error| is
    within ``TIE_TOLERANCE`` of the peak, and the number of components that are."""
    au, av = np.abs(eu), np.abs(ev)
    floor = max(float(np.max(au)), float(np.max(av))) * (1 - TIE_TOLERANCE)
    i = int(np.argmax(np.maximum(au, av) >= floor))
    ties = int(np.sum(au >= floor) + np.sum(av >= floor))
    return i, ("u" if au[i] >= floor else "v"), ties


def e(value: float) -> str:
    """An error value for a CSV: 13 significant digits, enough to compare a
    measurement with a bound to 1e-12 after reading it back."""
    return f"{value:.12e}"


def degrees(theta: int) -> str:
    return f"{theta * 360 / PHASE_CODES:.6f}"


def precision(cfg: Config) -> int:
    """The number in the configuration name: ROM intervals for the LUT, N for a CORDIC."""
    return 1 << cfg.lut_bits if cfg.family == "lut" else cfg.n_iter


def has_effect(cfg: Config, define: str) -> bool:
    """False for a precision define the architecture ignores: changing it (by one
    step, within its valid range) leaves the configuration name unchanged."""
    field = define.lower()
    if field == "arch" or not hasattr(cfg, field):
        return True
    for step in (1, -1):
        try:
            variant = dataclasses.replace(cfg, **{field: getattr(cfg, field) + step})
        except ValueError:
            continue
        return variant.name != cfg.name
    return True


# The compile defines the tables record; the track measures UNROLL = 1 rows only
# (experiments.accuracy.unsupported_reason).
TABLE_DEFINES = ("ARCH", "LUT_BITS", "N_ITER")


def config_fields(cfg: Config, role: str) -> dict:
    """Name, family, role and the compile defines; a define without effect is blank
    (``run_record.json`` keeps the full set passed to the compiler)."""
    defines = {k: (cfg.defines[k] if has_effect(cfg, k) else "") for k in TABLE_DEFINES}
    return {"config": cfg.name, "arch": cfg.arch, "role": role, **defines}


def scoreboard_fields(result: SetResult) -> dict:
    return {"rtl_vs_oracle_mismatches": result.mismatches,
            "latency_errors": result.latency_errors,
            "latency_observed": " ".join(map(str, result.latencies)),
            "latency_contract": result.cfg.latency,
            "accept_interval_observed": " ".join(map(str, result.intervals)),
            "ii_contract": result.cfg.ii}


def error_row(result: SetResult, target: float) -> dict:
    """One row of the main table (vectors of norm <= 1).  RMSE describes one input
    distribution, so a union of sets (``result.parts``) gets none."""
    eu, ev = component_errors(result)
    peak, rmse = peak_and_rmse(eu, ev)
    i, comp, ties = worst_case(eu, ev)
    s = result.stimulus
    fu, fv = float_outputs(s)
    sat_u, sat_v = clip_flags(result)
    return {
        **config_fields(result.cfg, result.role), "stimulus_set": s.name,
        "transactions": len(s), "components": 2 * len(s),
        **scoreboard_fields(result),
        "max_input_norm_pu": f"{np.max(s.norm_pu()):.6f}",
        "clipped_components": int(np.sum(sat_u) + np.sum(sat_v)),
        "peak_abs_err_pu": e(peak), "peak_abs_err_lsb": f"{peak * SCALE:.3f}",
        "rmse_pu": "" if result.parts else e(rmse), "target_pu": f"{target:g}",
        "meets_target": "pass" if peak <= target else "fail",
        "worst_stimulus_set": set_of(result, i),
        "worst_mode": int(s.mode[i]), "worst_theta_code": int(s.theta[i]),
        "worst_theta_deg": degrees(int(s.theta[i])),
        "worst_x_code": int(s.x[i]), "worst_y_code": int(s.y[i]), "worst_component": comp,
        "worst_ties": ties,
        "worst_rtl_u_code": int(result.u[i]), "worst_rtl_v_code": int(result.v[i]),
        "worst_float_u_pu": f"{fu[i]:.10f}", "worst_float_v_pu": f"{fv[i]:.10f}",
        "worst_err_pu": e(float((eu if comp == "u" else ev)[i])),
        "stimulus_sha256": (union_sha256(result.parts_sha256) if result.parts
                            else stimulus_sha256(s)),
    }


def required_clips(values_pu: np.ndarray) -> np.ndarray:
    """True where the exact output, rounded half away from zero like the datapath,
    does not fit the output word."""
    scaled = np.asarray(values_pu) * SCALE
    code = np.copysign(np.floor(np.abs(scaled) + 0.5), scaled)
    return (code < CODE_MIN) | (code > CODE_MAX)


def ideal_saturation(values_pu: np.ndarray) -> np.ndarray:
    """The exact value clamped to the output range [-2, 2 - 2**-F]."""
    return np.clip(values_pu, CODE_MIN / SCALE, CODE_MAX / SCALE)


def _max_or_blank(values: np.ndarray) -> str:
    return e(float(np.max(values))) if values.size else ""


def saturation_row(result: SetResult, bounds: Bounds | None) -> dict:
    """Clipping and error of the directed norm > 1 set, reported apart from the main table."""
    s = result.stimulus
    fu, fv = float_outputs(s)
    exact = np.concatenate([fu, fv])
    rtl = np.concatenate([result.u, result.v]) / SCALE
    clipped = np.concatenate(clip_flags(result))
    required = required_clips(exact)
    error = np.abs(rtl - exact)
    norm = np.tile(s.norm_pu(), 2)
    over_ub = ""
    if bounds is not None:
        scaled_ub = norm * bounds.coefficient_ub + E_OUT
        over_ub = int(np.sum(~clipped & (error > scaled_ub)))
    return {
        **config_fields(result.cfg, result.role), "stimulus_set": s.name,
        "transactions": len(s), "components": 2 * len(s),
        **scoreboard_fields(result),
        "min_input_norm_pu": f"{np.min(s.norm_pu()):.6f}",
        "max_input_norm_pu": f"{np.max(s.norm_pu()):.6f}",
        "clipped_components": int(np.sum(clipped)),
        "clipped_and_required": int(np.sum(clipped & required)),
        "clipped_not_required": int(np.sum(clipped & ~required)),
        "required_not_clipped": int(np.sum(~clipped & required)),
        "peak_clip_depth_pu": _max_or_blank(error[clipped]),
        "peak_abs_err_unclipped_pu": _max_or_blank(error[~clipped]),
        "unclipped_over_norm_scaled_ub": over_ub,
        "peak_abs_err_vs_ideal_saturation_pu": e(float(np.max(np.abs(rtl - ideal_saturation(exact))))),
    }

