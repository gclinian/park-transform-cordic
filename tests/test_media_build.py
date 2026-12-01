"""The shareable images and the animation (analysis/media.py, make media).

* the committed docs/media is what the build writes, and nothing else is there;
* the images are 1600 x 900, the GIF and MP4 within the platforms' limits,
  and the README states each file's real size;
* every number drawn resolves to a claim and prints its current value; every
  digit outside a number is an allowed constant;
* every text is legible at 400 px wide, inside its image and clear of other
  text;
* each rule is shown to fail on a doctored input.

No EDA tool is needed (about 20 s: the build draws every image and encodes the
animation once per module).
"""
from __future__ import annotations

import csv
import io
import os
import re
import socket
from dataclasses import replace

import pytest
from PIL import Image

from analysis import media as M
from analysis.media_numbers import STYLES, markers, plain, resolve, stray_numbers
from analysis.sources import ROOT


@pytest.fixture(scope="module")
def built():
    return M.expected_files(ROOT)


def test_every_committed_file_is_what_the_build_writes(built):
    _, files = built
    for rel, data in files.items():
        assert (ROOT / rel).read_bytes() == data, f"{rel} is stale: run make media"
    on_disk = {f"{M.MEDIA}/{p.name}" for p in (ROOT / M.MEDIA).iterdir()}
    assert on_disk == set(files)


def test_the_images_are_sixteen_by_nine_and_the_animation_within_the_limits(built):
    _, files = built
    for f in (M.HERO, M.DESIGN, M.ROTATOR):
        assert Image.open(io.BytesIO(files[f])).size == (1600, 900), f
    gif = Image.open(io.BytesIO(files[M.GIF]))
    assert gif.n_frames > 1 and gif.info.get("loop") == 0
    assert gif.size[0] <= 1280 and len(files[M.GIF]) < 5_000_000
    info = M.mp4_info(files[M.MP4])
    assert info["codec"] == "h264" and info["pix_fmt"] == "yuv420p"
    assert 0 < info["duration_s"] < 120
    assert info["size"] == gif.size


def test_the_readme_lists_every_file_with_its_size_and_claims(built):
    b, files = built
    text = files[M.README].decode()
    for f in (M.HERO, M.DESIGN, M.ROTATOR, M.GIF, M.MP4, M.NUMBERS):
        name = os.path.basename(f)
        row = next(line for line in text.splitlines() if line.startswith(f"| [`{name}`]"))
        assert M.human(len(files[f])) in row, name
        for cid in b.claims_used.get(f, []):
            assert f"`{cid}`" in row, (name, cid)


def test_every_number_drawn_resolves_to_its_claim(built):
    b, files = built
    drawn = [it for it in b.items if it.role in ("text", "scale")]
    assert drawn
    assert not M.number_problems(b.items, b.R)
    n_markers = 0
    for it in drawn:
        for printed, cid, key, style in markers(it.marked):
            n_markers += 1
            assert cid in b.R and key in b.R[cid].values
    assert n_markers >= 30
    rows = list(csv.DictReader(io.StringIO(files[M.NUMBERS].decode())))
    printed = {(r["file"], r["printed"]) for r in rows}
    for it in drawn:
        for p, *_ in markers(it.marked):
            assert (os.path.basename(it.file), p) in printed
    for r in rows:
        assert r["claim"] in b.R and r["sources"], r


def test_every_text_is_legible_at_phone_width_inside_and_apart(built):
    b, _ = built
    assert not b.problems()
    for it in b.items:
        width = M.W if it.file in (M.HERO, M.DESIGN, M.ROTATOR) else b.sizes[it.file][0]
        assert it.px * M.PHONE_W / width >= 7.5 or it.file in (M.GIF, M.MP4), it.marked
    # the caption band of the animation is legible when the 1200 px frame is shown 400 px wide
    for it in b.items:
        if it.file in (M.GIF, M.MP4):
            assert it.px * M.PHONE_W / b.sizes[it.file][0] >= 9.5


def test_the_animation_shows_the_smallest_core(built):
    b, _ = built
    cfg = b.smallest_default()
    assert b.anim["config"] == cfg and b.anim["source"] == f"results/robot/arm_{cfg}_rtl.gif"
    area = {c: float(b.ctx.row(c)["syn_common_area_um2"]) for c in M.DEFAULTS}
    assert min(area, key=area.get) == cfg


# ------------------------------------------------------------ rules can fail

def _item(text, px=30.0, bbox=(100, 100, 300, 140), role="text", file=M.HERO):
    return M.TextItem(file, role, text, px, bbox)


def test_a_number_typed_into_an_image_is_caught(built):
    b, _ = built
    assert M.number_problems([_item("cell area 18,972 µm²")], b.R)
    assert not M.number_problems([_item("fold14 and lut256, N = 14, SAED 32 nm")], b.R)
    good = resolve("{tech.folding:fold_area|area}", b.R, "en")
    assert not M.number_problems([_item(good)], b.R)
    wrong = good.replace(plain(good), "18,000 µm²")
    assert M.number_problems([_item(wrong)], b.R)
    # a scale-bar length is allowed only as a scale bar, a tick label only as a number
    assert not M.number_problems([_item("50 µm", role="scale")], b.R)
    assert M.number_problems([_item("50 µm")], b.R)
    assert M.number_problems([_item("about 3x", role="axis")], b.R)


def test_small_outside_and_overlapping_text_is_caught():
    assert M.text_problems([_item("a", px=20)], 1600, 900)
    assert M.text_problems([_item("a", bbox=(1500, 100, 1650, 140))], 1600, 900)
    assert M.text_problems([_item("a", bbox=(4, 100, 100, 140))], 1600, 900)
    assert M.text_problems([_item("a", bbox=(100, 100, 300, 140)), _item("b", bbox=(250, 120, 400, 160))],
                           1600, 900)
    assert not M.text_problems([_item("a", bbox=(100, 100, 300, 140)), _item("b", bbox=(100, 141, 300, 180))],
                               1600, 900)


def test_a_changed_claim_statement_stops_the_images_relying_on_it(built):
    b, _ = built
    assert not M.check_basis(b.R, M.BASIS)
    R = dict(b.R)
    r = R["tech.rotator"]
    R["tech.rotator"] = replace(r, claim=replace(r.claim, statement="the rotators' clock is slower beyond the "
                                                                    "variation"))
    bad = M.check_basis(R, M.BASIS)
    assert any("rotator.png" in x and "tech.rotator" in x for x in bad)


def test_a_wrong_size_a_wide_gif_and_a_long_video_are_caught(built, monkeypatch):
    _, files = built
    buf = io.BytesIO()
    Image.new("RGB", (1600, 901), "white").save(buf, "PNG")
    assert M.media_file_problems({M.HERO: buf.getvalue()})
    frames = [Image.new("P", (1300, 100), i) for i in range(2)]
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], loop=0)
    assert any("wide" in p for p in M.media_file_problems({M.GIF: buf.getvalue()}))
    monkeypatch.setattr(M, "GIF_LIMIT_BYTES", 1000)
    assert any("bytes" in p for p in M.media_file_problems({M.GIF: files[M.GIF]}))
    monkeypatch.setattr(M, "MP4_MAX_S", 1.0)
    assert any("duration" in p for p in M.media_file_problems({M.MP4: files[M.MP4]}))


def test_every_style_prints_a_number_the_checks_accept():
    for style, (en, zh) in STYLES.items():
        for v in (0.0, 1.5, 12345.678, -52.3):
            for s in (en(v), zh(v)):
                assert re.search(r"\d", s), (style, s)
    assert stray_numbers("lut256 and 16-bit words and [COURSE NAME]") == []
    assert stray_numbers("17,568 µm²") == ["17,568"]


def test_no_site_path_or_name_is_written(built):
    _, files = built
    names = {n for n in (os.environ.get("USER"), os.environ.get("LOGNAME"), socket.gethostname().split(".")[0])
             if n and len(n) > 2}
    for rel, data in files.items():
        if rel.endswith((".md", ".csv")):
            t = data.decode()
            assert not re.search(r"(?<![\w.:])/(?:home|usr|tmp|mnt|net|opt|nfs|Users|scratch)/", t), rel
            for n in names:
                assert not re.search(rf"\b{re.escape(n)}\b", t), rel


def test_the_makefile_has_the_media_targets():
    mk = (ROOT / "Makefile").read_text()
    assert re.search(r"^media: report ## ", mk, re.M)
    assert re.search(r"^media-check: report-check ## ", mk, re.M)
    assert "python -m analysis.media --check" in mk
    assert mk.index("\nmedia:") < mk.index("\nclean:")


def test_each_drawn_number_carries_its_own_kind(built):
    _, files = built
    rows = list(csv.DictReader(io.StringIO(files[M.NUMBERS].decode())))
    for r in rows:
        if re.search(r"results/(?:gls/energy_area_time\.csv: est_|pnr/power\.csv: \w*energy)", r["sources"]):
            assert r["kind"] == "estimated", r
        if r["claim"] == "ans.throughput" and r["key"] == "ratio":
            assert r["kind"] == "derived from measured values", r
        assert r["kind"] != "per number (stated with each value)", r


def test_a_style_set_by_the_slide_figures_does_not_change_the_images():
    """The slide build sets its own matplotlib style; in one process the media must still draw the committed
    images (each builder draws inside its own rc_context)."""
    import matplotlib

    from slides import figures as SFIG
    with matplotlib.rc_context():
        SFIG.setup_style()                       # what an earlier slide build in this process leaves behind
        images = M.Build(ROOT).images()
    for f, data in images.items():
        assert data == (ROOT / f).read_bytes(), f
