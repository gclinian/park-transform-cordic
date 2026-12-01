#!/usr/bin/env python3
"""Gate-level netlists of park_core at the common clock, with the flow of syn/.

    python syn/gls/netlists.py [CONFIG ...] [--jobs N]

CONFIG defaults to glslib.TRACK_CONFIGS: the manifest's default
configurations, rfold14, rpipe14 and the HOLD_COEF = 0 variants fold14-hold0
and rfold14-hold0 (syn/run_synth.py's variant names).  Each one is
synthesised by syn/dc_synth.tcl at the common clock period of
results/synth/campaigns.csv with WRITE_NETLIST=1.  The runs go through
syn/run_synth.py's own job runner, so the RTL snapshot, the dc_shell command
line and every setting are those of the synthesis campaigns; the run
directories are build/syn/gls-netlists/<config>_<period>ps/ and hold
park_core.v, park_core.sdf, park_core.sdc and the reports.  A finished run is
reused while the RTL is unchanged.

The rerun is then compared with the committed synthesis result of the same
configuration and period (results/synth/synth_summary.csv, campaign common,
or campaign hold for a -hold0 variant): area by class, cell and flip-flop
counts, worst slack and critical path, DC's vectorless power estimate and the
SHA-256 of the netlist without its date line, each parsed by
syn/parse_reports.py exactly as for the committed table, plus the SHA-256 of
every RTL file synthesised (results/synth/rtl_sources.csv, same campaign).
Output: results/gls/netlist_check.csv (one row per configuration and
quantity, failing rows kept) and results/gls/netlists_record.json.
"""
from __future__ import annotations

import argparse
import json
import shutil

import glslib
from parkfx import Config

# Columns of results/synth/synth_summary.csv that a rerun must reproduce.
COMPARED = (
    "area_total_cell_um2", "area_comb_excl_bufinv_um2", "area_bufinv_um2", "area_seq_um2",
    "ff_count", "total_cells", "worst_slack_ns", "met", "crit_start", "crit_end",
    "est_power_dynamic_uw", "est_power_leakage_uw", "netlist_sha256",
)


def run_dc(configs: list[Config], period_ps: int, jobs: int) -> None:
    """Synthesise ``configs`` at ``period_ps`` with netlist output (reuses finished runs)."""
    import run_synth
    manifest = glslib.manifest()
    camp_dir = run_synth.prepare_campaign_dir(glslib.NETLIST_CAMPAIGN, glslib.ROOT, fresh=False)
    stats = run_synth.CampaignStats(jobs)
    work = [run_synth.make_job(glslib.NETLIST_CAMPAIGN, camp_dir, glslib.manifest_row(cfg),
                               period_ps, True) for cfg in configs]
    run_synth.run_jobs(work, manifest, camp_dir / "rtl_snapshot", stats)
    if stats.failed:
        raise SystemExit(f"Design Compiler failed for {', '.join(stats.failed)}")


def rtl_hashes_row(cfg: Config, campaign: str) -> dict[str, str]:
    """RTL files of the rerun's snapshot against those of the committed campaign."""
    snapshot = glslib.netlist_campaign_dir() / "rtl_snapshot" / "hashes.json"
    rerun = json.loads(snapshot.read_text())
    committed = glslib.synth_rtl(campaign)
    return {"config": cfg.name, "quantity": "rtl_sha256",
            "committed": f"{len(committed)} files", "rerun": f"{len(rerun)} files",
            "equal": "yes" if committed and rerun == committed else "no"}


def check_rows(cfg: Config, period_ps: int) -> list[dict[str, str]]:
    """One row per compared quantity; ``equal`` is an exact text comparison.
    The first row, ``synth_campaign``, names the committed campaign compared with."""
    import parse_reports
    rerun = parse_reports.summarize_run(glslib.netlist_dir(cfg, period_ps), "common", glslib.manifest())
    committed = glslib.committed_synthesis_row(cfg, period_ps)
    campaign = committed["campaign"] if committed else ""
    rows = [{"config": cfg.name, "quantity": "synth_campaign", "committed": campaign,
             "rerun": glslib.NETLIST_CAMPAIGN, "equal": "yes" if committed else "not committed"},
            rtl_hashes_row(cfg, campaign or "common")]
    for column in COMPARED:
        old = committed[column] if committed else ""
        new = str(rerun[column])
        rows.append({"config": cfg.name, "quantity": column, "committed": old, "rerun": new,
                     "equal": ("yes" if old == new else "no") if committed else "not committed"})
    return rows


def record(configs: list[Config], period_ps: int) -> dict:
    first = glslib.netlist_dir(configs[0], period_ps)
    argv = json.loads((first / "command.json").read_text())["argv"]
    info = dict(line.split("=", 1) for line in (first / "run_info.txt").read_text().splitlines())
    return {
        "step": "netlists",
        "period_ps": period_ps,
        "configs": {cfg.name: glslib.manifest_row(cfg) for cfg in configs},
        "dc_version": info["dc_version"],
        "library": info["library"],
        "dc_command_first_config": glslib.scrub(" ".join(argv)),
        "run_directory": f"build/syn/{glslib.NETLIST_CAMPAIGN}/<config>_{period_ps}ps",
        "committed_reference": "results/synth/synth_summary.csv (campaign common; campaign hold "
                               "for the -hold0 variants), results/synth/rtl_sources.csv (same campaign)",
        "synth_files_sha256": {rel: glslib.sha256_file(glslib.ROOT / rel) for rel in
                               ("results/synth/synth_summary.csv", "results/synth/rtl_sources.csv",
                                "results/synth/campaigns.csv")},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("configs", nargs="*", help="configuration names (default: glslib.TRACK_CONFIGS)")
    parser.add_argument("--jobs", type=int, default=8, help="concurrent dc_shell runs")
    args = parser.parse_args()
    if shutil.which("dc_shell") is None:
        raise SystemExit("dc_shell is not on PATH (source env.sh)")
    configs = sorted(glslib.select_configs(args.configs), key=glslib.config_order)
    period_ps = glslib.common_period_ps()
    run_dc(configs, period_ps, args.jobs)
    rows = [row for cfg in configs for row in check_rows(cfg, period_ps)]
    out = glslib.RESULTS / "netlist_check.csv"
    glslib.write_csv(out, rows)
    glslib.write_json(glslib.RESULTS / "netlists_record.json", record(configs, period_ps))
    glslib.assert_clean([out, glslib.RESULTS / "netlists_record.json"])
    differing = [f"{r['config']}:{r['quantity']}" for r in rows if r["equal"] == "no"]
    print(f"{len(configs)} netlists at {period_ps} ps; "
          + (f"differ from the committed synthesis: {', '.join(differing)}" if differing
             else "every compared quantity equals the committed synthesis result"))


if __name__ == "__main__":
    main()
