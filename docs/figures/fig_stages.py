"""Register stages, load edges and declared register bits of the park_core
architectures, as the figures print them.

Everything here is derived from parkfx.config (latency, II, C) and
parkfx.fixed (word widths), the definitions the integer oracles and the
experiments use, and checked against them on every run (`checked_plan`).
The stage names follow the RTL and docs/DESIGN.md: L1, L2 (trig_lut), the
folded `rot` register and the coefficient register (trig_cordic_folded),
P0 .. P(C+1) (trig_cordic_pipe), the folded rotator's `rot` and output
register (park_rot_folded), R0 .. R(C+1) (park_rot_pipe), D1, D2
(park_datapath).  C = ceil(N_ITER / UNROLL) is written N when UNROLL = 1.
"""
from __future__ import annotations

from dataclasses import dataclass

from parkfx.config import Config
from parkfx.fixed import CW, RW, W, XW, ZW

TAG_BITS = 2 + 1 + W + W     # quadrant, mode, x, y carried beside the rotation


def q_format(bits: int, frac: int) -> str:
    """Signed fixed-point name, integer bits counting the sign: Q2.14 for (16, 14)."""
    return f"Q{bits - frac}.{frac}"


def c_symbol(cfg: Config) -> str:
    """How the figures write the number of rotation cycles: N when UNROLL = 1
    (C = N_ITER), C otherwise."""
    return "N" if cfg.unroll == 1 else "C"


# ==========================================================================
# Register stages of one transaction
# ==========================================================================

@dataclass(frozen=True)
class Stage:
    name: str      # as printed on the stage boundary
    offset: int    # load edge minus the input transfer edge E


def stage_plan(cfg: Config) -> list[Stage]:
    """Register loads of one transaction, one per edge from its input transfer
    edge E (docs/DESIGN.md sections 3.4, 3.5, 9.1, 9.2 and the RTL).

    A folded core's rot register appears once per edge it loads: the initial
    vector at E and rotation cycles 0 .. C-1 at E+1 .. E+C.
    """
    c, k = cfg.rotation_cycles, c_symbol(cfg)

    def chain(prefix: str) -> list[str]:
        middle = [f"{prefix}{k}" if s == c else f"{prefix}{s}" for s in range(1, c + 1)]
        return [f"{prefix}0"] + middle + [f"{prefix}({k}+1)"]

    engine = {"lut": lambda: ["L1", "L2"],
              "fold": lambda: ["rot"] * (c + 1) + ["coefficient register"],
              "pipe": lambda: chain("P"),
              "rfold": lambda: ["rot"] * (c + 1) + ["output register"],
              "rpipe": lambda: chain("R")}[cfg.arch]()
    tail = ["D1", "D2"] if cfg.has_datapath else []
    return [Stage(name, k) for k, name in enumerate(engine + tail)]


def edge_label(offset: int, cfg: Config) -> str:
    """Load edge relative to E; edges near the end of the rotation are written
    with N (or C when UNROLL > 1)."""
    c = cfg.rotation_cycles
    if c and offset >= c - 1:
        k = offset - c
        return f"E+{c_symbol(cfg)}" + ("" if k == 0 else f"+{k}" if k > 0 else f"−{-k}")
    return "E" if offset == 0 else f"E+{offset}"


def checked_plan(cfg: Config) -> dict[str, list[int]]:
    """Stage plan of cfg as name -> load offsets, after checking it against the
    contract: one register load per edge, the output transfer one edge after
    the last stage at Config.latency, and (folded) rot occupied for exactly
    II edges."""
    plan = stage_plan(cfg)
    assert [s.offset for s in plan] == list(range(cfg.latency)), cfg
    offsets: dict[str, list[int]] = {}
    for s in plan:
        offsets.setdefault(s.name, []).append(s.offset)
    if cfg.folded:
        assert len(offsets["rot"]) == cfg.ii, cfg
    return offsets


def stage_labels(cfg: Config) -> dict[str, tuple[str, str]]:
    """name -> (name, edge text) for the stage boundaries of a core figure."""
    labels = {}
    for name, offsets in checked_plan(cfg).items():
        edges = [edge_label(k, cfg) for k in offsets]
        labels[name] = (name, edges[0] if len(edges) == 1 else f"{edges[0]} … {edges[-1]}")
    return labels


def cnt_bits(cfg: Config) -> int:
    """Width of a folded engine's rotation-cycle counter (CNT_W in the RTL:
    $clog2(C), at least 1)."""
    return max(1, (cfg.rotation_cycles - 1).bit_length())


def unrolled_index(c: int, j: int, cfg: Config) -> int | None:
    """Micro-rotation applied by copy j of a folded engine in rotation cycle c
    (docs/DESIGN.md 9.1, cordic_common::cordic_unrolled_index): c*UNROLL + j,
    or None where the copy passes its input through (index >= N_ITER, only
    possible in the last cycle)."""
    i = c * cfg.unroll + j
    return i if i < cfg.n_iter else None


def pipe_stage_steps(cfg: Config) -> list[range]:
    """Micro-rotations chained in front of each rotation stage P1 .. PC
    (R1 .. RC): stage k holds the state after (k-1)*U .. min(k*U, N) - 1."""
    u, n = cfg.unroll, cfg.n_iter
    return [range(s * u, min((s + 1) * u, n)) for s in range(cfg.rotation_cycles)]


def folded_schedule(cfg: Config):
    """Columns and rows of a folded core's per-edge schedule table, from the
    stage plan: what rot loads, in_ready, where the result is, and what the
    register after the rotation does: with HOLD_COEF = 1 it loads only with a
    result (at E+C+1) and holds it at every other edge."""
    c, plan = cfg.rotation_cycles, stage_plan(cfg)
    shown = [0, 1, 2, None, c] + list(range(c + 1, cfg.latency + 1))   # None: ellipsis
    short = {"coefficient register": "coef. reg.", "output register": "out. reg."}
    last = "N−1" if cfg.unroll == 1 else "C−1"

    def cell(k, fn):
        return "…" if k is None else fn(k)

    def rot_load(k):
        if k == 0:
            return "x0, y0, z0"
        if k <= c:
            return "step " + (last if k == c else str(k - 1))
        return "next load" if k % cfg.ii == 0 else ""

    def result(k):
        if k == cfg.latency:
            return "output"
        return short.get(plan[k].name, plan[k].name) if k >= c else ""

    def held(k):
        return "loads" if k == c + 1 else "holds"

    header = [cell(k, lambda k: edge_label(k, cfg)) for k in shown]
    rows = (("rot loads", [cell(k, rot_load) for k in shown]),
            ("in_ready", [cell(k, lambda k: "1" if k % cfg.ii == 0 else "0") for k in shown]),
            ("result in", [cell(k, result) for k in shown]),
            (short[plan[c + 1].name], [cell(k, held) for k in shown]))
    busy_cols = [col for col, k in enumerate(shown) if k is None or 1 <= k <= c]
    return header, rows, busy_cols


# ==========================================================================
# Register bits declared in the RTL (design counts, before synthesis)
# ==========================================================================

def pipe_register_bits(cfg: Config) -> dict[str, int]:
    """Flip-flop bits declared by trig_cordic_pipe, grouped by role.

    rotation   z in P0, x/y/z in P1 .. P(C-1), x/y in PC, cos/sin in P(C+1)
    alignment  tag (q, mode, x, y) in P0 .. PC, mode/x/y in P(C+1)
    valid      vld in P0 .. PC, out_valid in P(C+1)

    These are design counts from the register declarations; synthesis may
    remove bits that turn out constant (for example P1's x after step 0).
    Alignment and valid are counted apart, as in register_bits.
    """
    c = cfg.rotation_cycles
    rotation = ZW + (c - 1) * (2 * XW + ZW) + 2 * XW + 2 * CW
    alignment = (c + 1) * TAG_BITS + (TAG_BITS - 2)
    return {"rotation": rotation, "alignment": alignment, "valid": c + 2}


def folded_alignment_bits() -> dict[str, int]:
    """Alignment bits declared by trig_cordic_folded: the held copy of the tag
    (q, mode, x, y) and, in the coefficient register, mode/x/y (its out_valid
    is a valid flag, counted apart)."""
    return {"held": TAG_BITS, "output": TAG_BITS - 2}


def rot_pipe_register_bits(cfg: Config) -> dict[str, int]:
    """Flip-flop bits declared by park_rot_pipe, grouped by role.

    rotation  x/y/z in R0 .. R(C-1), x/y in RC
    output    u, v in R(C+1)
    valid     vld in R0 .. RC, out_valid in R(C+1)
    """
    c = cfg.rotation_cycles
    return {"rotation": c * (2 * RW + ZW) + 2 * RW, "output": 2 * W, "valid": c + 2}


def folded_register_bits(cfg: Config) -> dict[str, int]:
    """Flip-flop bits declared by trig_cordic_folded (arch fold) or
    park_rot_folded (arch rfold): rotation state, control, the held tag and
    the register after the rotation."""
    control = cnt_bits(cfg) + 2                          # cnt, busy, done
    if cfg.arch == "fold":
        return {"rotation": 2 * XW + ZW, "control": control, "held": TAG_BITS,
                "result": 2 * CW + (TAG_BITS - 2) + 1}
    return {"rotation": 2 * RW + ZW, "control": control, "held": 0, "result": 2 * W + 1}


DATAPATH_BITS = 4 * (W + CW) + 1 + 1 + 2 * W + 1   # D1: products, mode, valid; D2: u, v, valid
REGISTER_FIELDS = ("state_b", "result_b", "alignment_b", "control_b", "valid_b", "datapath_b",
                   "total_b")


def register_bits(cfg: Config) -> dict[str, int]:
    """Flip-flop bits declared in the RTL of park_core for cfg (design counts
    before synthesis, which may remove constant or unread bits), by role:

    state      what the engine computes on: ROM words and quadrant (trig_lut L1),
               x, y, z of the rotation (rot, P0..PC, R0..RC)
    result     the register after the engine: cos, sin (L2, coefficient
               register, P(C+1)) or the rotator's u, v
    alignment  operands carried beside the angle: q, mode, x, y copies
    control    the folded cores' cnt, busy, done
    valid      valid flags of the engine (vld, valid, out_valid)
    datapath   park_datapath (D1, D2) of ARCH 0..2; 0 for the rotators,
               whose u_dp idles and is removed by synthesis
    """
    c = cfg.rotation_cycles
    if cfg.arch == "lut":
        bits = {"state_b": 2 * (CW - 1) + 2, "result_b": 2 * CW, "alignment_b": 2 * (1 + 2 * W),
                "control_b": 0, "valid_b": 2}
    elif cfg.arch in ("fold", "rfold"):
        f = folded_register_bits(cfg)
        result = 2 * CW if cfg.arch == "fold" else 2 * W
        bits = {"state_b": f["rotation"], "result_b": result,
                "alignment_b": f["held"] + (TAG_BITS - 2 if cfg.arch == "fold" else 0),
                "control_b": f["control"], "valid_b": 1}
    elif cfg.arch == "pipe":
        p = pipe_register_bits(cfg)
        bits = {"state_b": p["rotation"] - 2 * CW, "result_b": 2 * CW,
                "alignment_b": p["alignment"], "control_b": 0, "valid_b": p["valid"]}
    else:
        r = rot_pipe_register_bits(cfg)
        bits = {"state_b": r["rotation"], "result_b": r["output"], "alignment_b": 0,
                "control_b": 0, "valid_b": r["valid"]}
    bits["datapath_b"] = DATAPATH_BITS if cfg.has_datapath else 0
    bits["total_b"] = sum(bits.values())
    return bits
