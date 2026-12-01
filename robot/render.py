"""Figures and the arm animations (MP4 + GIF), from recorded traces only.

Rendering replays traces; it never runs the loop.  Colours follow the
entity: the float reference is drawn in ink, each core configuration in the
categorical slot of its architecture (Config.arch, in ARCH order: LUT,
folded CORDIC, pipelined CORDIC, folded rotator and pipelined rotator take
slots 1-5 of the reference palette, as in the synthesis and cycle figures);
commanded references are dashed: grey, except the i_q reference of the
animation, which is drawn in dashed ink on top of the coloured feedback band
it coincides with.  Text is always ink, never a series colour.

    render_summary    six time-series panels: angle, tracking error, deviations
                      from the float run, i_q, v_q
    render_cores      the five-core comparison: tracking error, deviation from
                      the float run, cycles per tick, time per tick at each
                      core's achieved clock and cell area (both from
                      results/synth, as the report read it), differences
                      between cores
    render_animation  the arm beside its i_q trace, 1200 px wide, with a caption
                      that names the core and where its transforms came from
"""
from __future__ import annotations

import math
import textwrap
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Polygon
from matplotlib.ticker import FuncFormatter
from parkfx import Config
from PIL import Image

from .params import RobotParams
from .trace import Trace

INK = "#191919"
INK_SECONDARY = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
REFERENCE = "#8c8c8c"
SERIES_SLOTS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
# Slot of each architecture (Config.arch), in ARCH order; the rotator cores of
# docs/DESIGN.md section 9.2 take the next two.
FAMILY_SLOT = {"lut": 0, "fold": 1, "pipe": 2, "rfold": 3, "rpipe": 4}
LINE_WIDTH = 1.5           # points; about 2 px at the figure resolutions below
NOTE_WIDTH = 74            # characters per line of a note under a panel of the cores figure
# No software tag in the PNG files, so a rerun on another host gives the same bytes.
PNG_METADATA = {"Software": None}


def series_colors(configs: list[str]) -> dict[str, str]:
    """Colour per configuration: its family's slot, the next free slot for a
    second member of a family already shown."""
    colors, used = {}, set()
    for name in configs:
        slot = FAMILY_SLOT[Config.from_name(name).arch]
        if slot in used:
            spare = [i for i in range(len(FAMILY_SLOT), len(SERIES_SLOTS)) if i not in used]
            if not spare:
                raise ValueError("more configurations than categorical colour slots")
            slot = spare[0]
        used.add(slot)
        colors[name] = SERIES_SLOTS[slot]
    return colors


def _style_axes(ax, title: str, ylabel: str) -> None:
    ax.set_title(title, loc="left", fontsize=10, color=INK)
    ax.set_ylabel(ylabel, fontsize=9, color=INK_SECONDARY)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=INK_SECONDARY, labelsize=8)


def _run_label(trace: Trace) -> str:
    return "float reference" if trace.backend == "float" else f"{trace.config} ({trace.backend})"


def render_summary(path: Path, reference: Trace, runs: list[Trace], params: RobotParams) -> None:
    """Six panels sharing the time axis: angle, tracking error, angle deviation
    from float, i_q, i_q deviation from float, q-axis voltage command."""
    colors = series_colors([r.config for r in runs])
    t = reference["time_s"]
    fig = Figure(figsize=(12, 9), dpi=120, facecolor="white")
    axes = fig.subplots(3, 2, sharex=True)
    (ax_th, ax_err), (ax_dth, ax_iq), (ax_diq, ax_v) = axes

    # Runs whose plotted columns are bit-identical to an earlier run are drawn
    # on top of it; say so in the legend instead of letting a colour vanish.
    duplicates = {}
    for i, run in enumerate(runs):
        for earlier in runs[:i]:
            if all(np.array_equal(run[c], earlier[c]) for c in ("theta_rad", "iq_true_a", "vq_cmd_v")):
                duplicates[run.run] = earlier.config
                break

    def label(run: Trace) -> str:
        twin = duplicates.get(run.run)
        return _run_label(run) + (f", identical to {twin}" if twin else "")

    ax_th.plot(t, np.degrees(reference["theta_ref_rad"]), color=REFERENCE, lw=LINE_WIDTH,
               ls="--", label="command (angle panel) / i_q reference of the float run (current panel)")
    for ax, column, scale in ((ax_th, "theta_rad", 180 / math.pi), (ax_iq, "iq_true_a", 1.0),
                              (ax_v, "vq_cmd_v", 1.0)):
        ax.plot(t, reference[column] * scale, color=INK, lw=LINE_WIDTH, label=_run_label(reference))
        for run in runs:
            ax.plot(t, run[column] * scale, color=colors[run.config], lw=LINE_WIDTH, label=label(run))
    ax_iq.plot(t, reference["iq_ref_a"], color=REFERENCE, lw=LINE_WIDTH, ls="--",
               label="_nolegend_")

    err_ref = reference["theta_rad"] - reference["theta_ref_rad"]
    ax_err.plot(t, np.degrees(err_ref), color=INK, lw=LINE_WIDTH, label=_run_label(reference))
    for run in runs:
        ax_err.plot(t, np.degrees(run["theta_rad"] - run["theta_ref_rad"]),
                    color=colors[run.config], lw=LINE_WIDTH, label=label(run))
        ax_dth.plot(t, 1e3 * np.degrees(run["theta_rad"] - reference["theta_rad"]),
                    color=colors[run.config], lw=LINE_WIDTH, label=label(run))
        # Thin lines: this panel is dense quantisation noise, which 2 px strokes fill solid.
        ax_diq.plot(t, 1e3 * (run["iq_true_a"] - reference["iq_true_a"]),
                    color=colors[run.config], lw=0.6, label=label(run))

    _style_axes(ax_th, "Joint angle", "angle (deg)")
    _style_axes(ax_err, "Tracking error, measured minus command", "error (deg)")
    _style_axes(ax_dth, "Joint-angle deviation from the float run", "deviation (millidegree)")
    _style_axes(ax_iq, "Plant q-axis current", "i_q (A)")
    _style_axes(ax_diq, "Plant i_q deviation from the float run", "deviation (mA)")
    _style_axes(ax_v, "q-axis voltage command", "v_q (V)")
    # Every panel shows the same runs: one shared legend row instead of six
    # per-panel legends that would sit on top of the curves.
    handles, labels = ax_th.get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.01, 0.965), ncol=3,
               fontsize=8.5, frameon=False, labelcolor=INK)
    for ax in axes[-1]:
        ax.set_xlabel("time (s)", fontsize=9, color=INK_SECONDARY)
    fig.suptitle(f"Robot joint, {params.trajectory.amplitude_rad * 180 / math.pi:.0f} degree lift: "
                 "float reference and fixed-point cores in the loop", x=0.01, ha="left",
                 fontsize=12, color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    FigureCanvasAgg(fig).print_png(str(path), metadata=PNG_METADATA)


# --------------------------------------------------------------------------
# Animation
# --------------------------------------------------------------------------

LINK_LENGTH_M = 0.2       # drawn length (twice the centre-of-mass distance)
# The fixed-point and float runs differ by far less than a pixel, so the three
# arms are drawn with nested widths: command outline widest, float shadow
# inside it, fixed-point arm innermost.  All three stay visible when they overlap.
ARM_HALF_WIDTH_M = 0.010
SHADOW_HALF_WIDTH_M = 0.017
COMMAND_HALF_WIDTH_M = 0.024
# 1200 x 672 px: legible at 1200 px without scaling, both sides multiples of 16.
ANIMATION_SIZE_IN = (12.0, 6.72)
ANIMATION_DPI = 100
GIF_COLORS = 96
GIF_LIMIT_BYTES = 8_000_000


def _link_outline(theta: float, half_width: float, length: float = LINK_LENGTH_M) -> np.ndarray:
    """Rectangle of the link, from just behind the pivot to the tip; zero angle
    points down, positive angles swing counter-clockwise."""
    along = np.array([math.sin(theta), -math.cos(theta)])
    across = np.array([math.cos(theta), math.sin(theta)])
    back, tip = -half_width * along, length * along
    return np.array([back + half_width * across, tip + half_width * across,
                     tip - half_width * across, back - half_width * across])


def _phase_name(t: float, params: RobotParams) -> str:
    s = params.trajectory
    if t < s.lift_start_s:
        return "hold at 0 deg"
    if t < s.lift_start_s + s.lift_duration_s:
        return "lift"
    if t < s.return_start_s:
        return "hold at lift angle"
    if t < s.return_start_s + s.return_duration_s:
        return "return"
    return "settle"


def core_description(config: str) -> str:
    """One phrase describing a configuration's architecture (docs/DESIGN.md 3, 9)."""
    cfg = Config.from_name(config)
    unroll = f", {cfg.unroll} micro-rotations per clock" if cfg.unroll > 1 else ""
    return {
        "lut": f"quarter-wave sine ROM, {2 ** cfg.lut_bits} intervals per quarter turn, "
               "feeding four multipliers",
        "fold": f"folded CORDIC, {cfg.n_iter} micro-rotations{unroll}, feeding four multipliers",
        "pipe": f"pipelined CORDIC, {cfg.n_iter} micro-rotations{unroll}, feeding four multipliers",
        "rfold": f"folded CORDIC rotator, {cfg.n_iter} micro-rotations{unroll}, no multipliers",
        "rpipe": f"pipelined CORDIC rotator, {cfg.n_iter} micro-rotations{unroll}, no multipliers",
    }[cfg.arch]


def animation_caption(run: Trace, params: RobotParams, simulator: str | None) -> str:
    """Where every transform of the animated run came from, in three lines."""
    n = 2 * len(run)
    tick_us = 1e6 / params.timing.sample_rate_hz
    duration = len(run) / params.timing.sample_rate_hz
    if run.backend == "rtl":
        source = (f"was computed by the simulated RTL of the {run.config} core, cycle by cycle"
                  + (f" in {simulator}." if simulator else "."))
    else:
        source = f"was computed by the bit-exact integer model of the {run.config} core (no RTL simulation)."
    return (f"Every forward and inverse Park transform in this animation ({n:,}: two per {tick_us:g} µs "
            f"control tick over {duration:g} s)\n{source}\n{run.config}: {core_description(run.config)}.")


def render_animation(mp4_path: Path, gif_path: Path, run: Trace, reference: Trace,
                     params: RobotParams, simulator: str | None = None) -> dict:
    """Arm view (target outline, float overlay, arm of ``run``) beside the i_q
    trace of ``run`` with a moving cursor, 1200 px wide, with a caption that
    names the core and says where every transform came from.  Returns frame
    and file statistics; the GIF must stay below :data:`GIF_LIMIT_BYTES`."""
    color = series_colors([run.config])[run.config]
    t = run["time_s"]
    fs = params.timing.sample_rate_hz
    fps = params.animation_fps
    sim_per_frame = params.animation_playback_speed / fps
    n_frames = int(round(t[-1] / sim_per_frame)) + 1
    ticks = np.minimum(np.round(np.arange(n_frames) * sim_per_frame * fs).astype(int), len(t) - 1)

    fig = Figure(figsize=ANIMATION_SIZE_IN, dpi=ANIMATION_DPI, facecolor="white")
    canvas = FigureCanvasAgg(fig)
    # Arm panel top left, the per-frame readout below it, the current panel right.
    ax_arm = fig.add_axes((0.025, 0.215, 0.40, 0.49))
    ax_iq = fig.add_axes((0.485, 0.10, 0.49, 0.58))
    in_loop = "simulated RTL" if run.backend == "rtl" else "integer model"
    fig.text(0.025, 0.955, f"One-link robot arm with the {run.config} Park core in the loop ({in_loop})",
             ha="left", va="top", fontsize=17, color=INK)
    fig.text(0.025, 0.897, animation_caption(run, params, simulator), ha="left", va="top",
             fontsize=11.5, color=INK, linespacing=1.4)
    fig.text(0.025, 0.762, f"Playback at {params.animation_playback_speed:g}x real time. "
             "Zero angle points straight down.", ha="left", va="top", fontsize=11, color=INK_SECONDARY)

    # Arm panel: limits cover the swing from just below 0 to the lift angle.
    amp = params.trajectory.amplitude_rad
    ax_arm.set_xlim(-0.11, 0.25)
    ax_arm.set_ylim(-0.25, 0.04)
    ax_arm.set_aspect("equal")
    ax_arm.axis("off")
    for ang in (0.0, amp):
        inner, outer = LINK_LENGTH_M * 1.03, LINK_LENGTH_M * 1.08
        ax_arm.plot([inner * math.sin(ang), outer * math.sin(ang)],
                    [-inner * math.cos(ang), -outer * math.cos(ang)], color=AXIS, lw=1.0)
        ax_arm.text(1.16 * LINK_LENGTH_M * math.sin(ang), -1.16 * LINK_LENGTH_M * math.cos(ang),
                    f"{math.degrees(ang):.0f}°", color=INK_SECONDARY, fontsize=11,
                    ha="center", va="center")
    arc = np.linspace(-0.1, amp + 0.1, 64)
    ax_arm.plot(1.055 * LINK_LENGTH_M * np.sin(arc), -1.055 * LINK_LENGTH_M * np.cos(arc),
                color=GRID, lw=1.0)
    target = Polygon(_link_outline(0.0, COMMAND_HALF_WIDTH_M), closed=True, fill=False,
                     ec=REFERENCE, lw=1.2, ls="--", label="command")
    shadow = Polygon(_link_outline(0.0, SHADOW_HALF_WIDTH_M), closed=True, fc=INK, alpha=0.22,
                     ec="none", label="float64 reference run")
    arm = Polygon(_link_outline(0.0, ARM_HALF_WIDTH_M), closed=True, fc=color, ec="none",
                  label=f"{run.config} run ({in_loop})")
    for patch in (target, shadow, arm):
        ax_arm.add_patch(patch)
    ax_arm.add_patch(Polygon(np.array([[-0.035, 0.014], [0.035, 0.014], [0.024, 0.0], [-0.024, 0.0]]),
                             closed=True, fc=AXIS, ec="none"))
    ax_arm.plot([0], [0], marker="o", ms=9, mfc=INK, mec="white", mew=2)
    ax_arm.legend(handles=[target, shadow, arm], loc="upper right", bbox_to_anchor=(1.02, 1.02),
                  fontsize=10.5, frameon=False, labelcolor=INK)
    readout = fig.text(0.025, 0.025, "", fontsize=10.5, color=INK, family="monospace", va="bottom")

    # Current panel.  Feedback tracks the reference to a few hundredths of an
    # ampere, so the feedback is drawn as a wider band and the dashed
    # reference on top of it, thinner, so that both stay visible.
    ax_iq.plot(t, run["iq_fb_a"], color=color, lw=2.0 * LINE_WIDTH,
               label=f"i_q feedback returned by {run.config}")
    ax_iq.plot(t, run["iq_ref_a"], color=INK, lw=0.8 * LINE_WIDTH, ls=(0, (4, 3)),
               label="i_q reference")
    _style_axes(ax_iq, "", "i_q (A)")
    ax_iq.set_title("q-axis current", loc="left", fontsize=13, color=INK)
    ax_iq.yaxis.label.set_fontsize(11)
    ax_iq.tick_params(labelsize=10)
    ax_iq.set_xlabel("time (s)", fontsize=11, color=INK_SECONDARY)
    ax_iq.legend(fontsize=10.5, frameon=False, labelcolor=INK, loc="upper right")
    cursor = ax_iq.axvline(0.0, color=INK, lw=1.0)
    dot, = ax_iq.plot([0], [0], marker="o", ms=9, mfc=color, mec="white", mew=2)

    stamps = ("RTL" if run.backend == "rtl" else "model") + " clock edges"
    width, height = canvas.get_width_height()
    frames = []
    writer = imageio_ffmpeg.write_frames(
        str(mp4_path), (width, height), fps=fps, codec="libx264", pix_fmt_in="rgb24",
        pix_fmt_out="yuv420p",
        # A fixed thread count: x264's output depends on it, so the file would differ between hosts.
        output_params=["-crf", "26", "-preset", "slow", "-threads", "4", "-movflags", "+faststart"])
    writer.send(None)
    try:
        for k in ticks:
            th, th_ref, th_float = run["theta_rad"][k], run["theta_ref_rad"][k], reference["theta_rad"][k]
            target.set_xy(_link_outline(th_ref, COMMAND_HALF_WIDTH_M))
            shadow.set_xy(_link_outline(th_float, SHADOW_HALF_WIDTH_M))
            arm.set_xy(_link_outline(th, ARM_HALF_WIDTH_M))
            lines = [f"t = {t[k]:5.3f} s   {_phase_name(t[k], params)}",
                     f"command  {math.degrees(th_ref):7.3f} deg",
                     f"{run.config:<8s} {math.degrees(th):7.3f} deg",
                     f"float64  {math.degrees(th_float):7.3f} deg"]
            if run.has_transactions:
                fa, fo = run["fwd_accept_cycle"][k], run["fwd_output_cycle"][k]
                ia, io = run["inv_accept_cycle"][k], run["inv_output_cycle"][k]
                lines.append(f"{stamps}: forward {fa}->{fo}, inverse {ia}->{io}")
            readout.set_text("\n".join(lines))
            cursor.set_xdata([t[k], t[k]])
            dot.set_data([t[k]], [run["iq_fb_a"][k]])
            canvas.draw()
            frame = np.ascontiguousarray(np.asarray(canvas.buffer_rgba())[:, :, :3])
            writer.send(frame)
            frames.append(Image.fromarray(frame))
    finally:
        writer.close()

    palette = frames[len(frames) // 2].quantize(colors=GIF_COLORS, method=Image.Quantize.MEDIANCUT)
    quantised = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    quantised[0].save(gif_path, save_all=True, append_images=quantised[1:],
                      duration=round(1000 / fps), loop=0, optimize=True)
    gif_bytes = gif_path.stat().st_size
    return {"config": run.config, "backend": run.backend, "frames": n_frames, "fps": fps,
            "playback_speed": params.animation_playback_speed,
            "video_size_px": [width, height], "gif_size_px": [width, height],
            "mp4_bytes": mp4_path.stat().st_size, "gif_bytes": gif_bytes,
            "gif_limit_bytes": GIF_LIMIT_BYTES, "gif_within_limit": gif_bytes < GIF_LIMIT_BYTES,
            "caption": animation_caption(run, params, simulator).replace("\n", " ")}


# --------------------------------------------------------------------------
# Five-core comparison
# --------------------------------------------------------------------------

def _bar_panel(ax, names: list[str], values: list[float], colors: dict[str, str], labels: list[str],
               title: str, xlabel: str) -> None:
    """Horizontal bars, one per core (top to bottom in run order), the value at the tip."""
    y = np.arange(len(names))[::-1]
    ax.barh(y, values, height=0.55, color=[colors[n] for n in names], edgecolor="white", linewidth=0)
    span = max(values) if values and max(values) > 0 else 1.0
    for yi, value, text in zip(y, values, labels):
        ax.text(value + 0.015 * span, yi, text, va="center", ha="left", fontsize=9.5, color=INK)
    ax.set_xlim(0, span * 1.45)
    _style_axes(ax, title, "")
    ax.set_yticks(y, names)
    ax.tick_params(axis="y", labelsize=10, labelcolor=INK, length=0)
    ax.grid(True, axis="x", color=GRID, linewidth=0.8)
    ax.grid(False, axis="y")
    ax.set_xlabel(xlabel, fontsize=9.5, color=INK_SECONDARY)


def _unavailable(ax, title: str, reason: str) -> None:
    """An empty panel that says why its numbers are missing."""
    _style_axes(ax, title, "")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.grid(False)
    ax.text(0.02, 0.5, "not available:\n" + reason, transform=ax.transAxes, va="center", ha="left",
            fontsize=9.5, color=INK_SECONDARY, wrap=True)


def _note(text: str) -> str:
    """A panel note wrapped to the width of one panel."""
    return textwrap.fill(text, width=NOTE_WIDTH, break_long_words=False, break_on_hyphens=False)


def _resolution_notes(cores: list[dict], variation: dict | None) -> tuple[str, str]:
    """Notes for the time and area panels: what the synthesis track's ladder
    and its variation between equal runs resolve (empty when not known)."""
    variation = variation or {}
    brackets = [c["clock_bracket_pct"] for c in cores if c.get("clock_bracket_pct") is not None]
    time_note = []
    if brackets:
        low, high = f"{min(brackets):g}", f"{max(brackets):g}"
        time_note.append("Each period is a ladder point: the core's limit lies up to "
                         + (low if low == high else f"{low}-{high}") + " % below it.")
    if variation.get("period_pct") is not None:
        time_note.append(f"Period differences up to {variation['period_pct']:.1f} % (synthesis variation, "
                         "results/synth/variation.csv) are not resolved.")
    area_note = ""
    if variation.get("area_pct") is not None:
        area_note = (f"Area differences up to {variation['area_pct']:.1f} % are within the synthesis "
                     "variation of identical RTL (results/synth/variation.csv).")
    return _note(" ".join(time_note)), _note(area_note)


def render_cores(path: Path, cores: list[dict], pairs: list[dict], reference: dict,
                 budget_note: str, variation: dict | None = None) -> None:
    """Six panels comparing the cores of one demo run.

    ``cores``: per core ``config``, ``tracking_peak_deg``, ``tracking_rmse_deg``,
    ``dev_float_theta_peak_deg``, ``forward_latency_cycles``,
    ``inverse_latency_cycles`` and, optional (None or absent when results/synth
    gave none), ``transform_ns_per_tick_achieved``, ``clock_achieved_period_ns``,
    ``area_um2``, ``area_period_ns`` with ``clock_achieved_note`` and
    ``area_note`` saying why; ``pairs``: ``config_a``, ``config_b``,
    ``theta_peak_diff_deg``, ``closed_loop_values_identical``; ``reference``:
    the float run's ``tracking_peak_deg`` and ``tracking_rmse_deg``; ``variation``:
    the synthesis track's ``period_pct`` and ``area_pct`` thresholds, which
    with each core's ``clock_bracket_pct`` say which differences in the time
    and area panels are resolved."""
    names = [c["config"] for c in cores]
    time_note, area_note = _resolution_notes(cores, variation)
    colors = series_colors(names)
    fig = Figure(figsize=(12, 13.6), dpi=120, facecolor="white")
    (ax_trk, ax_dev), (ax_cyc, ax_time), (ax_area, ax_pair) = fig.subplots(3, 2)

    _bar_panel(ax_trk, names, [c["tracking_peak_deg"] for c in cores], colors,
               [f"peak {c['tracking_peak_deg']:.4f}, RMS {c['tracking_rmse_deg']:.4f} deg" for c in cores],
               "Tracking error over the run (measured)",
               f"peak |angle - command| (deg); dashed: float64 run, peak "
               f"{reference['tracking_peak_deg']:.4f}, RMS {reference['tracking_rmse_deg']:.4f}")
    ax_trk.axvline(reference["tracking_peak_deg"], color=INK, lw=1.0, ls=(0, (4, 3)))

    dev = [1e6 * c["dev_float_theta_peak_deg"] for c in cores]
    _bar_panel(ax_dev, names, dev, colors, [f"{v:.1f}" for v in dev],
               "Joint angle against the float64 run (measured)",
               "peak |angle - float64 angle| (microdegree)")

    total = [c["forward_latency_cycles"] + c["inverse_latency_cycles"] for c in cores]
    _bar_panel(ax_cyc, names, total, colors,
               [f"{t} = {c['forward_latency_cycles']} + {c['inverse_latency_cycles']}"
                for t, c in zip(total, cores)],
               f"Core cycles per control tick ({cores[0].get('cycle_source', 'clock edges')})",
               "forward latency + inverse latency (cycles)")
    ax_cyc.text(0.0, -0.30, budget_note, transform=ax_cyc.transAxes, fontsize=9, color=INK_SECONDARY,
                va="top")

    time_title = "Time per control tick at each core's achieved clock\n(cycles x period, post-synthesis)"
    if all(c.get("transform_ns_per_tick_achieved") for c in cores):
        times = [c["transform_ns_per_tick_achieved"] for c in cores]
        _bar_panel(ax_time, names, times, colors,
                   [f"{t:.1f} ns = {n} x {c['clock_achieved_period_ns']:.3f} ns"
                    for t, n, c in zip(times, total, cores)],
                   time_title, "forward + inverse transform (ns)")
        by_input = [c["config"] for c in cores
                    if (c.get("clock_limiting_class_at_first_fail") or "").split("=")[0] == "in2reg"]
        notes = [time_note] if time_note else []
        if by_input:
            notes.append(_note(f"{', '.join(by_input)}: the path failing first one step below the "
                               "achieved period starts at an input pin (results/synth/critical_paths.csv)."))
        if notes:
            ax_time.text(0.0, -0.30, "\n".join(notes), transform=ax_time.transAxes, fontsize=9,
                         color=INK_SECONDARY, va="top")
    else:
        missing = next(c for c in cores if not c.get("transform_ns_per_tick_achieved"))
        _unavailable(ax_time, time_title, str(missing.get("clock_achieved_note", "no achieved clock")))

    area_title = "Cell area, post-synthesis"
    if all(c.get("area_um2") for c in cores):
        areas = [c["area_um2"] for c in cores]
        _bar_panel(ax_area, names, areas, colors, [f"{a:,.0f} µm²" for a in areas],
                   f"{area_title} at the common clock ({cores[0]['area_period_ns']} ns)",
                   "cell area (µm²)")
        ax_area.xaxis.set_major_formatter(FuncFormatter(lambda v, _pos: f"{v:,.0f}"))
        if area_note:
            ax_area.text(0.0, -0.30, area_note, transform=ax_area.transAxes, fontsize=9,
                         color=INK_SECONDARY, va="top")
    else:
        missing = next(c for c in cores if not c.get("area_um2"))
        _unavailable(ax_area, area_title, str(missing.get("area_note", "no area")))

    n = len(names)
    grid = np.full((n, n), np.nan)
    identical = np.zeros((n, n), dtype=bool)
    for p in pairs:
        i, j = names.index(p["config_a"]), names.index(p["config_b"])
        grid[i, j] = grid[j, i] = 1e6 * p["theta_peak_diff_deg"]
        identical[i, j] = identical[j, i] = p["closed_loop_values_identical"]
    finite = grid[np.isfinite(grid)]
    vmax = float(finite.max()) if finite.size and finite.max() > 0 else 1.0
    from matplotlib.colors import LinearSegmentedColormap
    ramp = LinearSegmentedColormap.from_list("ink", ["#f4f4f4", "#6b6b6b"])
    ax_pair.imshow(np.where(np.isfinite(grid), grid, 0.0), cmap=ramp, vmin=0.0, vmax=vmax)
    for i in range(n):
        for j in range(n):
            if i == j:
                text = "-"
            elif identical[i, j]:
                text = "same"
            else:
                text = f"{grid[i, j]:.1f}"
            shade = np.isfinite(grid[i, j]) and grid[i, j] > 0.6 * vmax
            ax_pair.text(j, i, text, ha="center", va="center", fontsize=9.5,
                         color="white" if shade else INK)
    ax_pair.set_xticks(range(n), names, rotation=30, ha="right")
    ax_pair.set_yticks(range(n), names)
    ax_pair.tick_params(length=0, labelsize=10, labelcolor=INK)
    for side in ax_pair.spines.values():
        side.set_visible(False)
    ax_pair.set_title("Joint angle between cores, peak difference\n"
                      "(microdegree; same = bit-identical values)", loc="left", fontsize=10, color=INK)

    fig.suptitle(f"Robot joint, {n} Park cores in the closed loop: tracking, deviation, cycles and cost",
                 x=0.01, ha="left", fontsize=13, color=INK)
    fig.tight_layout(rect=(0, 0.02, 1, 0.965), h_pad=3.0)
    FigureCanvasAgg(fig).print_png(str(path), metadata=PNG_METADATA)
