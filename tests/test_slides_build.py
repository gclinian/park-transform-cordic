"""The deck is built, not edited: every committed file under slides/ that the
build writes equals what ``make slides`` writes now, and the records say
where each number and figure comes from.

The build evaluates every claim and draws every figure (under a minute, no
EDA tool). That the committed files equal a fresh build also shows that the
build is deterministic: the deck's zip entries and document properties carry
a fixed date, and the figures and previews are drawn with pinned packages.
"""
from __future__ import annotations

import csv
import io
import re

import pytest

from analysis.sources import ROOT
from report.claims import REGISTRY
from slides import build_slides as B


@pytest.fixture(scope="module")
def built():
    return B.expected_files(ROOT)


def test_every_committed_file_is_what_the_build_writes(built):
    stale = [rel for rel, data in built.items() if not (ROOT / rel).exists() or (ROOT / rel).read_bytes() != data]
    assert not stale, f"run `make slides` and commit: {stale}"


def test_the_build_writes_one_preview_per_slide(built):
    previews = sorted(r for r in built if r.startswith(B.PREVIEW_DIR))
    from pptx import Presentation
    n = len(Presentation(io.BytesIO(built[B.DECK])).slides)
    assert previews == [f"{B.PREVIEW_DIR}/slide_{k:02d}.png" for k in range(1, n + 1)]


def test_every_number_is_recorded_with_its_claim_and_source(built):
    rows = list(csv.DictReader(io.StringIO(built[B.NUMBERS].decode())))
    ids = {c.id for c in REGISTRY}
    assert rows
    for r in rows:
        assert r["claim"] in ids, r
        assert r["kind"] and r["stage"], r
        assert r["sources"], r
    assert {r["where"] for r in rows} >= {"title", "text", "notes_en", "notes_zh"}


def test_every_figure_is_recorded_with_its_claims_and_reads(built):
    rows = list(csv.DictReader(io.StringIO(built[B.FIGURES].decode())))
    figs = {r for r in built if r.startswith(B.FIG_DIR + "/")}
    assert {r["figure"] for r in rows} == figs
    for r in rows:
        assert r["claims"] and r["reads"], r
        if r["smallest_text_pt"][0].isdigit():
            assert float(r["smallest_text_pt"]) >= 16, r


def test_the_scripts_are_marked_as_drafts_with_timings(built):
    en, zh = built[B.SCRIPT].decode(), built[B.SCRIPT_ZH].decode()
    assert "Draft for the students to make their own" in en
    assert "草稿" in zh and "請同學改寫成自己的說法" in zh
    n = len(re.findall(r"^## Slide \d+:", en, re.M))
    assert n == len(re.findall(r"^## 第 \d+ 頁：", zh, re.M)) > 0
    assert len(re.findall(r"^\*Budget \d+ s; this text about \d+ s\.", en, re.M)) == n


def test_no_site_path_or_name_is_written(built):
    import os
    import socket
    names = {n for n in (os.environ.get("USER"), os.environ.get("LOGNAME"), socket.gethostname().split(".")[0])
             if n and len(n) > 2}
    for rel, data in built.items():
        if rel.endswith((".md", ".csv", ".json")):
            t = data.decode()
            assert not re.search(r"(?<![\w.:])/(?:home|usr|tmp|mnt|net|opt|nfs|Users|scratch)/", t), rel
            for n in names:
                assert not re.search(rf"\b{re.escape(n)}\b", t), rel


def test_the_package_says_it_is_a_widescreen_deck(built):
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(built[B.DECK]))
    pres = z.read("ppt/presentation.xml").decode()
    assert re.search(r'<p:sldSz cx="12192000" cy="6858000"/>', pres)
    app = z.read("docProps/app.xml").decode()
    assert "Widescreen" in app and "4:3" not in app and "Macintosh" not in app
    from pptx import Presentation
    assert f"<Slides>{len(Presentation(io.BytesIO(built[B.DECK])).slides)}</Slides>" in app


def test_the_makefile_has_the_slide_targets():
    mk = (ROOT / "Makefile").read_text()
    assert re.search(r"^slides: report ## ", mk, re.M)
    assert re.search(r"^slides-check: report-check ## ", mk, re.M)
    assert "python -m slides.build_slides --check" in mk


POWER_COLUMN = re.compile(r"results/(?:gls/energy_area_time\.csv: est_\w+|pnr/power\.csv: \w*(?:energy|power)\w*)")


def test_each_number_carries_its_own_kind_and_stage(built):
    """Kinds are recorded per number, not per claim: an energy ratio from the
    power analyses is an estimate even when its claim also prints areas, the
    accuracy target is a target, a ratio of measured values is derived."""
    rows = list(csv.DictReader(io.StringIO(built[B.NUMBERS].decode())))
    power = [r for r in rows if POWER_COLUMN.search(r["sources"])]
    assert power and all(r["kind"] == "estimated" for r in power), [r for r in power if r["kind"] != "estimated"]
    assert all("estimate" in r["stage"] for r in power if "energy_area_time" in r["sources"])
    for r in rows:
        if r["claim"] == "rq1.target" and r["key"] == "target":
            assert r["kind"] == "target", r
        if r["claim"] == "ans.throughput" and r["key"] == "ratio":
            assert r["kind"] == "derived from measured values" and "robot" not in r["stage"], r
        if r["sources"].startswith("params/robot.json") and ";" not in r["sources"]:
            assert r["kind"] == "design value", r        # a robot parameter alone; combined with results: derived
        assert r["kind"] not in ("", "per number (stated with each value)"), r
