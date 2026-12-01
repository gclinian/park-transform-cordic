"""The report builder (report/build.py): report/REPORT.md, the generated
blocks of README.md and docs/related_work.md, links, and check mode.
No EDA tool is needed."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

import pytest

from analysis.sources import ROOT
from report import build
from report.claims import REGISTRY, ClaimFailure, by_id, context_from_files, evaluate
from report.provenance import REPORT

FILES = (REPORT, build.README, build.RELATED)


def _mirror(dst: Path, src: Path, changed: dict[str, bytes], prefix: str = "") -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for entry in src.iterdir():
        if entry.name in (".git", "build", ".pytest_cache", "__pycache__"):
            continue
        rel = prefix + entry.name
        under = [k for k in changed if k == rel or k.startswith(rel + "/")]
        if not under:
            (dst / entry.name).symlink_to(entry)
        elif rel in changed:
            (dst / entry.name).write_bytes(changed[rel])
        else:
            _mirror(dst / entry.name, entry, changed, rel + "/")


@pytest.fixture(scope="module")
def rendered():
    files, results = build.render_all()
    return files, results


def test_committed_files_are_what_the_build_writes(rendered):
    files, _ = rendered
    for rel, text in files.items():
        assert (ROOT / rel).read_text() == text, f"{rel} is stale: run `make report` and commit"


def test_check_passes_on_the_committed_files():
    assert build.check() == []


@pytest.mark.parametrize("rel", FILES)
def test_every_relative_link_and_image_resolves(rendered, rel):
    files, _ = rendered
    assert build.broken_links(rel, files[rel], ROOT, files) == []


def test_the_link_check_finds_a_missing_file_and_anchor():
    text = "see [x](results/nothing.csv), ![y](docs/figures/none.png) and [z](report/REPORT.md#claim-none)"
    bad = build.broken_links("README.md", text)
    assert len(bad) == 3, bad


@pytest.mark.parametrize("rel", FILES)
def test_check_mode_detects_a_stale_file(tmp_path, rel):
    text = (ROOT / rel).read_text()
    if rel == REPORT:
        doctored = text.replace("## 1. Question and answer", "## 1. Question and answers", 1)
    else:
        m = [m for m in build.BLOCK.finditer(text) if not m.group(2).endswith("-table")][0]
        doctored = text[:m.start(3)] + "an edited line\n" + text[m.start(3):]
    assert doctored != text
    _mirror(tmp_path / "repo", ROOT, {rel: doctored.encode()})
    problems = build.check(tmp_path / "repo")
    assert any(rel in p and "stale" in p for p in problems), problems


def test_check_mode_reports_a_malformed_block(tmp_path):
    text = (ROOT / build.RELATED).read_text()
    m = next(m for m in build.BLOCK.finditer(text) if m.group(2) == "cordic-table")
    doctored = text[:m.start(3)] + "not a table\n" + text[m.start(3):]
    _mirror(tmp_path / "repo", ROOT, {build.RELATED: doctored.encode()})
    problems = build.check(tmp_path / "repo")
    assert problems and "does not hold a Markdown table" in problems[0]


def test_check_mode_stops_on_a_claim_that_no_longer_holds(tmp_path):
    rel = "results/summary/designs.csv"
    rows = list(csv.DictReader(io.StringIO((ROOT / rel).read_text())))
    for r in rows:
        if r["config"] == "pipe14":
            r["syn_common_area_um2"] = "1000.00"
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    _mirror(tmp_path / "repo", ROOT, {rel: buf.getvalue().encode()})
    with pytest.raises(ClaimFailure, match="tech.folding"):
        build.render_all(tmp_path / "repo")
    problems = build.check(tmp_path / "repo")
    assert problems and "tech.folding" in problems[0]


def test_the_template_names_only_registered_claims():
    ids = {c.id for c in REGISTRY}
    used = build.used_claims((ROOT / build.TEMPLATE).read_text())
    assert used and set(used) <= ids, sorted(set(used) - ids)


def test_an_unknown_claim_in_the_template_stops_the_build(rendered):
    _, results = rendered
    with pytest.raises(build.BuildError, match="no.such"):
        build.render_report(context_from_files(), results, "{{claim:no.such}}")


def test_the_appendix_lists_every_claim_once_with_its_anchor(rendered):
    files, _ = rendered
    appendix = files[REPORT].split("## Appendix")[1]
    for c in REGISTRY:
        assert appendix.count(f'<a id="claim-{c.id}"></a>') == 1, c.id
        row = next(l for l in appendix.splitlines() if f'id="claim-{c.id}"' in l)
        assert c.kind in row


def test_every_claim_sentence_in_the_report_links_to_its_appendix_row(rendered):
    files, results = rendered
    body = files[REPORT].split("## Appendix")[0]
    for cid in build.used_claims((ROOT / build.TEMPLATE).read_text()):
        if not cid.startswith("table."):
            assert f"<sup>[{cid}](#claim-{cid})</sup>" in body, cid


def test_generated_blocks_change_nothing_outside_their_markers(rendered):
    files, _ = rendered
    for rel in (build.README, build.RELATED):
        committed = (ROOT / rel).read_text()

        def outside(t):
            return build.BLOCK.sub(lambda m: m.group(1) + m.group(4), t)
        assert outside(files[rel]) == outside(committed)


def test_the_measured_columns_keep_every_predicted_cell():
    body = ("| N | Predicted UB (p.u.) | Measured | Within |\n|---|---|---|---|\n"
            "| 6 | 3.128e−2 |  |  |\n| 8 | 7.857e−3 | old | old |\n")
    R = by_id(evaluate(context_from_files()))
    r = R["rw.cordic_table"]
    sub = type(r)(r.claim, r.holds, r.marked, {"cells": {k: v for k, v in r.values["cells"].items()
                                                          if k in ("6", "8")}}, r.stage, r.numbers)
    out = build.fill_table(body, sub, build.RELATED, key_col=0, cols=(-2, -1))
    lines = out.strip().split("\n")
    assert lines[:2] == body.strip().split("\n")[:2]
    for line, n, ub in zip(lines[2:], ("6", "8"), ("3.128e−2", "7.857e−3")):
        cells = [c.strip() for c in line.strip("|").split("|")]
        assert cells[0] == n and cells[1] == ub and "prediction_check.csv" in cells[2]


def test_a_table_row_without_a_measured_value_stops_the_build():
    R = by_id(evaluate(context_from_files()))
    body = "| N | Measured |\n|---|---|\n| 7 |  |\n"
    with pytest.raises(build.BuildError, match="row '7'"):
        build.fill_table(body, R["rw.cordic_table"], build.RELATED, key_col=0, cols=(-1,))


def test_claims_list_names_values_kind_and_sources():
    out = build.list_claims(evaluate(context_from_files()))
    for c in REGISTRY:
        assert f"{c.id}  [{c.kind}" in out
    assert "source:    results/synth/synth_summary.csv: syn_common_area_um2" in out


def test_no_site_path_or_user_name_in_the_deliverables(rendered):
    files, _ = rendered
    for rel, text in files.items():
        # no absolute path of the machine the results were made on
        assert not re.search(r"(?<![\w.])/(?:home|usr|tmp|mnt|net|opt|nfs)/", text), rel


# Wordings an auditor found false: synthesis is deterministic (results/synth/rerun_check.csv), so a tie
# threshold is a spread between configurations, never "run-to-run" variation.
FALSE_THRESHOLD_WORDING = re.compile(r"run-to-run variation|variation between equal synthesis runs|"
                                     r"between runs that should be equal|合成的重複誤差|理應相同的合成")
GENERATORS = ("report/REPORT.template.md", "report/claims.py", "report/claims_report.py", "analysis/readme.py",
              "analysis/media.py", "analysis/social.py", "slides/content.py", "slides/figures.py")


def test_no_deliverable_calls_the_tie_threshold_run_to_run_variation(rendered):
    files, _ = rendered
    texts = dict(files)
    texts.update({g: (ROOT / g).read_text() for g in GENERATORS})
    texts["results/summary/README.md"] = (ROOT / "results/summary/README.md").read_text()
    for rel, text in texts.items():
        assert not FALSE_THRESHOLD_WORDING.search(text), (rel, FALSE_THRESHOLD_WORDING.search(text).group(0))


def test_every_ring_caption_states_the_rule_the_pareto_code_applies(rendered):
    from analysis.pareto import RING_RULE
    files, _ = rendered
    assert RING_RULE in files[REPORT]
    assert RING_RULE in (ROOT / "results/summary/README.md").read_text()


def test_the_report_lists_every_reference_it_cites(rendered):
    files, _ = rendered
    text = files[REPORT]
    body, refs = text.split("## References")[0], text.split("## References")[1].split("## Appendix")[0]
    cited = {int(n) for n in build.CITATION.findall(body)}
    listed = {int(n) for n in re.findall(r"^- \[(\d+)\]", refs, re.M)}
    assert cited and cited == listed, (sorted(cited), sorted(listed))
    assert ". ." not in refs


TAG_LIKE = re.compile(r"<(?!/?(?:a|sup|br|img|source|video|p|div|details|summary)\b)[A-Za-z][^>]*>")


def test_no_placeholder_in_angle_brackets_is_left_for_a_renderer_to_swallow(rendered):
    """A path such as results/pnr/raw/<campaign>/... outside a code span would lose its <campaign> on GitHub."""
    files, _ = rendered
    texts = dict(files)
    texts["results/summary/README.md"] = (ROOT / "results/summary/README.md").read_text()
    # only the generated blocks of the related work are ours; its hand-written formulas keep their own markup
    texts[build.RELATED] = "\n".join(m.group(3) for m in build.BLOCK.finditer(texts[build.RELATED]))
    for rel, text in texts.items():
        bare = build.strip_code(text)
        assert not TAG_LIKE.search(bare), (rel, TAG_LIKE.search(bare).group(0))
