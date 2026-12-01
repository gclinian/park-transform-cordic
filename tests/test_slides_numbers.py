"""Numbers of the slides and the narration come from the registry of claims.

* every placeholder of slides/content.py names a claim, one of its named
  values and a style, and resolves;
* the text written by hand in slides/content.py (and the AI-usage page)
  holds no number of its own beyond the constants the rules allow;
* the three printings of a value (slide, English, Chinese) say the same
  number;
* the spoken-time estimates count numbers as longer than words.

No EDA tool is needed.
"""
from __future__ import annotations

import re

import pytest

from report.claims import by_id, context_from_files, evaluate
from report.provenance import plain
from slides import content as C
from slides.numbers import (PLACEHOLDER, STYLES, TemplateError, markers, render_value, resolve, seconds_en,
                            seconds_zh, spoken_words, syllables_zh)
from slides.rules import stray_numbers


@pytest.fixture(scope="module")
def R():
    return by_id(evaluate(context_from_files()))


def templates():
    for s in C.SLIDES:
        for where, t in [("title", s.title)] + [("line", x) for x in s.lines] + [("notes_en", s.notes_en),
                                                                                ("notes_zh", s.notes_zh)]:
            yield s.id, where, t


def test_every_placeholder_resolves_to_a_named_value_of_a_claim(R):
    seen = 0
    for sid, where, t in templates():
        for cid, key, style in PLACEHOLDER.findall(t):
            seen += 1
            assert cid in R, (sid, where, cid)
            assert key in R[cid].values, (sid, where, cid, key, sorted(R[cid].values))
            assert style in STYLES or style == "name", (sid, where, style)
    assert seen > 100


def test_the_hand_written_text_holds_no_number_of_its_own():
    for sid, where, t in templates():
        bare = PLACEHOLDER.sub(" ", t)
        assert not stray_numbers(bare), (sid, where, stray_numbers(bare))
    for head, body in C.AI_BLOCKS:
        assert not stray_numbers(head + " " + body), stray_numbers(head + " " + body)


def test_the_slide_and_both_narrations_print_the_same_numbers(R):
    for s in C.SLIDES:
        en = PLACEHOLDER.findall(s.notes_en)
        zh = PLACEHOLDER.findall(s.notes_zh)
        assert sorted(en) == sorted(zh), (s.id, set(en) ^ set(zh))


def test_resolve_marks_every_number_with_its_claim(R):
    out = resolve("lut256 needs {rq1.brief_order:lut|area}", R, "slide")
    (printed, cid, key, style), = markers(out)
    assert (cid, key, style) == ("rq1.brief_order", "lut", "area")
    assert printed == render_value(R["rq1.brief_order"].values["lut"], "area", "slide")
    assert plain(out) == "lut256 needs " + printed


@pytest.mark.parametrize("bad", ["{no.such:claim|int}", "{rq1.brief_order:nokey|int}", "{rq1.brief_order:lut|bogus}"])
def test_resolve_refuses_an_unknown_claim_key_or_style(R, bad):
    with pytest.raises((TemplateError, KeyError)):
        resolve(bad, R, "slide")


@pytest.mark.parametrize("style", sorted(STYLES))
def test_the_three_printings_carry_the_same_value(style):
    v = 17568.47
    texts = [STYLES[style][k](v) for k in range(3)]
    nums = []
    for t in texts:
        m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
        x = float(m.group(0).replace(",", ""))
        if "萬" in t:
            x *= 1e4
        elif "million" in t:
            x *= 1e6
        elif "thousand" in t:
            x *= 1e3
        nums.append(x)
    # every printing rounds the same value: they agree to the coarsest rounding used (two significant digits)
    for x in nums:
        assert abs(x - abs(v)) <= 0.05 * abs(v), (style, texts)


def test_spoken_time_counts_numbers_longer_than_words():
    assert spoken_words("seventeen point six") == 3
    assert spoken_words("17.6 thousand") == 1 + 1 + 1 + 1
    assert spoken_words("370,000 transforms") == 1 + 3 + 1
    assert seconds_en(" ".join(["word"] * 140)) == pytest.approx(60.0)
    assert syllables_zh("面積 1.76 萬") == 2 + 5 + 1 + 1
    assert seconds_zh("字" * 240) == pytest.approx(60.0)


def test_a_list_of_names_prints_as_a_sentence_and_an_empty_one_stops_the_build():
    assert render_value(["fold14", "rfold14"], "name", "slide") == "fold14 and rfold14"
    assert render_value(["fold14", "rfold14"], "name", "zh") == "fold14、rfold14"
    with pytest.raises(TemplateError):
        render_value([], "name", "slide")
