"""Labelled waveforms of the cycle experiment (SPEC.md section 3, "Cycle behavior").

    python -m experiments.waveform                  # simulate, extract, draw
    python -m experiments.waveform --configs fold14 # rerun one, keep the others
    python -m experiments.waveform --from-extract   # redraw from the committed extracts

The scenario is the start of the cycle measurement stream: the same commands
(``experiments.cycle.commands``) and the same first requests
(``experiments.cycle.stimulus`` draws one request after another, so the first
four do not depend on the burst length), with a burst of three: a reset, one
isolated request, a drain, two idle edges, three requests offered on every
cycle, a drain.  Its transfers are therefore the first ``A`` and ``O`` lines of
``results/cycle/events/<config>_vcs.log``.  Each configuration named (default:
the five designs of ``experiments.cycle.designs``, the manifest defaults and
their rotator counterparts, and ``UNROLLED_EXAMPLE``, a folded core whose
counter advances two micro-rotations per clock) runs it twice with a VCD
dump: on Xcelium, whose
``$dumpvars`` includes unpacked arrays such as the pipeline valid bits
``vld[k]`` (VCS leaves unpacked arrays out of a VCD unless compiled with
``+memcbk``, which the shared harness does not use), and on VCS as a
cross-check.  The two runs must produce the same event log
and the same value of every shared design signal at every edge.

``experiments.waveform_vcd`` reduces the drawing run's VCD to one value per
edge for the interface and the core's control signals and checks edge
numbering and transfers against the event log; ``experiments.waveform_plot``
draws the diagrams.  The VCDs themselves stay in ``build/cycle/``.  A run
replaces the extracts of the configurations it names and keeps the others of
the manifest; the figures and tables cover every extract present.  The II after
start-up quoted in the figures comes from ``cycle.csv`` (run
``experiments.cycle`` first).

Writes ``results/cycle/``:

    waveform/<config>.csv    every drawn signal at every edge (x = unknown)
    waveform/<config>.json   signals, events, commands, simulators, cross-check
    waveform_<config>.png    one labelled timing diagram per configuration
    waveform_compare.png     the five designs on one edge axis
    waveform.csv, .md        measured latency, II and stall edges, cross-check results
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

import rtlsim
from experiments import cycle
from experiments import cycle_metrics as cm
from experiments import cycle_record as rec
from experiments import cycle_style as st
from experiments import waveform_plot as wp
from experiments import waveform_vcd as wv
from experiments.cycle_markdown import spread, table
from parkfx import Config, load_manifest

OUT_DIR = rec.ROOT / "results" / "cycle"
EXTRACT_DIR = OUT_DIR / "waveform"
SUMMARY_PATH = OUT_DIR / "waveform.csv"
MD_PATH = OUT_DIR / "waveform.md"
VCD_DIR = rec.ROOT / "build" / "cycle"
DRAW_SIM, CHECK_SIM = "xrun", "vcs"
BURST = 3
# The unrolled example: the folded CORDIC of the default precision with two
# micro-rotations per clock (docs/DESIGN.md 9.1), whose counter steps once per
# two micro-rotations.
UNROLLED_EXAMPLE = Config("fold", n_iter=14, unroll=2).name


def default_configs() -> list[str]:
    return [*cycle.designs(), UNROLLED_EXAMPLE]


def scenario(burst: int) -> list[tuple]:
    seed = int(cycle.manifest()["seeds"][cycle.SEED_KEY])
    return cycle.commands(cycle.stimulus(burst + 1, seed))


# --------------------------------------------------------------------------
# Simulation and extraction
# --------------------------------------------------------------------------

def simulate(cfg: Config, sim: str, cmds: list[tuple]) -> tuple[list[rtlsim.Event], wv.Vcd]:
    path = VCD_DIR / f"{cfg.name}_{sim}.vcd"
    path.parent.mkdir(parents=True, exist_ok=True)
    events = cycle.run_batch(cfg, cmds, sim, vcd=path)
    return events, wv.parse(path.read_text())


def cross_check(events: list, vcd: wv.Vcd, ref_events: list, ref_vcd: wv.Vcd) -> dict:
    """Same event log and same samples of every shared design signal."""
    last = events[-1].cycle
    same_events = [str(e) for e in events] == [str(e) for e in ref_events]
    shared, edges, differ = wv.compare(vcd, ref_vcd, last) if same_events else (0, 0, [])
    return {"events_identical": same_events, "signals_compared": shared,
            "edges_compared": edges, "signals_differing": differ}


def measure(cfg: Config, cmds: list[tuple], sim: str, check_sim: str) -> tuple[dict, wv.Extract]:
    """Simulate on both simulators, extract, cross-check: the record and the extract."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(lambda s: simulate(cfg, s, cmds), (sim, check_sim)))
    (events, vcd), (ref_events, ref_vcd) = runs
    extract = wv.extract(vcd, events, events[-1].cycle, datapath=cfg.has_datapath)
    return {
        "config": cfg.name, "arch": cfg.arch, "parameter_set": cfg.defines,
        "sim": sim, "simulator": rtlsim.simulator_version(sim),
        "compile_command": rec.compile_command(cfg, sim),
        "run_command": rec.run_command_template(sim, vcd=True),
        "sources_sha256": rec.sources_sha256(),
        "vcd": f"build/cycle/{cfg.name}_{sim}.vcd (not committed)",
        "commands": [rtlsim.format_command(c) for c in cmds],
        "events": [str(e) for e in events],
        "first_edge_ps": extract.first_edge_ps, "period_ps": extract.period_ps,
        "extract_checks": "edge k = k-th rising clk edge = testbench edge counter; no drawn "
                          "signal changes between edges; transfer edges and fields equal "
                          "the event log",
        "signals": [asdict(s) for s in extract.signals],
        "cross_check": {"sim": check_sim, "simulator": rtlsim.simulator_version(check_sim),
                        **cross_check(events, vcd, ref_events, ref_vcd)},
    }, extract


def write_extract(record: dict, extract: wv.Extract) -> None:
    name = record["config"]
    labels = [s.label for s in extract.signals]
    edges = len(extract.values[labels[0]])
    rows = [{"edge": str(k), **{lab: "x" if extract.values[lab][k] is None
                                 else str(extract.values[lab][k]) for lab in labels}}
            for k in range(edges)]
    rec.write_csv(EXTRACT_DIR / f"{name}.csv", ["edge", *labels], rows)
    rec.write_json(EXTRACT_DIR / f"{name}.json", record)


# --------------------------------------------------------------------------
# Loading and summarising
# --------------------------------------------------------------------------

def after_startup(name: str) -> wp.AfterStartup | None:
    """II after start-up of ``name`` in the long run (reference rows of cycle.csv)."""
    reference = json.loads(cycle.RECORD_PATH.read_text())["reference_simulator"]
    for r in rec.read_csv(cycle.CSV_PATH):
        if r["config"] == name and r["sim"] == reference and r["measured_ii_steady_max"]:
            return wp.AfterStartup(spread(r["measured_ii_steady_min"], r["measured_ii_steady_max"]),
                                   int(r["burst_requests"]), f"cycle.csv, {r['simulator']}")
    return None


def load_wave(name: str) -> tuple[dict, wp.Wave]:
    record = json.loads((EXTRACT_DIR / f"{name}.json").read_text())
    rows = rec.read_csv(EXTRACT_DIR / f"{name}.csv")
    signals = [wv.SignalSpec(**s) for s in record["signals"]]
    values = {s.label: [None if r[s.label] == "x" else int(r[s.label]) for r in rows]
              for s in signals}
    events = rtlsim.parse_events(record["events"])
    return record, wp.Wave(Config.from_name(name), record["simulator"], signals, values,
                           wp.transactions(events), after_startup(name))


def ready_low_edges(wave: wp.Wave) -> list[int]:
    """Edges with ``in_ready`` low between consecutive burst acceptances."""
    ready = wave.values["in_ready"]
    burst = wave.transactions[1:]
    return [sum(1 for k in range(a.accept + 1, b.accept) if ready[k] == 0)
            for a, b in zip(burst, burst[1:])]


SUMMARY_COLUMNS = {
    "config": "configuration",
    "arch": "architecture family",
    "sim": "simulator of the drawn waveform",
    "simulator": "its version",
    "edges": "edges in the waveform (0 .. last)",
    "transactions": "requests (1 isolated + burst)",
    "measured_latency_isolated": "output edge - input edge of the isolated request",
    "measured_ii_startup": "accept interval of the first two burst requests (a start-up "
                           "interval: it begins before the first burst output)",
    "measured_ii_after_startup_long_run": "II after start-up in the long run of the same "
                                          "configuration (cycle.csv measured_ii_steady_min.."
                                          "max, reference simulator)",
    "measured_burst_duration": "last burst output edge - first burst input edge",
    "measured_ready_low_edges_min": "fewest edges with in_ready low between consecutive burst "
                                    "acceptances",
    "measured_ready_low_edges_max": "most edges with in_ready low between consecutive burst "
                                    "acceptances",
    "design_latency": "parkfx.Config.latency",
    "design_ii": "parkfx.Config.ii",
    "check_vs_design": "measured latency and II equal the design values",
    "xcheck_simulator": "cross-check simulator",
    "check_xcheck_events": "cross-check event log identical",
    "xcheck_signals_compared": "design signals present in both waveforms",
    "xcheck_edges_compared": "edges compared",
    "check_xcheck_waveform": "every shared signal has the same value at every edge",
    "figure": "timing diagram",
    "measured_rotation_cycles_min": "fewest rotation cycles of a request in the waveform: "
                                    "edges after its acceptance with busy high (folded), or "
                                    "edge at which the last rotation stage's valid is high - "
                                    "acceptance - 1 (pipelined); empty without rotation",
    "measured_rotation_cycles_max": "most rotation cycles of a request in the waveform",
    "design_rotation_cycles": "C = ceil(N_ITER / UNROLL) (parkfx.Config.rotation_cycles)",
    "check_rotation_cycles": "measured rotation cycles = C for every request (n/a without "
                             "rotation)",
}


def summary_row(record: dict, wave: wp.Wave) -> dict[str, str]:
    n = wp.cycle_numbers(wave.transactions)
    low = ready_low_edges(wave)
    xc = record["cross_check"]
    cfg = wave.cfg
    return {
        "config": cfg.name, "arch": cfg.arch, "sim": record["sim"],
        "simulator": record["simulator"], "edges": str(wave.last_edge + 1),
        "transactions": str(len(wave.transactions)),
        "measured_latency_isolated": str(n["latency"]), "measured_ii_startup": str(n["ii"]),
        "measured_ii_after_startup_long_run": wave.after_startup.ii if wave.after_startup else "",
        "measured_burst_duration": str(n["duration"]),
        "measured_ready_low_edges_min": str(min(low)), "measured_ready_low_edges_max": str(max(low)),
        "design_latency": str(cfg.latency), "design_ii": str(cfg.ii),
        "check_vs_design": cm.PASS if (n["latency"], n["ii"]) == (cfg.latency, cfg.ii) else cm.FAIL,
        "xcheck_simulator": xc["simulator"],
        "check_xcheck_events": cm.PASS if xc["events_identical"] else cm.FAIL,
        "xcheck_signals_compared": str(xc["signals_compared"]),
        "xcheck_edges_compared": str(xc["edges_compared"]),
        "check_xcheck_waveform": cm.PASS if xc["events_identical"] and not xc["signals_differing"]
                                 else cm.FAIL,
        "figure": f"waveform_{cfg.name}.png",
        **rotation_cells(wave),
    }


def rotation_cells(wave: wp.Wave) -> dict[str, str]:
    cycles = wp.rotation_cycles(wave)
    design = wave.cfg.rotation_cycles
    if cycles is None:
        return {"measured_rotation_cycles_min": "", "measured_rotation_cycles_max": "",
                "design_rotation_cycles": str(design),
                "check_rotation_cycles": cm.NOT_APPLICABLE if design == 0 else cm.FAIL}
    return {"measured_rotation_cycles_min": str(min(cycles)),
            "measured_rotation_cycles_max": str(max(cycles)),
            "design_rotation_cycles": str(design),
            "check_rotation_cycles": cm.PASS if set(cycles) == {design} else cm.FAIL}


def summary_table(rows: list[dict[str, str]]) -> str:
    headers = ["Config", "Drawn on", "Latency, measured", "Rotation cycles, measured",
               "II at start-up, measured",
               "II after start-up, measured in the long run (cycle.csv)",
               "in_ready low between burst acceptances (edges)", "Latency / C / II, design",
               "Cross-check", "Same events", "Same waveform (signals x edges)"]
    body = [[r["config"], r["simulator"], r["measured_latency_isolated"],
             spread(r["measured_rotation_cycles_min"], r["measured_rotation_cycles_max"]),
             r["measured_ii_startup"], r["measured_ii_after_startup_long_run"] or "–",
             spread(r["measured_ready_low_edges_min"], r["measured_ready_low_edges_max"]),
             f"{r['design_latency']} / {r['design_rotation_cycles']} / {r['design_ii']}",
             r["xcheck_simulator"], r["check_xcheck_events"],
             f"{r['check_xcheck_waveform']} ({r['xcheck_signals_compared']} x "
             f"{r['xcheck_edges_compared']})"] for r in rows]
    return table(headers, body, [False, False, True, True, True, True, True, True, False, False,
                                 False])


def compared(names: list[str]) -> list[str]:
    """The configurations of the comparison figure: the five designs among
    ``names`` (all of ``names`` when none of them is one)."""
    five = [n for n in cycle.designs() if n in names]
    return five or names


def draw(names: list[str]) -> list[dict[str, str]]:
    loaded = [load_wave(name) for name in names]
    for _, wave in loaded:
        st.save(wp.single_figure(wave), OUT_DIR / f"waveform_{wave.cfg.name}.png")
    waves = {wave.cfg.name: wave for _, wave in loaded}
    st.save(wp.comparison_figure([waves[n] for n in compared(names)]),
            OUT_DIR / "waveform_compare.png")
    rows = [summary_row(record, wave) for record, wave in loaded]
    rec.write_csv(SUMMARY_PATH, list(SUMMARY_COLUMNS), rows)
    rec.write_text(MD_PATH, "# Waveform runs: measured cycle numbers and cross-check\n\n"
                   "Generated by `python -m experiments.waveform` from `waveform.csv`.\n\n"
                   + summary_table(rows))
    return rows


def drawn_configs(named: list[str]) -> list[str]:
    """The configurations to draw: those named and every manifest configuration
    with an extract on disk, in manifest order (named ones outside it last)."""
    order = [e.config.name for e in load_manifest()]
    wanted = {p.stem for p in EXTRACT_DIR.glob("*.json")} & set(order) | set(named)
    return [n for n in order if n in wanted] + [n for n in dict.fromkeys(named) if n not in order]


def remove_stale(names: list[str]) -> None:
    """Delete extracts and figures of configurations not in ``names``."""
    keep = {f"{n}.{ext}" for n in names for ext in ("csv", "json")}
    for path in sorted(EXTRACT_DIR.glob("*")):
        if path.name not in keep:
            path.unlink()
    figures = {f"waveform_{n}.png" for n in names} | {"waveform_compare.png"}
    for path in sorted(OUT_DIR.glob("waveform_*.png")):
        if path.name not in figures:
            path.unlink()


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m experiments.waveform",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("--configs", nargs="+", metavar="NAME", default=default_configs(),
                        help="configurations to simulate and extract (default: "
                             f"{' '.join(default_configs())}); extracts of other manifest "
                             "configurations are kept")
    parser.add_argument("--sim", choices=rtlsim.SIMULATORS, default=DRAW_SIM,
                        help=f"simulator of the drawn waveform (default {DRAW_SIM})")
    parser.add_argument("--xcheck-sim", choices=rtlsim.SIMULATORS, default=CHECK_SIM,
                        help=f"cross-check simulator (default {CHECK_SIM})")
    parser.add_argument("--burst", type=int, default=BURST,
                        help=f"requests in the burst (at least 2; default {BURST})")
    parser.add_argument("--from-extract", action="store_true",
                        help="only redraw from results/cycle/waveform/ (no simulator needed)")
    args = parser.parse_args(argv)
    if args.burst < 2:
        parser.error("--burst must be at least 2 (the II needs two burst requests)")
    if args.sim == args.xcheck_sim:
        parser.error("--xcheck-sim must differ from --sim")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.from_extract:
        missing = [n for n in args.configs if not (EXTRACT_DIR / f"{n}.json").is_file()]
        if missing:
            raise SystemExit(f"no extract in {rec.relative(EXTRACT_DIR)} for {', '.join(missing)}")
    else:
        cmds = scenario(args.burst)
        configs = [Config.from_name(n) for n in args.configs]
        # two simulators per configuration: about cycle.JOBS processes at once
        with ThreadPoolExecutor(max_workers=max(1, cycle.JOBS // 2)) as pool:
            done = list(pool.map(lambda c: measure(c, cmds, args.sim, args.xcheck_sim), configs))
        for record, extract in done:
            write_extract(record, extract)
    names = drawn_configs(args.configs)
    remove_stale(names)
    rows = draw(names)
    failed = [r["config"] for r in rows if any(r[k] == cm.FAIL for k in r if k.startswith("check_"))]
    print(f"{len(rows)} waveforms drawn; failed checks: {', '.join(failed) or 'none'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
