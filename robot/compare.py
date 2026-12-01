"""Comparisons that need no simulator: recorded transactions against the integer
model, and the cores against each other.

Every core trace records, per tick, the words that crossed the core's pins in
its two transactions (``theta_code`` and the ``*_code`` columns of
:mod:`robot.trace`).  Three comparisons are built on them.

``replay_against_model``
    Every recorded transaction of a run is evaluated again with the integer
    model of the run's own configuration (``parkfx.park_int_vec``) and must
    return the recorded output words; the returned SI columns of the trace
    (``id_fb_a`` ... ``vbeta_v``) must be those words decoded and scaled, as
    written to 7 significant digits.  For an RTL run this re-checks, from the
    committed trace alone, that the simulated RTL returned what the model
    returns for the same inputs.

``open_loop_difference``
    The integer model of another configuration evaluated on the inputs that
    one run recorded, compared word by word with that run's outputs: how far
    two architectures differ on identical inputs, in LSB of the Q2.14 output
    word (4 A / 2^14 = 0.244 mA for the forward transform, 16 V / 2^14 =
    0.977 mV for the inverse).  The share of differing outputs is given per
    transaction of the run, which weights each input by how often the
    trajectory repeats it (at rest the input is zero for thousands of ticks),
    and per distinct input (phase code and input pair).

``closed_loop_difference``
    Two runs of the loop compared tick by tick: whether every value column
    (everything but the sequence ids and cycle stamps) is identical, whether
    the sequence ids and cycle stamps are identical too, the first
    tick at which a transaction word differs (up to that tick both cores saw
    the same inputs), the first tick at which the joint angle differs, and the
    RMS and peak difference of the joint angle and of the plant's i_q.  This
    is how far an output difference in the last bits propagates through the
    controller, the plant and back into the next sample.
"""
from __future__ import annotations

import math

import numpy as np
from parkfx import Config, decode, park_int_vec

from .backends import FORWARD, INVERSE
from .trace import COLUMNS, Trace

Q_FRACTION_BITS = 14
SCHEDULE_COLUMNS = ("fwd_seq", "inv_seq",
                    "fwd_accept_cycle", "fwd_output_cycle", "inv_accept_cycle", "inv_output_cycle")
VALUE_COLUMNS = tuple(c for c in COLUMNS if c not in ("config", "backend", *SCHEDULE_COLUMNS))
WORD_COLUMNS = ("theta_code", "fwd_x_code", "fwd_y_code", "fwd_u_code", "fwd_v_code",
                "inv_x_code", "inv_y_code", "inv_u_code", "inv_v_code")
# (direction, mode bit, returned SI columns, base attribute of params.drive)
DIRECTIONS = (("fwd", FORWARD, ("id_fb_a", "iq_fb_a"), "current_base_a"),
              ("inv", INVERSE, ("valpha_v", "vbeta_v"), "voltage_base_v"))


def lsb(base: float) -> float:
    """SI value of one LSB of a Q2.14 word on ``base``."""
    return base / 2 ** Q_FRACTION_BITS


def _words(trace: Trace, direction: str) -> tuple[np.ndarray, ...]:
    return tuple(trace[f"{direction}_{w}_code"] for w in ("x", "y", "u", "v"))


def _seven_digits(values: np.ndarray) -> np.ndarray:
    """The values as the trace CSV writes them (``%.7g``), read back; applied to
    both sides, so a trace held in memory and one loaded from its CSV compare
    alike."""
    return np.array([float("%.7g" % v) for v in values.tolist()], dtype=np.float64)


def replay_against_model(trace: Trace, drive, outputs_reach_plant: bool = True) -> dict:
    """Recorded transactions of ``trace`` against the integer model of its
    configuration.  ``outputs_reach_plant`` is False for the fault-injection
    run, whose inverse SI columns are zero by construction."""
    if not trace.has_transactions:
        return {"passed": None, "note": "float reference: no transactions"}
    cfg = Config.from_name(trace.config)
    theta = trace["theta_code"]
    result = {"model": f"parkfx.park_int_vec ({cfg.name}, family {cfg.family})",
              "transactions": 2 * len(trace)}
    mismatches, first, columns_ok = 0, None, True
    for direction, mode, si_columns, base_name in DIRECTIONS:
        x, y, u, v = _words(trace, direction)
        mu, mv = park_int_vec(cfg, mode, theta, x, y)[:2]
        bad = np.flatnonzero((mu != u) | (mv != v))
        mismatches += bad.size
        if bad.size and (first is None or bad[0] < first["tick"]):
            first = {"tick": int(bad[0]), "direction": direction}
        result[f"{direction}_mismatches"] = int(bad.size)
        if direction == "inv" and not outputs_reach_plant:
            result["inv_returned_columns_checked"] = False
            continue
        base = getattr(drive, base_name)
        for code, column in zip((u, v), si_columns):
            if not np.array_equal(_seven_digits(decode(code) * base), _seven_digits(trace[column])):
                columns_ok = False
    result.update({"mismatches": int(mismatches), "first_mismatch": first,
                   "returned_columns_are_decoded_words": columns_ok,
                   "passed": mismatches == 0 and columns_ok})
    return result


def open_loop_difference(trace: Trace, other: str, drive) -> dict:
    """The integer model of ``other`` on the inputs ``trace`` recorded, against
    the outputs ``trace`` recorded, in LSB of each direction's output word."""
    cfg = Config.from_name(other)
    theta = trace["theta_code"]
    out = {"inputs_of": trace.run, "model": cfg.name, "transactions": 2 * len(trace)}
    for direction, mode, _, base_name in DIRECTIONS:
        x, y, u, v = _words(trace, direction)
        mu, mv = park_int_vec(cfg, mode, theta, x, y)[:2]
        diff = np.maximum(np.abs(mu - u), np.abs(mv - v))
        counts = np.bincount(diff)
        # Each distinct input once (the recorded outputs of an input are the same every time).
        _, first = np.unique(np.stack([theta, x, y], axis=1), axis=0, return_index=True)
        zero = (x == 0) & (y == 0)
        out[direction] = {
            "transactions": int(diff.size),
            "differing": int(np.count_nonzero(diff)),
            "differing_pct": 100.0 * np.count_nonzero(diff) / diff.size,
            "max_lsb": int(diff.max()),
            "lsb_si": lsb(getattr(drive, base_name)),
            "count_by_lsb": {str(k): int(n) for k, n in enumerate(counts) if n},
            "zero_input": int(np.count_nonzero(zero)),
            "zero_input_pct": 100.0 * np.count_nonzero(zero) / diff.size,
            "distinct_inputs": int(first.size),
            "distinct_differing": int(np.count_nonzero(diff[first])),
            "distinct_differing_pct": 100.0 * np.count_nonzero(diff[first]) / first.size,
        }
    return out


def input_peak_codes(trace: Trace) -> dict[str, int]:
    """Largest magnitude of an input word (x or y) per direction over the run:
    how much of the 16-bit word the trajectory used."""
    return {direction: int(max(np.abs(trace[f"{direction}_x_code"]).max(),
                               np.abs(trace[f"{direction}_y_code"]).max()))
            for direction in ("fwd", "inv")}


def closed_loop_difference(a: Trace, b: Trace) -> dict:
    """Tick-by-tick difference of two runs of the loop (see the module text)."""
    if len(a) != len(b):
        raise ValueError(f"{a.run} and {b.run} have {len(a)} and {len(b)} ticks")
    words = [c for c in WORD_COLUMNS if c in a.data and c in b.data]
    word_diff = np.zeros(len(a), dtype=bool)
    for c in words:
        word_diff |= a[c] != b[c]
    identical = all(np.array_equal(a[c], b[c]) for c in VALUE_COLUMNS if c in a.data and c in b.data)
    schedule = all(np.array_equal(a[c], b[c]) for c in SCHEDULE_COLUMNS if c in a.data and c in b.data)
    dth = a["theta_rad"] - b["theta_rad"]
    diq = a["iq_true_a"] - b["iq_true_a"]
    theta_diff = np.flatnonzero(dth != 0)
    first_word = np.flatnonzero(word_diff)
    return {
        "a": a.run, "b": b.run,
        "value_columns_identical": identical,
        "schedule_columns_identical": schedule,
        "first_tick_words_differ": int(first_word[0]) if first_word.size else None,
        "ticks_words_differ": int(np.count_nonzero(word_diff)),
        "first_tick_theta_differs": int(theta_diff[0]) if theta_diff.size else None,
        "theta_rms_deg": math.degrees(float(np.sqrt(np.mean(dth ** 2)))),
        "theta_peak_deg": math.degrees(float(np.max(np.abs(dth)))),
        "iq_rms_a": float(np.sqrt(np.mean(diq ** 2))),
        "iq_peak_a": float(np.max(np.abs(diq))),
    }
