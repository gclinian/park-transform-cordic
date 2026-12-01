"""The rules of the deck (slides/rules.py) hold on the committed deck, and
each rule fails on a deck or description doctored to break it.

The committed deck is read with python-pptx, as PowerPoint would open it;
the doctored copies change one shape, run or note in memory. No EDA tool is
needed.
"""
from __future__ import annotations

import copy
import json

import pytest
from pptx import Presentation
from pptx.util import Inches, Pt

from analysis.sources import ROOT
from report.claims import by_id, context_from_files, evaluate
from slides import rules
from slides.build_slides import BUDGET_LIMIT_S, DECK, DESCRIPTION, TOTAL_LIMIT_S, check_basis
from slides.layout import SLIDE_H, SLIDE_W, Para, Run, Shape, check_family, measure


@pytest.fixture(scope="module")
def R():
    return by_id(evaluate(context_from_files()))


@pytest.fixture
def prs():
    return Presentation(str(ROOT / DECK))


@pytest.fixture(scope="module")
def desc():
    return json.loads((ROOT / DESCRIPTION).read_text())


def text_shape(prs, n, name):
    return next(sh for sh in prs.slides[n - 1].shapes if sh.name == name)


# ------------------------------------------------------------- the deck as committed

def test_the_committed_deck_keeps_every_rule():
    assert rules.check_deck(ROOT) == []


def test_the_deck_is_sixteen_by_nine_with_titles_and_notes(prs):
    assert prs.slide_width / 914400 == pytest.approx(SLIDE_W, abs=0.01)
    assert prs.slide_height / 914400 == pytest.approx(SLIDE_H, abs=0.01)
    assert 16 <= len(prs.slides) <= 20
    for s in prs.slides:
        assert s.shapes.title.text_frame.text.strip()
        assert s.has_notes_slide and s.notes_slide.notes_text_frame.text.startswith("Time budget:")


def test_the_course_pages_are_there(prs):
    titles = [s.shapes.title.text_frame.text for s in prs.slides]
    assert "Use of AI tools" in titles
    assert titles[-1] == "References"


def test_the_robot_slide_carries_one_animated_gif_drawn_at_slide_size(prs):
    from io import BytesIO

    from PIL import Image
    pics = [sh for s in prs.slides for sh in s.shapes if sh.shape_type == 13]
    gifs = [p for p in pics if p.image.content_type == "image/gif"]
    assert len(gifs) == 1
    assert Image.open(BytesIO(gifs[0].image.blob)).n_frames > 1
    slide = next(s for s in prs.slides if any(sh in gifs for sh in s.shapes))
    # its first frame (what a print or PDF shows) already holds the raised arm and both traces: no still needed
    assert [sh.name for sh in slide.shapes if sh.shape_type == 13] == ["animation"]


def test_the_narration_fits_the_course_limit_even_for_a_slow_speaker(desc):
    from slides.numbers import SPM_ZH, SPM_ZH_SLOW, WPM_EN, WPM_EN_SLOW, seconds_en, seconds_zh
    en = sum(seconds_en(d["notes_en"]) for d in desc["slides"])
    zh = sum(seconds_zh(d["notes_zh"]) for d in desc["slides"])
    assert en * WPM_EN / WPM_EN_SLOW <= TOTAL_LIMIT_S < 600
    assert zh * SPM_ZH / SPM_ZH_SLOW <= TOTAL_LIMIT_S
    assert sum(d["budget_s"] for d in desc["slides"]) <= BUDGET_LIMIT_S
    for d in desc["slides"]:
        assert seconds_en(d["notes_en"]) <= d["budget_s"] and seconds_zh(d["notes_zh"]) <= d["budget_s"], d["id"]


# ------------------------------------------------------------- each rule can fail

def test_text_that_overflows_its_box_is_caught(prs):
    sh = text_shape(prs, 7, "lines")
    sh.height = Inches(0.6)
    assert any("does not fit its box" in p for p in rules.check_layout(prs))


def test_a_line_wider_than_its_box_is_caught():
    s = Shape("text", "t", (0, 0, 2.0, 3.0), [Para([Run("Supercalifragilisticexpialidocious", 20)])])
    f = measure(s, check_family(), 1.25)
    assert not f.fits and f.width_in > f.avail_w_in


def test_a_shape_outside_the_slide_is_caught(prs):
    text_shape(prs, 3, "lines").left = Inches(12.0)
    assert any("outside the slide" in p for p in rules.check_layout(prs))


def test_overlapping_shapes_are_caught(prs):
    text_shape(prs, 5, "lines").top = Inches(3.0)
    assert any("overlaps" in p for p in rules.check_layout(prs))


def test_small_text_is_caught(prs):
    run = text_shape(prs, 6, "lines").text_frame.paragraphs[0].runs[0]
    run.font.size = Pt(12)
    assert any("< 16.0 pt" in p for p in rules.check_layout(prs))


def test_another_font_is_caught(prs):
    text_shape(prs, 6, "lines").text_frame.paragraphs[0].runs[0].font.name = "Comic Sans MS"
    assert any("is not Calibri" in p for p in rules.check_layout(prs))


def test_a_missing_note_is_caught(prs):
    prs.slides[4].notes_slide.notes_text_frame.text = ""
    assert any("no speaker notes" in p for p in rules.check_layout(prs))


def test_a_stretched_picture_is_caught(prs):
    pic = next(sh for sh in prs.slides[5].shapes if sh.shape_type == 13)
    pic.width = int(pic.width * 1.3)
    assert any("stretched" in p for p in rules.check_layout(prs))


def test_a_placeholder_out_of_its_colour_is_caught(prs):
    from pptx.dml.color import RGBColor
    run = next(r for p in text_shape(prs, 1, "team").text_frame.paragraphs for r in p.runs if "[TEAM" in r.text)
    run.font.color.rgb = RGBColor(0x19, 0x19, 0x19)
    assert any("placeholder colour" in p for p in rules.check_layout(prs))


def _doctor(desc, n, name, new_text):
    d = copy.deepcopy(desc)
    shape = next(s for s in d["slides"][n - 1]["shapes"] if s["name"] == name)
    shape["paras"][0]["runs"][0]["text"] = new_text
    return d


def test_a_number_typed_into_a_slide_is_caught(desc, R):
    prs = Presentation(str(ROOT / DECK))
    d = _doctor(desc, 7, "lines", "lut256 needs 17,568 µm²")
    text_shape(prs, 7, "lines").text_frame.paragraphs[0].runs[0].text = "lut256 needs 17,568 µm²"
    probs = rules.check_description(d, prs, R, ROOT)
    assert any("resolves to no claim" in p and "17,568" in p for p in probs)


def test_a_number_typed_into_the_notes_is_caught(desc, R):
    prs = Presentation(str(ROOT / DECK))
    d = copy.deepcopy(desc)
    d["slides"][7]["notes_zh"] += " 面積 17,568 平方微米。"
    assert any("notes_zh" in p and "resolves to no claim" in p for p in rules.check_description(d, prs, R, ROOT))


def test_a_marker_that_misprints_its_claim_is_caught(desc, R):
    prs = Presentation(str(ROOT / DECK))
    d = copy.deepcopy(desc)
    s = d["slides"][6]
    s["notes_en"] = s["notes_en"].replace("17.6 thousand", "17.7 thousand", 1)
    assert any("is not rq1.brief_order:lut" in p for p in rules.check_description(d, prs, R, ROOT))


def test_a_deck_that_differs_from_its_description_is_caught(desc, R):
    prs = Presentation(str(ROOT / DECK))
    text_shape(prs, 8, "lines").text_frame.paragraphs[0].runs[0].text = "Something else"
    assert any("differs from the description" in p for p in rules.check_description(desc, prs, R, ROOT))


def test_an_unmarked_placeholder_or_to_do_is_caught():
    assert rules.bad_brackets("see [1] and [TEAM NAME]") == []
    assert rules.bad_brackets("fill [name here]") == ["[name here]"]
    assert rules.bad_brackets("TODO: check") == ["TODO"]


def test_narration_over_its_budget_is_caught(desc, R):
    prs = Presentation(str(ROOT / DECK))
    d = copy.deepcopy(desc)
    d["slides"][2]["notes_en"] += " and then" * 40
    assert any("over its budget" in p for p in rules.check_description(d, prs, R, ROOT))


def test_chinese_narration_over_its_budget_and_a_long_total_are_caught(desc, R):
    prs = Presentation(str(ROOT / DECK))
    d = copy.deepcopy(desc)
    d["slides"][2]["notes_zh"] += "然後" * 40
    bad = rules.check_description(d, prs, R, ROOT)
    assert any("Chinese narration takes about" in p and "over its budget" in p for p in bad)
    d = copy.deepcopy(desc)
    for k in range(len(d["slides"])):
        d["slides"][k]["notes_zh"] += "然後" * 8
    assert any("syllables per minute, over" in p and "s at 200" in p for p in rules.check_description(d, prs, R, ROOT))


def test_a_claim_whose_statement_changed_stops_the_slides_relying_on_it(R):
    from dataclasses import replace
    R2 = dict(R)
    c = R2["rq1.brief_order"]
    R2["rq1.brief_order"] = replace(c, claim=replace(c.claim, statement="the brief's architectures tie in area"))
    probs = check_basis(R2)
    assert any("rq1.brief_order" in p and "'area'" in p for p in probs)
    assert check_basis(R) == []


def test_the_references_are_the_checked_entries():
    from slides.build_slides import reference_entries
    from slides.content import CITED
    entries = reference_entries(ROOT)
    assert [e.split("]")[0] + "]" for e in entries] == [f"[{n}]" for n in CITED]
    text = " ".join((ROOT / "docs/references.md").read_text().replace("*", "").split())
    for e in entries:
        assert "http" not in e and "*" not in e
        # every entry is the text of docs/references.md (markup and links dropped), word for word
        for chunk in e.split(" [Online].")[0].rstrip(".").split(". "):
            assert chunk in text, chunk
