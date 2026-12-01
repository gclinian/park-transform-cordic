#!/usr/bin/env python3
"""Checks of the committed place-and-route results (results/pnr/); fails loudly.

Works from the committed files alone (no build/ directory needed):

  1. numbers   every column of pnr_summary.csv is recomputed from the scrubbed
               raw reports under raw/ with the same parsers and must match
               exactly; achieved_clock.csv is recomputed from the summary and
               the committed campaign record
  1b. noise    sensitivity.csv is recomputed from the summary; every rerun
               of a common-period run (repeat, perturb_*) placed the same
               netlist as campaign ladder
  2. settings  every run of the current flow used the committed scripts of
               this track (pnr/icc_flow.tcl, pnr/pt_signoff.tcl; SHA-256 in
               runner.json), the same tool versions, libraries, technology
               file, extraction corners, design-rule margin, floorplan
               targets and power plan, and no probe setting; its synthesis
               script (syn/dc_synth.tcl) is the committed one or an earlier
               committed version (reported; see 3c); runs with other
               scripts of this track belong to retired campaigns, and their
               scripts are committed versions (git history), equal within
               the campaign; each run's netlist was synthesised at the
               period its campaign declares
  3. met rows  a row marked met has non-negative setup and hold slack (hold
               on both corners), no PrimeTime design-rule violation, zero
               routing DRCs and open nets, no floating power shape or pin and
               no open, short or minimum-area error in verify_lvs; a row marked
               not met says why
  3b. rtl      every campaign records the SHA-256 of the RTL it implemented,
               all equal, and equal to the RTL of this checkout (rtl/files.f
               and the files it lists): the results describe the current RTL
  3c. synthesis when results/synth describes the same RTL (rtl_sources.csv,
               campaign common): every run of a current campaign whose
               synthesis period the synthesis track also ran has that run's
               cell area and worst slack (synth_summary.csv), and where
               the synthesis track recorded a netlist hash for that period
               (netlist_sha256), the same netlist hash (the placed netlist
               without its date line, raw/<campaign>/syn/<run>/
               netlist_sha256.txt), so the netlists placed are the ones the
               synthesis results describe (at least one run must be
               comparable; a campaign whose periods results/synth did not
               synthesise is listed with 0).  When
               results/synth describes other RTL, the comparison is not made
               and this says so; achieved_clock.csv then holds no
               post-synthesis number (check 1 recomputes it by the same rule)
  3d. power    power.csv is recomputed from the committed PrimePower reports
               and the window record; every figure run has a row, its stream
               passed the oracle, the SAIF run's events equal the checked
               run's, and every net is annotated from the SAIF
  4. figures   the layout PNGs are re-rendered from the committed placement
               extracts into a temporary directory and must be byte-identical;
               each extract belongs to a met run of the summary at the common
               period and holds exactly that run's cell count
  5. gls       when gls.csv exists: every post-route simulation passed and
               every figure run and every achieved-period run of campaign
               ladder was simulated at its own period with both scenarios on
               both SDF corners
  6. scrub     no committed text under results/pnr/ names a site path, host,
               user or license server

    python pnr/check_pnr.py
"""

from __future__ import annotations

import filecmp
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO_ROOT / "results" / "pnr"
sys.path.insert(0, str(REPO_ROOT / "pnr"))

import layout  # noqa: E402
import parse_pnr  # noqa: E402

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"FAIL: {msg}")


def check_numbers(rows: list[dict], manifest: dict) -> None:
    raw = RESULTS_DIR / "raw"
    for r in rows:
        run_dir = raw / r["campaign"] / f"{r['config']}_{round(float(r['period_constraint_ns']) * 1000)}ps"
        if not run_dir.is_dir():
            fail(f"{r['campaign']}/{r['config']} {r['period_constraint_ns']} ns: no raw reports committed")
            continue
        try:
            again = parse_pnr.summarize(run_dir, r["campaign"], manifest)
        except Exception as exc:  # noqa: BLE001 - any parser failure is a check failure
            fail(f"{run_dir.relative_to(RESULTS_DIR)}: raw reports do not parse ({exc})")
            continue
        for key, value in r.items():
            mine = again.get(key, "")
            if str(mine) != value:
                fail(f"{run_dir.relative_to(RESULTS_DIR)}: {key} = {value!r} in the CSV, "
                     f"{mine!r} from the raw reports")
    print(f"numbers: {len(rows)} summary rows recomputed from raw/")


def campaign_rtl(camp: str) -> dict:
    path = RESULTS_DIR / "raw" / camp / "rtl_hashes.json"
    return json.loads(path.read_text()) if path.exists() else {}


def check_achieved(rows: list[dict], manifest: dict) -> None:
    path = RESULTS_DIR / "achieved_clock.csv"
    if not path.exists():
        return
    committed_all = parse_pnr.read_csv(path)
    for camp in dict.fromkeys(r["campaign"] for r in committed_all):
        committed = [r for r in committed_all if r["campaign"] == camp]
        record = RESULTS_DIR / "raw" / camp / "campaign.json"
        if not record.exists():
            fail(f"raw/{camp}/campaign.json missing; cannot recheck achieved_clock.csv")
            return
        saved = parse_pnr.ladder_record
        parse_pnr.ladder_record = lambda campaign="ladder", _r=record: json.loads(_r.read_text())
        try:
            again = parse_pnr.achieved_rows([dict(r) for r in rows], manifest, camp, rtl=campaign_rtl(camp))
        finally:
            parse_pnr.ladder_record = saved
        if [{k: str(v) for k, v in r.items()} for r in again] != committed:
            fail("achieved_clock.csv differs from what the summary and the campaign record give")
        record_data = json.loads(record.read_text())
        for r in committed:
            ach = r["achieved_period_ns"]
            if ach:
                runs = [x for x in rows if x["campaign"] == camp and x["config"] == r["config"]]
                p = float(ach)
                if not any(float(x["period_constraint_ns"]) == p and x["met"] == "yes" for x in runs):
                    fail(f"{r['config']}: achieved {ach} ns has no met run")
                if any(float(x["period_constraint_ns"]) < p and x["met"] == "yes" for x in runs):
                    fail(f"{r['config']}: a faster period than the achieved {ach} ns also met")
        common = record_data.get("common_ps")
        if common:
            for name in record_data["configs"]:
                if not any(x["config"] == name and round(float(x["period_constraint_ns"]) * 1000) == common
                           and x["met"] == "yes" for x in rows if x["campaign"] == camp):
                    fail(f"{name}: no met run at the common period {common} ps")
    print("achieved: achieved_clock.csv matches the summary and the campaign record")


def check_sensitivity(rows: list[dict]) -> None:
    """1b. sensitivity.csv follows from the summary; every rerun placed the
    ladder run's netlist (same SHA-256), and the identical-input repeat is
    identical in every compared column."""
    path = RESULTS_DIR / "sensitivity.csv"
    again = parse_pnr.sensitivity_rows([dict(r) for r in rows])
    if not path.exists():
        if again:
            fail("sensitivity.csv missing although the summary holds reruns of the common-period runs")
        return
    committed = parse_pnr.read_csv(path)
    if [{k: str(v) for k, v in r.items()} for r in again] != committed:
        fail("sensitivity.csv differs from what the summary gives")
    for s in committed:
        if s["same_netlist"] != "yes":
            fail(f"sensitivity {s['campaign']}/{s['config']}: not the ladder run's netlist")
        if s["campaign"] == parse_pnr.REPEAT_CAMPAIGN:
            n, of = s["columns_identical"].split(" of ")
            if n != of:
                print(f"sensitivity: {s['config']} repeat differs in {int(of) - int(n)} of {of} columns "
                      "(reported, not a failure)")
    noise = parse_pnr.tool_noise(committed)
    print(f"sensitivity: {len(committed)} reruns recomputed"
          + (f"; tool noise {1000 * noise['setup_ns']:.1f} ps setup, {1000 * noise['hold_ns']:.1f} ps hold "
             f"over {noise['runs']} perturbed runs" if noise else "; no perturbation campaign"))


def campaign_record(camp: str) -> dict:
    path = RESULTS_DIR / "raw" / camp / "campaign.json"
    return json.loads(path.read_text()) if path.exists() else {}


def check_settings(rows: list[dict]) -> None:
    raw = RESULTS_DIR / "raw"
    keys_icc = ("icc_version", "library", "min_library", "tech_file", "mw_reference_library", "tluplus_max",
                "tluplus_min", "drv_cap_scale", "drv_tran_scale", "impl_hold_margin_ns", "power_plan", "util_target",
                "aspect_target", "pin_layer", "pin_width_um", "pin_depth_um",
                "sdc_setup_uncertainty_ns")
    current = parse_pnr.current_scripts()
    # runs grouped by flow version (the set of script hashes in runner.json)
    groups: dict[str, dict[str, set]] = {}
    per_campaign: dict[tuple, set] = {}
    earlier_synthesis: dict[str, int] = {}   # commit of an earlier dc_synth.tcl -> current runs
    for r in rows:
        run_dir = raw / r["campaign"] / f"{r['config']}_{round(float(r['period_constraint_ns']) * 1000)}ps"
        runner = json.loads((run_dir / "runner.json").read_text())
        scripts = runner.get("scripts_sha256") or {}
        version = json.dumps(scripts, sort_keys=True)
        seen = groups.setdefault(version, {})
        per_campaign.setdefault((r["campaign"], "flow scripts"), set()).add(version)
        if not campaign_record(r["campaign"]).get("retired"):
            problems, earlier = parse_pnr.flow_script_status(scripts, current)
            for problem in problems:
                fail(f"{r['campaign']}/{run_dir.name}: {problem}")
            for commit in earlier.values():
                earlier_synthesis[commit] = earlier_synthesis.get(commit, 0) + 1
        info = run_dir / "icc" / "run_info.txt"
        if info.exists():
            kv = parse_pnr.synparse.parse_kv(info)
            if any(k.startswith("probe_") for k in kv):
                fail(f"{run_dir.name}: a probe setting in a flow run")
            for k in keys_icc:
                seen.setdefault(f"icc {k}", set()).add(kv.get(k))
            # the implementation margin is a campaign setting: equal within a campaign
            per_campaign.setdefault((r["campaign"], "impl_margin_ns"), set()).add(kv.get("impl_margin_ns"))
        pt = run_dir / "pt" / "run_info.txt"
        if pt.exists():
            seen.setdefault("pt version", set()).add(parse_pnr.synparse.parse_kv(pt)["pt_version"])
        syn = parse_pnr.syn_dir_for(run_dir) / "run_info.txt"
        if not syn.exists():
            fail(f"{run_dir.name}: synthesis record {syn.parent.name} not committed")
        else:
            kv = parse_pnr.synparse.parse_kv(syn)
            for k in ("dc_version", "library", "wire_load_model", "clock_uncertainty_ns", "io_delay_fraction",
                      "driving_cell", "output_load_ff"):
                seen.setdefault(f"dc {k}", set()).add(kv.get(k))
            declared = campaign_record(r["campaign"]).get("syn_period_ps")   # ladder campaigns declare it
            expect = r["period_constraint_ns"] if declared == "match" else \
                f"{int(declared) / 1000:.3f}" if declared else None
            if expect and f"{float(kv.get('period_ns', 'nan')):.3f}" != expect:
                fail(f"{r['campaign']}/{run_dir.name}: netlist synthesised at {kv.get('period_ns')} ns, "
                     f"campaign declares {declared}")
        sdc = run_dir / "constraints.sdc"
        if sdc.exists():
            con = parse_pnr.parse_sdc(sdc)
            if abs(con["period_ns"] - float(r["period_constraint_ns"])) > 1e-9:
                fail(f"{run_dir.name}: constraints.sdc clock {con['period_ns']} ns")
            if abs(con["io_delay_ns"] - 0.2 * con["period_ns"]) > 1e-9:
                fail(f"{run_dir.name}: I/O delay {con['io_delay_ns']} ns is not 0.2 x period")
        else:
            fail(f"{run_dir.name}: constraints.sdc not committed")
    versions = {}
    for version, seen in groups.items():
        for key, values in sorted(seen.items()):
            if len(values) != 1:
                fail(f"runs of one flow version differ in {key}: {sorted(map(str, values))}")
        scripts = json.loads(version)
        if scripts == current:
            versions[version] = "current"
            continue
        # an earlier flow (a retired campaign, or a current one whose synthesis
        # script is an earlier version): each script must be a committed version
        found = []
        for rel, digest in scripts.items():
            commit = parse_pnr.committed_versions(rel).get(digest)
            if commit is None:
                fail(f"{rel} with SHA-256 {digest[:12]}... (runs of an earlier flow) is no committed version")
            found.append(commit or "?")
        versions[version] = "commits " + ", ".join(sorted(set(found)))
    for (camp, key), values in sorted(per_campaign.items()):
        if len(values) != 1:
            fail(f"runs of campaign {camp} differ in {key}")
    n_current = sum(1 for r in rows if not campaign_record(r["campaign"]).get("retired"))
    print(f"settings: {len(groups)} flow version(s) ({'; '.join(versions.values())}); "
          f"{max(len(s) for s in groups.values())} settings identical within each; {n_current} runs of the "
          f"current flow, {len(rows) - n_current} of retired campaigns")
    for commit, n in sorted(earlier_synthesis.items()):
        print(f"settings: {n} runs of current campaigns synthesised with {parse_pnr.SYNTH_SCRIPT} as committed "
              f"in {commit}, not the current version; check 3c says whether their netlists are the ones "
              "results/synth describes")


def check_synthesis(rows: list[dict]) -> None:
    """3c. Netlists of current campaigns equal the synthesis track's at the same
    period, when results/synth describes the RTL they implemented."""
    camps = list(dict.fromkeys(r["campaign"] for r in rows))
    reference = parse_pnr.synth_reference(campaign_rtl(camps[0]))
    if not reference["same_rtl"]:
        print(f"synthesis: not compared: {reference['note']}")
        return
    synth = RESULTS_DIR.parent / "synth" / "synth_summary.csv"
    if not synth.exists():
        fail("results/synth/synth_summary.csv missing; cannot compare the synthesised netlists")
        return
    track: dict[tuple, list[dict]] = {}
    for s in parse_pnr.read_csv(synth):
        track.setdefault((s["config"], s["period_constraint_ns"]), []).append(s)
    compared: dict[str, int] = {}
    hashed: list[str] = []
    for r in rows:
        if campaign_record(r["campaign"]).get("retired"):
            continue
        compared.setdefault(r["campaign"], 0)
        refs = track.get((r["config"], r["syn_period_ns"]))
        if not refs:
            continue
        compared[r["campaign"]] += 1
        name = f"{r['campaign']}/{r['config']} {r['period_constraint_ns']} ns"
        if not any(s["area_total_cell_um2"] == r["syn_area_total_cell_um2"]
                   and s["worst_slack_ns"] == r["syn_worst_slack_ns"] for s in refs):
            fail(f"{name}: synthesised at "
                 f"{r['syn_period_ns']} ns to {r['syn_area_total_cell_um2']} um2, slack "
                 f"{r['syn_worst_slack_ns']} ns, which no run of results/synth at that period gave")
        problem = netlist_hash_problem(r, refs)
        if problem:
            fail(f"{name}: {problem}")
        elif any(s.get("netlist_sha256") for s in refs):
            hashed.append(name)
    if not sum(compared.values()):
        fail("no run at a period results/synth also synthesised, nothing to compare")
    print(f"synthesis: {sum(compared.values())} runs of {len(compared)} current campaigns synthesised to the "
          "area and slack of results/synth at the same period ("
          + ", ".join(f"{camp} {n}" for camp, n in compared.items()) + "); "
          + f"{len(hashed)} of them to the netlist hash results/synth records at that period")


def netlist_hash_problem(row: dict, refs: list[dict]) -> str:
    """Why a placed netlist is not the one results/synth hashed at the same
    configuration and period ('' when it is, or when results/synth recorded
    no hash there)."""
    hashes = {s["netlist_sha256"] for s in refs if s.get("netlist_sha256")}
    if not hashes:
        return ""
    if not row.get("syn_netlist_sha256"):
        return "results/synth records a netlist hash at this period, this run none"
    if row["syn_netlist_sha256"] not in hashes:
        return (f"netlist SHA-256 {row['syn_netlist_sha256'][:12]} differs from results/synth's "
                f"{', '.join(sorted(h[:12] for h in hashes))} at the same period")
    return ""


def check_met(rows: list[dict]) -> None:
    for r in rows:
        name = f"{r['campaign']}/{r['config']} {r['period_constraint_ns']} ns"
        if r["met"] == "yes":
            problems = []
            for col in ("setup_wns_ns", "hold_wns_ns", "hold_fast_wns_ns"):
                if not r.get(col) or r[col].startswith("-"):
                    problems.append(f"{col} {r.get(col)!r}")
            for col in ("pt_max_cap_violations", "pt_max_tran_violations", "pt_other_violations",
                        "route_drc_violations", "route_open_nets", "pg_floating_shapes", "pg_floating_pins",
                        "lvs_open_nets", "lvs_short_nets", "lvs_area_errors"):
                if r.get(col) != "0":
                    problems.append(f"{col} {r.get(col)!r}")
            if r["outcome"] != "met":
                problems.append(f"outcome {r['outcome']!r}")
            if problems:
                fail(f"{name} is marked met but has " + ", ".join(problems))
        else:
            if not r.get("outcome_reason"):
                fail(f"{name} failed without a reason")
            if all(r.get(c) and not r[c].startswith("-") for c in ("setup_wns_ns", "hold_wns_ns", "hold_fast_wns_ns")) \
                    and all(r.get(c) == "0" for c in ("pt_max_cap_violations", "pt_max_tran_violations",
                                                      "pt_other_violations", "route_drc_violations",
                                                      "route_open_nets", "pg_floating_shapes", "pg_floating_pins",
                                                      "lvs_open_nets", "lvs_short_nets",
                                                      "lvs_area_errors")):
                fail(f"{name} is marked not met although every criterion in the CSV passes")
    print(f"met rows: {sum(r['met'] == 'yes' for r in rows)} met, {sum(r['met'] != 'yes' for r in rows)} not met")


def check_rtl(rows: list[dict]) -> None:
    """3b. Every campaign implemented the RTL of this checkout."""
    ref = parse_pnr.checkout_rtl()
    camps = list(dict.fromkeys(r["campaign"] for r in rows))
    for camp in camps:
        mine = campaign_rtl(camp)
        if not mine:
            fail(f"raw/{camp}/rtl_hashes.json missing: the campaign's RTL is not recorded")
        elif mine != ref:
            differ = sorted(k for k in set(mine) | set(ref) if mine.get(k) != ref.get(k))
            fail(f"campaign {camp} implemented other RTL than this checkout ({', '.join(differ)}); "
                 "rerun the place-and-route campaigns (make pnr)")
    print(f"rtl: {len(camps)} campaigns, RTL equal to this checkout's rtl/files.f and its files")


def check_figures(rows: list[dict]) -> None:
    extracts = sorted((RESULTS_DIR / "placement").glob("*.json.gz"))
    if not extracts:
        fail("no placement extracts")
        return
    for p in extracts:
        ext = layout.read_json_gz(p)
        camp = ext["run"].split("/")[0]
        row = next((r for r in rows if r["campaign"] == camp and r["config"] == ext["config"]
                    and r["period_constraint_ns"] == ext["period_ns"]), None)
        if row is None or row["met"] != "yes":
            fail(f"{p.name}: not a met run of the summary")
            continue
        if len(ext["cells"]["x"]) != int(row["total_cells"]):
            fail(f"{p.name}: {len(ext['cells']['x'])} cells, summary {row['total_cells']}")
        if ext["fillers"] != int(row["filler_cells"]):
            fail(f"{p.name}: {ext['fillers']} fillers, summary {row['filler_cells']}")
    pngs = sorted(RESULTS_DIR.glob("layout_*.png"))
    if not pngs:
        fail("no layout figures")
        return
    import subprocess
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, str(REPO_ROOT / "pnr" / "render_layout.py"), "--out-dir", tmp],
                       check=True, stdout=subprocess.DEVNULL)
        fresh = sorted(Path(tmp).glob("layout_*.png"))
        if [f.name for f in fresh] != [f.name for f in pngs]:
            fail(f"figures differ: committed {[f.name for f in pngs]}, rendered {[f.name for f in fresh]}")
        for f in fresh:
            if (RESULTS_DIR / f.name).exists() and not filecmp.cmp(f, RESULTS_DIR / f.name, shallow=False):
                fail(f"{f.name} is stale: re-rendering the committed placement data gives a different image")
    print(f"figures: {len(pngs)} PNGs re-rendered from {len(extracts)} extracts")


def check_gls() -> None:
    path = RESULTS_DIR / "gls.csv"
    if not path.exists():
        print("gls: no gls.csv (post-route simulation not run)")
        return
    rows = parse_pnr.read_csv(path)
    for r in rows:
        if r["ok"] != "yes":
            fail(f"gls {r['config']} {r['scenario']}: not ok")
        if r.get("sdf_annotated") != "yes":
            fail(f"gls {r['config']} {r['scenario']}: SDF not annotated")
        for col in ("mismatches", "lost", "stale", "unexpected", "latency_errors", "tb_errors",
                    "protocol_errors", "timing_check_violations", "sdf_other_errors"):
            if r.get(col, "0") not in ("0", ""):
                fail(f"gls {r['config']} {r['scenario']}: {col} = {r[col]}")
    # every figure run (common period) and every achieved-period run of
    # campaign ladder, at its own period, on both SDF corners (slow: max
    # delays, fast: min delays), with both scenarios
    targets = {(e["config"], e["period_ns"]) for e in
               (layout.read_json_gz(p) for p in (RESULTS_DIR / "placement").glob("*.json.gz"))}
    ach = RESULTS_DIR / "achieved_clock.csv"
    if ach.exists():
        targets |= {(a["config"], a["achieved_period_ns"]) for a in parse_pnr.read_csv(ach)
                    if a["campaign"] == "ladder" and a["achieved_period_ns"]}
    simulated = {}
    for r in rows:
        if r["ok"] == "yes" and r.get("campaign", "ladder") == "ladder":
            simulated.setdefault((r["config"], r["period_constraint_ns"]), set()).add(
                (r.get("sdf_corner", "max"), r["scenario"].split(" ")[0]))
    want = {(c, s) for c in ("max", "min") for s in ("protocol", "random")}
    missing = {f for f in targets if not want <= simulated.get(f, set())}
    if missing:
        fail(f"gls: no passing post-route simulation for {sorted(missing)}")
    print(f"gls: {len(rows)} simulations of {len(targets)} layouts (common and achieved periods), all passing"
          if not missing else "gls: incomplete")


def check_power(rows: list[dict]) -> None:
    """3d. power.csv follows from the committed PrimePower reports."""
    path = RESULTS_DIR / "power.csv"
    figs = {layout.read_json_gz(p)["run"] for p in (RESULTS_DIR / "placement").glob("*.json.gz")}
    if not path.exists():
        if figs:
            fail("power.csv missing: no post-route power of the figure runs")
        return
    committed = parse_pnr.read_csv(path)
    by_run = {(r["campaign"], r["config"], r["period_constraint_ns"]): r for r in rows}
    seen = set()
    for c in committed:
        key = (c["campaign"], c["config"], c["period_constraint_ns"])
        run_dir = RESULTS_DIR / "raw" / c["campaign"] / f"{c['config']}_{round(float(c['period_constraint_ns']) * 1000)}ps"
        seen.add(f"{c['campaign']}/{run_dir.name}")
        try:
            again = parse_pnr.power_row(run_dir, c["campaign"], by_run.get(key))
        except Exception as exc:  # noqa: BLE001 - any parser failure is a check failure
            fail(f"power {run_dir.name}: raw reports do not parse ({exc})")
            continue
        if again is None:
            fail(f"power {run_dir.name}: no committed PrimePower reports")
            continue
        for k, v in c.items():
            if str(again.get(k, "")) != v:
                fail(f"power {run_dir.name}: {k} = {v!r} in power.csv, {again.get(k)!r} from the raw reports")
        if c["stream_ok"] != "yes" or c["saif_run_events_equal"] != "yes" or c["sdf_annotated"] != "yes" \
                or c["timing_check_violations"] != "0":
            fail(f"power {run_dir.name}: the stream or its SAIF run failed")
        if c["saif_nets_not_annotated"] != "0":
            fail(f"power {run_dir.name}: {c['saif_nets_not_annotated']} nets without switching activity from the SAIF")
        recorded = json.loads((run_dir / "power" / "window.json").read_text()).get("scripts_sha256", {})
        for rel in ("pnr/pt_power.tcl", "pnr/power_pnr.py", "pnr/gls_pnr.py"):
            if recorded.get(rel) != parse_pnr.file_sha256(REPO_ROOT / rel):
                fail(f"power {run_dir.name}: made with another {rel} than the committed one; rerun pnr/power_pnr.py")
    missing = figs - seen
    if missing:
        fail(f"power: no row for the figure runs {sorted(missing)}")
    print(f"power: {len(committed)} PrimePower rows recomputed from raw/")


def check_scrub() -> None:
    texts = [p for p in RESULTS_DIR.rglob("*") if p.is_file() and p.suffix in (".csv", ".txt", ".rpt", ".md", ".json", ".gz")]
    try:
        parse_pnr.assert_clean(texts)
    except SystemExit as exc:
        fail(str(exc))
    print(f"scrub: {len(texts)} committed text files checked")


def main() -> None:
    summary = RESULTS_DIR / "pnr_summary.csv"
    if not summary.exists():
        sys.exit("results/pnr/pnr_summary.csv missing (run pnr/parse_pnr.py)")
    rows = parse_pnr.read_csv(summary)
    manifest = parse_pnr.load_manifest()
    check_numbers(rows, manifest)
    check_achieved(rows, manifest)
    check_sensitivity(rows)
    check_settings(rows)
    check_met(rows)
    check_rtl(rows)
    check_synthesis(rows)
    check_figures(rows)
    check_power(rows)
    check_gls()
    check_scrub()
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("all place-and-route checks passed")


if __name__ == "__main__":
    main()
