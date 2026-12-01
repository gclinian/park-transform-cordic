"""Typed view of the frozen demo parameters in ``params/robot.json``.

Every run loads the same file through :func:`load_params`, so the float
reference, the quantised runs and the fault-injection run cannot drift apart.
Variants used by checks (a different RK4 sub-step count for the step-halving
check, a lower DC bus or disabled anti-windup for the limiter exercise) are
derived from the loaded parameters by the ``with_*`` / ``without_*`` helpers
at the end of this module and are recorded as such in the results.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PARAMS_PATH = REPO_ROOT / "params" / "robot.json"


@dataclass(frozen=True)
class MotorArm:
    """Surface PMSM (Ld = Lq) directly driving one rigid link."""
    pole_pairs: int
    resistance_ohm: float
    inductance_h: float
    flux_linkage_wb: float
    inertia_kg_m2: float
    damping_nm_s_per_rad: float
    link_mass_kg: float
    com_distance_m: float
    gravity_m_s2: float

    @property
    def torque_constant(self) -> float:
        """N m per ampere of i_q for the amplitude-invariant Park convention."""
        return 1.5 * self.pole_pairs * self.flux_linkage_wb

    @property
    def gravity_torque_max(self) -> float:
        """m g l: gravity torque with the link horizontal, N m."""
        return self.link_mass_kg * self.gravity_m_s2 * self.com_distance_m


@dataclass(frozen=True)
class Drive:
    dc_bus_v: float
    voltage_limit_v: float
    current_limit_a: float
    current_base_a: float
    voltage_base_v: float


@dataclass(frozen=True)
class Timing:
    sample_rate_hz: float
    command_delay_ticks: int
    substeps: int
    budget_ticks: int

    @property
    def period_s(self) -> float:
        return 1.0 / self.sample_rate_hz

    @property
    def budget_s(self) -> float:
        """Time allowed for the forward + inverse transform pair of one tick."""
        return self.budget_ticks * self.period_s


@dataclass(frozen=True)
class Gains:
    position_kp: float          # A / rad
    position_kd: float          # A s / rad
    current_kp: float           # V / A
    current_ki: float           # V / (A s)
    anti_windup_tracking_s: float
    position_natural_hz: float  # design targets the gains were derived from
    position_damping: float
    current_bandwidth_hz: float


@dataclass(frozen=True)
class TrajectorySpec:
    amplitude_rad: float
    lift_start_s: float
    lift_duration_s: float
    return_start_s: float
    return_duration_s: float
    duration_s: float


@dataclass(frozen=True)
class Criteria:
    peak_tracking_error_rad: float
    lift_window_s: tuple[float, float]
    lift_tolerance_rad: float
    return_window_s: tuple[float, float]
    return_tolerance_rad: float
    model_theta_peak_rad: float
    model_iq_peak_a: float
    convergence_theta_peak_rad: float


@dataclass(frozen=True)
class LimiterExercise:
    """Float-model scenarios that drive the current and voltage limits."""
    step_amplitude_rad: float
    step_duration_s: float
    reduced_dc_bus_v: float
    reduced_bus_duration_s: float


@dataclass(frozen=True)
class ClockAssumption:
    """A clock frequency under which cycle counts are converted to time.

    ``kind`` is ``"assumed"`` (fixed ``frequency_hz``) or ``"achieved"`` (read
    per configuration from the synthesis summary CSV under ``source``: the
    highest ``frequency_column`` value among the configuration's rows whose
    ``timing_met_column`` equals ``timing_met_value``; times use those rows'
    ``period_column`` when it is declared).
    """
    name: str
    kind: str
    frequency_hz: float | None = None
    source: str | None = None
    config_column: str | None = None
    frequency_column: str | None = None
    frequency_scale_hz: float | None = None
    timing_met_column: str | None = None
    timing_met_value: str | None = None
    # The clock period of the same rows, as synthesised: times are computed
    # from it, because the frequency column is rounded to 0.1 MHz.
    period_column: str | None = None


@dataclass(frozen=True)
class RobotParams:
    motor: MotorArm
    drive: Drive
    timing: Timing
    gains: Gains
    trajectory: TrajectorySpec
    criteria: Criteria
    limiter_exercise: LimiterExercise
    fault_config: str
    fault_duration_s: float
    default_configs: tuple[str, ...]
    animation_config: str
    animation_fps: int
    animation_playback_speed: float
    clocks: tuple[ClockAssumption, ...]
    source: Path

    @property
    def ticks(self) -> int:
        """Controller ticks in a full-length run."""
        return round(self.trajectory.duration_s * self.timing.sample_rate_hz)


def load_params(path: Path | str = PARAMS_PATH) -> RobotParams:
    path = Path(path)
    with open(path) as f:
        raw = json.load(f)

    m, d, t, g, tr, c, lim = (raw[k] for k in ("motor_arm", "drive", "timing", "gains",
                                               "trajectory", "criteria", "limiter_exercise"))
    drive = Drive(
        dc_bus_v=d["dc_bus_v"],
        voltage_limit_v=d["voltage_vector_limit_v"],
        current_limit_a=d["current_reference_limit_a"],
        current_base_a=d["current_base_a"],
        voltage_base_v=d["voltage_base_v"],
    )
    if not math.isclose(drive.voltage_limit_v, drive.dc_bus_v / math.sqrt(3), rel_tol=1e-12):
        raise ValueError("voltage_vector_limit_v must equal dc_bus_v / sqrt(3)")

    deg = math.radians
    params = RobotParams(
        motor=MotorArm(
            pole_pairs=m["pole_pairs"],
            resistance_ohm=m["resistance_ohm"],
            inductance_h=m["inductance_h"],
            flux_linkage_wb=m["flux_linkage_wb"],
            inertia_kg_m2=m["inertia_kg_m2"],
            damping_nm_s_per_rad=m["viscous_damping_nm_s_per_rad"],
            link_mass_kg=m["link_mass_kg"],
            com_distance_m=m["com_distance_m"],
            gravity_m_s2=m["gravity_m_s2"],
        ),
        drive=drive,
        timing=Timing(
            sample_rate_hz=t["sample_rate_hz"],
            command_delay_ticks=t["command_delay_ticks"],
            substeps=t["rk4_substeps_per_tick"],
            budget_ticks=t["transform_budget_ticks"],
        ),
        gains=Gains(
            position_kp=g["position_kp_a_per_rad"],
            position_kd=g["position_kd_a_s_per_rad"],
            current_kp=g["current_kp_v_per_a"],
            current_ki=g["current_ki_v_per_a_s"],
            anti_windup_tracking_s=g["anti_windup_tracking_s"],
            position_natural_hz=g["design"]["position_natural_frequency_hz"],
            position_damping=g["design"]["position_damping_ratio"],
            current_bandwidth_hz=g["design"]["current_bandwidth_hz"],
        ),
        trajectory=TrajectorySpec(
            amplitude_rad=deg(tr["lift_amplitude_deg"]),
            lift_start_s=tr["lift_start_s"],
            lift_duration_s=tr["lift_duration_s"],
            return_start_s=tr["return_start_s"],
            return_duration_s=tr["return_duration_s"],
            duration_s=tr["duration_s"],
        ),
        criteria=Criteria(
            peak_tracking_error_rad=deg(c["peak_tracking_error_deg"]),
            lift_window_s=tuple(c["lift_window_s"]),
            lift_tolerance_rad=deg(c["lift_tolerance_deg"]),
            return_window_s=tuple(c["return_window_s"]),
            return_tolerance_rad=deg(c["return_tolerance_deg"]),
            model_theta_peak_rad=deg(c["model_deviation_from_float"]["theta_peak_deg"]),
            model_iq_peak_a=c["model_deviation_from_float"]["iq_peak_a"],
            convergence_theta_peak_rad=deg(c["convergence_theta_peak_deg"]),
        ),
        limiter_exercise=LimiterExercise(
            step_amplitude_rad=deg(lim["step_amplitude_deg"]),
            step_duration_s=lim["step_duration_s"],
            reduced_dc_bus_v=lim["reduced_dc_bus_v"],
            reduced_bus_duration_s=lim["reduced_bus_duration_s"],
        ),
        fault_config=raw["fault_injection"]["config"],
        fault_duration_s=raw["fault_injection"]["duration_s"],
        default_configs=tuple(raw["demo"]["default_configs"]),
        animation_config=raw["demo"]["animation_config"],
        animation_fps=raw["demo"]["animation_fps"],
        animation_playback_speed=raw["demo"]["animation_playback_speed"],
        clocks=tuple(ClockAssumption(**{k: v for k, v in clk.items() if k != "note"})
                     for clk in raw["clocks"]),
        source=path,
    )
    if params.timing.command_delay_ticks < 0 or params.timing.substeps < 1:
        raise ValueError("command_delay_ticks must be >= 0 and rk4_substeps_per_tick >= 1")
    return params


def with_substeps(params: RobotParams, substeps: int) -> RobotParams:
    """Copy of ``params`` with a different RK4 sub-step count (convergence check)."""
    return replace(params, timing=replace(params.timing, substeps=substeps))


def with_dc_bus(params: RobotParams, dc_bus_v: float) -> RobotParams:
    """Copy of ``params`` with another DC bus and its vector limit ``dc_bus_v / sqrt(3)``."""
    return replace(params, drive=replace(params.drive, dc_bus_v=dc_bus_v,
                                         voltage_limit_v=dc_bus_v / math.sqrt(3)))


def without_anti_windup(params: RobotParams) -> RobotParams:
    """Copy of ``params`` whose current PI has no back-calculation: an infinite
    tracking time constant makes the tracking gain ``Ts / T_t`` zero."""
    return replace(params, gains=replace(params.gains, anti_windup_tracking_s=math.inf))
