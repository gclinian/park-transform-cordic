"""Which error source dominates: a three-term split of the measured error.

For every transaction the measured error RTL - F (F: float64 oracle at the
exact phase) is split exactly into

    phase    P_eff  - F       rotation by the engine's effective angle instead of theta
                              (LUT: phase truncated to the ROM grid; CORDIC and rotator:
                              the angle sum d_i atan(2**-i) the micro-rotations actually
                              turn)
    word     P_coef - P_eff   the finite word at that angle (LUT: ROM word rounding;
                              CORDIC: shift truncation, gain/X0 rounding and rounding to
                              Q2.16; rotator: gain/X0 rounding, rounding of the scaled
                              inputs and shift truncation, all at 22 fractional bits)
    output   RTL    - P_coef  rounding once to Q2.14 (the exact product sum, or the
                              rotator's Q3.22 result)

where P_eff and P_coef are float64 rotations of the exact input with
(cos, sin) of the effective angle and with the engine's integer coefficients
(``parkfx.trig_int_vec``) respectively.  A rotator has no coefficients: its
P_coef is the word x_N, y_N that the post stage rounds
(``parkfx.rotator.rot_final_vec``), and its effective angle depends on the
mode, because forward mode turns by -theta.  The three terms add up to the
measured error by construction (each is a difference of consecutive
references), so the split is a definition, not a check.  The phase and word
terms are computed from the design (the integer model and constants); the
output term is the measured RTL output minus a computed value.  An engine
without an effective-angle model gets no phase term; its word term then holds
the whole coefficient error.
"""
from __future__ import annotations

import math

import numpy as np

from parkfx import Config, trig_int_vec
from parkfx.fixed import CF, PHASE_CODES, RF
from parkfx.rotator import rot_final_vec

from experiments.accuracy_bounds import (E_OUT, QUADRANT_BITS, cordic_rotation, engine_of,
                                         rotator_effective_angle)
from experiments.accuracy_metrics import SCALE, e, float_outputs, worst_case
from experiments.accuracy_stimulus import Stimulus

TERMS = ("phase", "word", "output")
TERM_LABELS = {
    "lut": {"phase": "phase truncation to the ROM grid", "word": "ROM word rounding (Q2.16)",
            "output": "output rounding (Q2.14)"},
    "cordic": {"phase": "residual angle", "word": "internal word length (shift truncation, "
               "gain and X0 rounding, rounding to Q2.16)", "output": "output rounding (Q2.14)"},
    "rotator": {"phase": "residual angle", "word": "word arithmetic at 22 fractional bits "
                "(gain and X0 rounding, input scaling rounding, shift truncation)",
                "output": "output rounding (Q2.14)"},
}
GENERIC_LABELS = {"phase": "phase", "word": "coefficient word", "output": "output rounding (Q2.14)"}
DOMINANCE = 2.0          # a term dominates when its peak is >= 2x every other term's
# Per-term columns of a decomposition row, each prefixed with the term name.
TERM_COLUMNS = ("term_peak_pu", "term_rms_pu", "peak_over_measured_peak", "term_at_worst_pu",
                "share_at_worst")


def term_labels(cfg: Config) -> dict[str, str]:
    return TERM_LABELS.get(engine_of(cfg), GENERIC_LABELS)


def effective_angle(cfg: Config, theta: np.ndarray) -> np.ndarray | None:
    """The angle (rad) whose exact cosine and sine the engine approximates."""
    engine = engine_of(cfg)
    if engine == "lut":
        dropped = QUADRANT_BITS - cfg.lut_bits
        return ((theta >> dropped) << dropped) * 2 * math.pi / PHASE_CODES
    if engine == "cordic":
        quadrant = theta >> QUADRANT_BITS
        residual = theta & ((1 << QUADRANT_BITS) - 1)
        return quadrant * (math.pi / 2) + cordic_rotation(residual, cfg.n_iter)
    return None


def rotate(mode: np.ndarray, x: np.ndarray, y: np.ndarray, c: np.ndarray,
           s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Park (mode 0) or inverse Park (mode 1) of the decoded input with a given (cos, sin)."""
    xf, yf = x / SCALE, y / SCALE
    forward = mode == 0
    return (np.where(forward, xf * c + yf * s, xf * c - yf * s),
            np.where(forward, yf * c - xf * s, xf * s + yf * c))


def decompose(cfg: Config, s: Stimulus, u: np.ndarray,
              v: np.ndarray) -> dict[str, np.ndarray | None]:
    """Signed per-component terms (u then v) of RTL outputs ``u, v`` and their
    sum ``total`` = RTL - F."""
    exact = np.concatenate(float_outputs(s))
    rtl = np.concatenate([u, v]) / SCALE
    if not cfg.has_datapath:
        return decompose_rotator(cfg, s, exact, rtl)
    c, sn = trig_int_vec(cfg, s.theta)
    coef = np.concatenate(rotate(s.mode, s.x, s.y, c / (1 << CF), sn / (1 << CF)))
    angle = effective_angle(cfg, s.theta)
    terms: dict[str, np.ndarray | None] = {"total": rtl - exact, "output": rtl - coef}
    if angle is None:
        terms.update(phase=None, word=coef - exact)
    else:
        eff = np.concatenate(rotate(s.mode, s.x, s.y, np.cos(angle), np.sin(angle)))
        terms.update(phase=eff - exact, word=coef - eff)
    return terms


def rotator_park_angle(cfg: Config, s: Stimulus) -> np.ndarray:
    """The angle a whose Park map ``rotate(mode, ., ., cos a, sin a)`` turns the
    vector as the rotator does: phi_eff in inverse mode, -phi_eff in forward mode."""
    turn = {mode: rotator_effective_angle(s.theta, mode, cfg.n_iter) for mode in (0, 1)}
    return np.where(s.mode == 1, turn[1], -turn[0])


def decompose_rotator(cfg: Config, s: Stimulus, exact: np.ndarray,
                      rtl: np.ndarray) -> dict[str, np.ndarray | None]:
    """:func:`decompose` for a rotator core: P_coef is its Q3.22 result before the
    final rounding, P_eff the exact rotation by its effective angle."""
    x_n, y_n = rot_final_vec(s.mode, s.theta, s.x, s.y, cfg.n_iter)
    word = np.concatenate([x_n, y_n]) / (1 << RF)
    angle = rotator_park_angle(cfg, s)
    eff = np.concatenate(rotate(s.mode, s.x, s.y, np.cos(angle), np.sin(angle)))
    return {"total": rtl - exact, "output": rtl - word, "phase": eff - exact, "word": word - eff}


def dominance(peaks: dict[str, float]) -> list[str]:
    """Terms ranked by peak; more than one when the leaders are comparable.

    A term dominates when its peak is at least ``DOMINANCE`` times every other
    term's; otherwise every term within that factor of the largest is listed.
    """
    ranked = sorted(peaks, key=peaks.get, reverse=True)
    return [t for t in ranked if peaks[t] * DOMINANCE > peaks[ranked[0]]]


def term_peaks(terms: dict[str, np.ndarray | None]) -> dict[str, float]:
    """Largest |term| over the set, for every term the engine has."""
    return {t: float(np.max(np.abs(terms[t]))) for t in TERMS if terms[t] is not None}


def decomposition_row(cfg: Config, role: str, s: Stimulus, u: np.ndarray,
                      v: np.ndarray) -> dict:
    """Two views of the three terms, with every term column present (blank when the
    engine has no such term):

    * over the whole set: each term's own peak and RMS, and that peak divided by the
      measured peak (``*_peak_over_measured_peak``; the peaks fall on different
      inputs, so these ratios need not add up to 1);
    * at the worst-case input (``worst_case``): the signed terms, which add up to the
      measured error there, and their shares of it.
    """
    terms = decompose(cfg, s, u, v)
    total = terms["total"]
    peaks = term_peaks(terms)
    measured_peak = float(np.max(np.abs(total)))
    eu, ev = np.split(total, 2)
    i, comp, _ = worst_case(eu, ev)
    k = i if comp == "u" else i + len(eu)
    leaders = dominance(peaks)
    labels = term_labels(cfg)
    row = {"config": cfg.name, "arch": cfg.arch, "role": role,
           "engine": engine_of(cfg) or "", "stimulus_set": s.name,
           "measured_peak_pu": e(measured_peak),
           "measured_rms_pu": e(float(np.sqrt(np.mean(total ** 2)))),
           "half_output_lsb_pu": e(E_OUT), "dominant_term": " ~ ".join(leaders),
           "dominant_term_label": " ~ ".join(labels[t] for t in leaders),
           "worst_mode": int(s.mode[i]), "worst_theta_code": int(s.theta[i]),
           "worst_x_code": int(s.x[i]), "worst_y_code": int(s.y[i]), "worst_component": comp,
           "worst_err_pu": e(float(total[k]))}
    for t in TERMS:
        a = terms[t]
        if a is None:
            row.update({f"{t}_{column}": "" for column in TERM_COLUMNS})
            continue
        row.update({f"{t}_term_peak_pu": e(peaks[t]),
                    f"{t}_term_rms_pu": e(float(np.sqrt(np.mean(a * a)))),
                    f"{t}_peak_over_measured_peak": f"{peaks[t] / measured_peak:.3f}",
                    f"{t}_term_at_worst_pu": e(float(a[k])),
                    f"{t}_share_at_worst": f"{float(a[k]) / float(total[k]):.3f}"})
    return row


def per_phase_peak(cfg: Config, s: Stimulus, u: np.ndarray, v: np.ndarray,
                   per_phase: int) -> dict[str, np.ndarray | None]:
    """Largest |term| over the ``per_phase`` consecutive transactions of each phase code."""
    out: dict[str, np.ndarray | None] = {}
    for name, a in decompose(cfg, s, u, v).items():
        if a is None:
            out[name] = None
            continue
        term_u, term_v = np.split(np.abs(a), 2)
        out[name] = np.maximum(term_u, term_v).reshape(-1, per_phase).max(axis=1)
    return out
