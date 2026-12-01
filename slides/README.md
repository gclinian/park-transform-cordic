# The narrated deck (draft for the team)

`park_transform.pptx` is the deck the course asks for: one PowerPoint file in which the students record their own narration, at most ten minutes. It is a **draft built by a script** (`make slides`, from `build_slides.py`), not a file to edit by hand while the results can still change: every number on the slides and in the narration is computed from the measurements by the registry of claims (`report/claims.py`) when the deck is built, and `make slides-check` fails when a committed file is stale or a rule below is broken.

| File | What it is |
|---|---|
| `park_transform.pptx` | the deck: 16:9, one finding per slide, speaker notes with the narration and its time budget on every slide |
| [`preview/`](preview/) | one image per slide, drawn from the same layout description as the deck, to look at without PowerPoint |
| [`script.md`](script.md), [`script_zh.md`](script_zh.md) | the narration with its timings, in English and in Traditional Chinese (Taiwan); drafts to make your own |
| `numbers.csv` | every number of the slides and of both narrations: its claim, value, kind (measured, estimated, derived, predicted, design value), stage and source file and column |
| `figures.csv`, `figures/` | every figure: what drew it, its size and smallest text, the claims it illustrates and the files it read |
| `deck.json` | the layout description itself, every number still marked with its claim |
| `content.py` | what the slides and the narration say: titles, lines, notes, and the claim statements each slide relies on |
| `figures.py`, `layout.py`, `numbers.py`, `rules.py`, `build_slides.py` | the figures, the deck and preview writer, the number formats, the checks and the builder |

## What the build checks

`make slides-check` (and `tests/test_slides_*.py`) read the committed deck back with python-pptx and fail when:

- a slide has no title or no speaker notes;
- the text of a box does not fit it when set in Arial's widths (Liberation Sans), which are wider than Calibri's;
- a shape lies outside the slide or overlaps another, a text is below 16 pt or in another font than Calibri;
- a picture is stretched, embedded below 96 or above 400 pixels per inch of its box, or has no alternative text;
- the narration of a slide is longer than its time budget at 140 words per minute (English) or 240 syllables per minute (Chinese), the budgets add up to more than 8 min 8 s, or the whole narration would take more than 9 min 30 s for a slower speaker (120 words or 200 syllables per minute), which leaves the rest of the 10 minutes for slide changes;
- a number in the slide text or the notes does not come from a claim, or is not that claim's current value;
- a claim a slide relied on no longer holds, or now states something else (then reword the slide in `content.py`);
- a placeholder for the team is not marked `[TEAM ...]` or `[MEMBER ...]` in red, or a to-do is left;
- a committed file differs from what the build writes.

## What only PowerPoint can show: check these before recording

No PowerPoint or LibreOffice was available where the deck was built, so the previews are drawn with the same boxes, wrapping and pictures, but with Carlito (Calibri's metric twin) in place of Calibri. Open the deck in PowerPoint and check:

1. **Text.** Every slide in Normal view: no text box shows a cut-off last line or an automatic shrink (the boxes are set to no autofit), titles wrap as in `preview/`.
2. **The animation.** Slide show on the robot slide: the GIF plays and loops. It is drawn from the RTL runs' traces at slide size, so its labels are as large as the slide text; in a PDF export it shows its first frame, the arm at the top of the lift beside both traces.
3. **Notes.** Notes Page view: each slide's narration and time budget are there; Chinese text in `script_zh.md` displays in your editor.
4. **Recording.** Record Slide Show, slide by slide, and compare each slide's recorded time with its budget; File > Export > Create a Video only if the course asks for a video as well.
5. **Placeholders.** Replace every red `[TEAM ...]` and `[MEMBER ...]` text (title slide, AI-usage page, notes). Either write them into `content.py` (`TEAM`, `MEMBERS`, `AI_BLOCKS` and the notes) and run `make slides` again, which keeps every check, or edit a copy of the deck once the results are final: `make slides` overwrites `park_transform.pptx`.
6. **Your reading.** The AI-usage page must say what each of you read, checked and re-derived; the course requires that you read and analyse the reference papers yourselves.
