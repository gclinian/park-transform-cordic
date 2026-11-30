"""Static summary figure and the arm animation (MP4 + GIF) from recorded traces.

Rendering only replays traces; it never runs the loop.  Colours follow the
entity: the float reference is drawn in ink, each core configuration in the
categorical slot of its architecture family (LUT, folded CORDIC, pipelined
CORDIC take slots 1-3 of the reference palette), commanded references
dashed: grey, except the i_q reference of the animation, which is drawn in
dashed ink on top of the coloured feedback band it coincides with.
"""
from __future__ import annotations

import math
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Polygon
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
    FigureCanvasAgg(fig).print_png(str(path))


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


def render_animation(mp4_path: Path, gif_path: Path, run: Trace, reference: Trace,
                     params: RobotParams) -> dict:
    """Arm view (target outline, float overlay, arm of ``run``) beside the i_q
    trace of ``run`` with a moving cursor.  Returns frame and file statistics."""
    color = series_colors([run.config])[run.config]
    t = run["time_s"]
    fs = params.timing.sample_rate_hz
    fps = params.animation_fps
    sim_per_frame = params.animation_playback_speed / fps
    n_frames = int(round(t[-1] / sim_per_frame)) + 1
    ticks = np.minimum(np.round(np.arange(n_frames) * sim_per_frame * fs).astype(int), len(t) - 1)

    fig = Figure(figsize=(9.6, 5.44), dpi=100, facecolor="white")   # 960 x 544: multiple of 16
    canvas = FigureCanvasAgg(fig)
    gs = fig.add_gridspec(1, 2, width_ratios=(1.0, 1.3), left=0.03, right=0.97,
                          top=0.80, bottom=0.11, wspace=0.12)
    ax_arm, ax_iq = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])
    source = "live RTL simulation" if run.backend == "rtl" else "bit-exact integer model"
    fig.suptitle(f"One-link arm, {run.config} Park core in the loop ({source})",
                 x=0.03, y=0.97, ha="left", fontsize=13, color=INK)
    fig.text(0.03, 0.895, f"Playback at {params.animation_playback_speed:g}x real time. "
             "Zero angle points straight down.", fontsize=9, color=INK_SECONDARY)

    # Arm panel: limits cover the swing from just below 0 to the lift angle.
    amp = params.trajectory.amplitude_rad
    ax_arm.set_xlim(-0.11, 0.25)
    ax_arm.set_ylim(-0.26, 0.05)
    ax_arm.set_aspect("equal")
    ax_arm.axis("off")
    for ang in (0.0, amp):
        inner, outer = LINK_LENGTH_M * 1.03, LINK_LENGTH_M * 1.08
        ax_arm.plot([inner * math.sin(ang), outer * math.sin(ang)],
                    [-inner * math.cos(ang), -outer * math.cos(ang)], color=AXIS, lw=1.0)
        ax_arm.text(1.15 * LINK_LENGTH_M * math.sin(ang), -1.15 * LINK_LENGTH_M * math.cos(ang),
                    f"{math.degrees(ang):.0f}°", color=INK_SECONDARY, fontsize=9,
                    ha="center", va="center")
    arc = np.linspace(-0.1, amp + 0.1, 64)
    ax_arm.plot(1.055 * LINK_LENGTH_M * np.sin(arc), -1.055 * LINK_LENGTH_M * np.cos(arc),
                color=GRID, lw=1.0)
    target = Polygon(_link_outline(0.0, COMMAND_HALF_WIDTH_M), closed=True, fill=False,
                     ec=REFERENCE, lw=1.2, ls="--", label="command")
    shadow = Polygon(_link_outline(0.0, SHADOW_HALF_WIDTH_M), closed=True, fc=INK, alpha=0.22,
                     ec="none", label="float reference run")
    arm = Polygon(_link_outline(0.0, ARM_HALF_WIDTH_M), closed=True, fc=color, ec="none",
                  label=f"{run.config} run ({run.backend})")
    for patch in (target, shadow, arm):
        ax_arm.add_patch(patch)
    ax_arm.add_patch(Polygon(np.array([[-0.035, 0.014], [0.035, 0.014], [0.024, 0.0], [-0.024, 0.0]]),
                             closed=True, fc=AXIS, ec="none"))
    ax_arm.plot([0], [0], marker="o", ms=8, mfc=INK, mec="white", mew=2)
    fig.legend(handles=[target, shadow, arm], loc="upper left", bbox_to_anchor=(0.03, 0.87),
               fontsize=8.5, frameon=False, labelcolor=INK)
    readout = fig.text(0.03, 0.03, "", fontsize=9, color=INK, family="monospace", va="bottom")

    # Current panel.  Feedback tracks the reference to a few hundredths of an
    # ampere, so the feedback is drawn as a wider band and the dashed
    # reference on top of it, thinner, so that both stay visible.
    ax_iq.plot(t, run["iq_fb_a"], color=color, lw=2.0 * LINE_WIDTH,
               label=f"i_q feedback returned by {run.config}")
    ax_iq.plot(t, run["iq_ref_a"], color=INK, lw=0.8 * LINE_WIDTH, ls=(0, (4, 3)),
               label="i_q reference")
    _style_axes(ax_iq, "q-axis current", "i_q (A)")
    ax_iq.set_xlabel("time (s)", fontsize=9, color=INK_SECONDARY)
    ax_iq.legend(fontsize=8, frameon=False, labelcolor=INK, loc="upper right")
    cursor = ax_iq.axvline(0.0, color=INK, lw=1.0)
    dot, = ax_iq.plot([0], [0], marker="o", ms=8, mfc=color, mec="white", mew=2)

    width, height = canvas.get_width_height()
    gif_frames = []
    writer = imageio_ffmpeg.write_frames(
        str(mp4_path), (width, height), fps=fps, codec="libx264", pix_fmt_in="rgb24",
        pix_fmt_out="yuv420p",
        output_params=["-crf", "26", "-preset", "slow", "-movflags", "+faststart"])
    writer.send(None)
    try:
        for k in ticks:
            th, th_ref, th_float = run["theta_rad"][k], run["theta_ref_rad"][k], reference["theta_rad"][k]
            target.set_xy(_link_outline(th_ref, COMMAND_HALF_WIDTH_M))
            shadow.set_xy(_link_outline(th_float, SHADOW_HALF_WIDTH_M))
            arm.set_xy(_link_outline(th, ARM_HALF_WIDTH_M))
            readout.set_text(f"t = {t[k]:5.3f} s   {_phase_name(t[k], params)}\n"
                             f"command  {math.degrees(th_ref):7.3f} deg\n"
                             f"{run.config:<8s} {math.degrees(th):7.3f} deg\n"
                             f"float    {math.degrees(th_float):7.3f} deg")
            cursor.set_xdata([t[k], t[k]])
            dot.set_data([t[k]], [run["iq_fb_a"][k]])
            canvas.draw()
            frame = np.asarray(canvas.buffer_rgba())[:, :, :3]
            writer.send(np.ascontiguousarray(frame))
            gif_frames.append(Image.fromarray(frame).resize((width * 3 // 4, height * 3 // 4),
                                                            Image.LANCZOS))
    finally:
        writer.close()

    palette = gif_frames[len(gif_frames) // 2].quantize(colors=64, method=Image.Quantize.MEDIANCUT)
    quantised = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in gif_frames]
    quantised[0].save(gif_path, save_all=True, append_images=quantised[1:],
                      duration=round(1000 / fps), loop=0, optimize=True)
    return {"frames": n_frames, "fps": fps, "playback_speed": params.animation_playback_speed,
            "video_size_px": [width, height], "gif_size_px": [width * 3 // 4, height * 3 // 4],
            "mp4_bytes": mp4_path.stat().st_size, "gif_bytes": gif_path.stat().st_size}
