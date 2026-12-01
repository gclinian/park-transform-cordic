"""Build ``results/summary`` (``python -m analysis``), or check it (``--check``).

The build refuses results of different RTL revisions (``sources.check_rtl``)
and stops when a claim no longer holds (``report.claims.evaluate``).
``--check`` builds into a scratch directory and compares every file with the
committed one: text files byte for byte, figures pixel by pixel.
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
import tempfile
from pathlib import Path

from analysis import figures, tables
from analysis.join import build_designs, column_dictionary
from analysis.readme import render
from analysis.sources import ROOT, Sources, check_rtl, cross_track_inputs
from analysis.thresholds import variation_thresholds
from report.claims import Context, evaluate

OUT = Path("results/summary")
DESIGN_SPACE_TITLE = "Every configuration at its own achieved post-synthesis clock"


def write_csv(path: Path, rows: list[dict], fields: list[str] | None = None) -> None:
    fields = fields or (list(rows[0]) if rows else [])
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in fields})
    path.write_text(buf.getvalue())


def build(root: Path = ROOT, out: Path | None = None, strict: bool = True) -> list[Path]:
    out = out or root / OUT
    out.mkdir(parents=True, exist_ok=True)
    src = Sources(root)
    rtl_rows = check_rtl(src)
    th = variation_thresholds(src)
    designs, cov, stages = build_designs(src)
    tabs = {"pareto_time": tables.pareto_time(designs, th), "pareto_latency": tables.pareto_latency(designs, th),
            "pareto_ii": tables.pareto_ii(designs, th), "cheapest": tables.cheapest(designs, th),
            "cost_accuracy": tables.cost_accuracy(designs, th), "defaults": tables.defaults(designs)}
    cross = cross_track_inputs(src)
    ctx = Context(src, designs, th, tabs, stages)
    results = evaluate(ctx, strict=strict)

    written = []

    def csv_out(name, rows, fields=None):
        write_csv(out / name, rows, fields)
        written.append(out / name)

    csv_out("designs.csv", designs)
    csv_out("designs_columns.csv", column_dictionary(stages))
    for name, rows in tabs.items():
        csv_out(f"{name}.csv", rows)
    csv_out("claims.csv", [{"id": r.claim.id, "section": r.claim.section, "kind": r.claim.kind, "stage": r.stage,
                            "reads": "; ".join(r.claim.reads), "statement": r.claim.statement,
                            "holds": "yes" if r.holds else "no", "text": r.text} for r in results])
    csv_out("thresholds.csv", [
        {"quantity": "area", "threshold_pct": repr(th.area_pct), "set": th.area_set, "basis": th.area_basis,
         "source": th.source},
        {"quantity": "achieved period (and time per transform, latency in ns)", "threshold_pct": repr(th.period_pct),
         "set": th.period_set, "basis": th.period_basis, "source": th.source}])
    csv_out("rtl_revisions.csv", rtl_rows)
    csv_out("join_coverage.csv", cov.rows)
    csv_out("cross_track_inputs.csv", cross)

    figs = [("design_space.png", lambda p: figures.design_space(tabs["pareto_time"], th, p, figures.REPORT,
                                                                 DESIGN_SPACE_TITLE)),
            ("design_space_slide.png", lambda p: figures.design_space(tabs["pareto_time"], th, p, figures.SLIDE,
                                                                       DESIGN_SPACE_TITLE)),
            ("cost_accuracy.png", lambda p: figures.cost_accuracy(tabs["cost_accuracy"], tabs["cheapest"],
                                                                  float(designs[0]["acc_target_pu"]), p)),
            ("cost_ii.png", lambda p: figures.cost_ii(tabs["pareto_ii"], th, p)),
            ("defaults_energy.png", lambda p: figures.defaults_energy(tabs["defaults"], p))]
    import matplotlib
    with matplotlib.rc_context():
        matplotlib.rcdefaults()             # a style another builder set in this process must not leak in
        for name, draw in figs:
            draw(out / name)
            written.append(out / name)

    text = render(ctx, results, cov, rtl_rows, cross, dict(src.read))
    csv_out("sources.csv", [{"file": k, "sha256": v} for k, v in sorted(src.read.items())])
    (out / "README.md").write_text(text)
    written.append(out / "README.md")
    return written


def _same_png(a: Path, b: Path) -> bool:
    from PIL import Image, ImageChops
    with Image.open(a) as ia, Image.open(b) as ib:
        if ia.size != ib.size:
            return False
        return ImageChops.difference(ia.convert("RGBA"), ib.convert("RGBA")).getbbox() is None


def check(root: Path = ROOT) -> list[str]:
    """Problems of the committed results/summary against a fresh build."""
    committed = root / OUT
    with tempfile.TemporaryDirectory() as tmp:
        fresh = build(root, Path(tmp))
        problems = []
        names = {p.name for p in fresh}
        for p in fresh:
            c = committed / p.name
            if not c.is_file():
                problems.append(f"missing: {OUT / p.name}")
            elif p.suffix == ".png":
                if not _same_png(p, c):
                    problems.append(f"stale (pixels differ): {OUT / p.name}")
            elif p.read_bytes() != c.read_bytes():
                problems.append(f"stale: {OUT / p.name}")
        for c in sorted(committed.iterdir()) if committed.is_dir() else []:
            if c.name not in names:
                problems.append(f"not produced by the build: {OUT / c.name}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m analysis", description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare the committed results/summary with a fresh build")
    ap.add_argument("--out", type=Path, help="write here instead of results/summary")
    args = ap.parse_args(argv)
    if args.check:
        problems = check()
        for p in problems:
            print(p, file=sys.stderr)
        if problems:
            print("results/summary is not what `make summary` builds; run it and commit", file=sys.stderr)
            return 1
        print("results/summary is up to date")
        return 0
    for p in build(out=args.out):
        print(p.relative_to(ROOT) if p.is_relative_to(ROOT) else p)
    return 0
