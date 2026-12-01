"""The post drafts for X and LinkedIn (analysis/social.py, written by make media).

* the drafts keep every rule: thread length, X's weighted length per post,
  LinkedIn word counts, the first post standing alone with the hero image and
  the AI statement, hashtags, emoji, wording the data does not carry;
* every number in a draft resolves to a claim, and numbers.md lists it;
* X's length count and the word count are what the platforms count;
* each rule is shown to fail on a doctored draft;
* social/ is not committed.

No EDA tool is needed.
"""
from __future__ import annotations

import re
from dataclasses import replace

import pytest

from analysis import social as S
from analysis.media_numbers import markers, plain, resolve, stray_numbers, words, x_length
from analysis.sources import ROOT
from report.claims import by_id, context_from_files, evaluate


@pytest.fixture(scope="module")
def ctx_R():
    ctx = context_from_files()
    return ctx, by_id(evaluate(ctx))


@pytest.fixture(scope="module")
def drafts(ctx_R):
    ctx, R = ctx_R
    return S.build(R, ctx)


def test_the_drafts_keep_every_rule(drafts):
    assert not S.rule_problems(drafts)
    kinds = {(d.kind, d.lang) for d in drafts.drafts}
    assert kinds == {("x", "en"), ("x", "zh"), ("linkedin", "en"), ("linkedin", "zh")}
    for d in drafts.drafts:
        if d.kind == "x":
            assert S.THREAD_MIN <= len(d.texts) <= S.THREAD_MAX
            assert all(x_length(t) <= 280 for t in d.texts)
            assert d.images[0] == "docs/media/hero.png"
            assert all(d.images[:-1]) and len(set(d.images[:-1])) == len(d.images) - 1
        else:
            assert 150 <= words(d.texts[0], d.lang) <= 300


def test_every_image_a_post_names_exists():
    for p in S.THREAD:
        if p.image:
            assert (ROOT / p.image).exists(), p.image


def test_every_number_in_the_drafts_resolves_to_a_claim(drafts):
    numbers_md = drafts.files()[f"{S.SOCIAL}/numbers.md"]
    for d in drafts.drafts:
        for t in d.texts:
            assert not stray_numbers(t), (d.name, stray_numbers(t))
            for printed, cid, key, _ in markers(t):
                assert cid in drafts.R and key in drafts.R[cid].values
                assert f"| {printed} | `{cid}` ({key}) |" in numbers_md, (d.name, printed)
    assert len(drafts.numbers) >= 40


def test_english_and_chinese_say_the_same_numbers(drafts):
    by = {(d.kind, d.lang): d for d in drafts.drafts}
    for kind in ("x", "linkedin"):
        en = [(c, k) for t in by[(kind, "en")].texts for _, c, k, _ in markers(t)]
        zh = [(c, k) for t in by[(kind, "zh")].texts for _, c, k, _ in markers(t)]
        assert sorted(en) == sorted(zh), kind


def test_the_drafts_say_what_was_known_and_what_is_estimated(drafts):
    by = {(d.kind, d.lang): "\n".join(plain(t) for t in d.texts) for d in drafts.drafts}
    for kind in ("x", "linkedin"):
        assert "known technique" in by[(kind, "en")]
        assert "已知的技術" in by[(kind, "zh")]
        assert "estimate" in by[(kind, "en")]
        assert "估計" in by[(kind, "zh")]


def test_x_length_counts_links_cjk_and_latin():
    assert x_length("abc def") == 7
    assert x_length("see https://github.com/[YOUR-GITHUB-NAME]/park-transform-cordic") == 4 + 23
    assert x_length("中文") == 4 and x_length("，") == 2
    assert x_length("15.0× µm²") == len("15.0× µm²")          # ×, µ and ² are Latin-1: weight 1
    assert words("one two, three", "en") == 3
    assert words("四個字詞 RTL", "zh") == 3


# ------------------------------------------------------------ rules can fail

def _doctored(drafts, name, fn):
    out = []
    for d in drafts.drafts:
        out.append(replace(d, texts=[fn(t) for t in d.texts]) if d.name == name else d)
    return replace(drafts, drafts=out)


@pytest.mark.parametrize("name, fn, expect", [
    ("x_thread_en.md", lambda t: t + " " + "x" * 40, "over 280"),
    ("x_thread_en.md", lambda t: t + " 17,568 µm²", "come from no claim"),
    ("x_thread_en.md", lambda t: t + " #a #b #c #d", "hashtags"),
    ("x_thread_en.md", lambda t: t + " \U0001F680", "emoji"),
    ("x_thread_en.md", lambda t: t.replace("Claude Code", "an assistant"), "AI coding agent"),
    ("linkedin_en.md", lambda t: t + " This novel design is the best.", "claims more"),
    ("linkedin_en.md", lambda t: t + " word" * 40, "words"),
    ("linkedin_zh.md", lambda t: t.replace("[TEAMMATES TO CREDIT]", "某人"), "placeholder"),
    ("x_thread_zh.md", lambda t: t + "首創", "claims more"),
])
def test_a_doctored_draft_breaks_a_rule(drafts, name, fn, expect):
    probs = S.rule_problems(_doctored(drafts, name, fn))
    assert any(expect in p and name in p for p in probs), probs


def test_a_thread_too_short_or_without_the_hero_is_caught(drafts):
    d = next(x for x in drafts.drafts if x.name == "x_thread_en.md")
    short = replace(drafts, drafts=[replace(d, texts=d.texts[:3], images=d.images[:3])])
    assert any("posts, not" in p for p in S.rule_problems(short))
    nohero = replace(drafts, drafts=[replace(d, images=["docs/media/rotator.png"] + d.images[1:])])
    assert any("hero" in p for p in S.rule_problems(nohero))


def test_a_changed_claim_statement_stops_the_drafts(ctx_R):
    ctx, R = ctx_R
    R = dict(R)
    r = R["ans.throughput"]
    R["ans.throughput"] = replace(r, claim=replace(r.claim, statement="the pipelined core helps the loop"))
    with pytest.raises(Exception, match="ans.throughput"):
        S.build(R, ctx)


def test_resolve_marks_every_number(ctx_R):
    _, R = ctx_R
    out = resolve("{tech.rotator:rfold14_area_pct|spct1} and {ans.throughput:ratio|x1}", R, "en")
    assert [m[1] for m in markers(out)] == ["tech.rotator", "ans.throughput"]
    assert plain(out).startswith("−")


def test_social_is_not_committed():
    gi = (ROOT / ".gitignore").read_text().splitlines()
    assert "/social/" in gi
    assert "[YOUR-GITHUB-NAME]" in S.REPO


def test_numbers_md_gives_each_number_its_own_kind(drafts):
    md = drafts.files()[f"{S.SOCIAL}/numbers.md"]
    rows = [l for l in md.splitlines() if l.startswith("| ") and "`" in l]
    assert rows
    for line in rows:
        cells = [c.strip() for c in line.strip("|").split("|")]
        if re.search(r"energy_area_time\.csv`: est_|pnr/power\.csv`: \w*energy", cells[-1]):
            assert cells[3] == "estimated", line
            assert "post-route" in cells[4] or "pnr" in cells[-1] or "estimate" in cells[4], line
        assert cells[3] != "per number (stated with each value)", line
