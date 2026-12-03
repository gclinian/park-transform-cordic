"""Build the deliverables that quote the claims: ``report/REPORT.md``, the
generated blocks of ``README.md`` and of ``docs/related_work.md``.

``python -m report``            evaluate every claim, write the three files
``python -m report --check``    fail if a claim's statement no longer holds, if
                                a committed file differs from what the build
                                writes, or if a relative link does not resolve
``python -m report claims``     list every claim: id, kind, stage, values,
                                files and columns
``python -m report claims --check``
                                evaluate every claim and its assertion only

The report is rendered from ``report/REPORT.template.md``: ``{{claim:ID}}``
is a claim's sentence with every number linked to its source, ``{{table:ID}}``
a table claim, ``{{appendix}}`` the list of every claim. The README and
related_work.md keep their hand-written text; only the blocks between
``<!-- BEGIN generated: NAME -->`` and ``<!-- END generated: NAME -->`` are
rewritten. A template or block may contain no number of its own that is not
a constant of the brief or the design contract (tests/test_report_numbers.py).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from analysis.sources import ROOT
from report.claims import (REGISTRY, SECTIONS, ClaimFailure, Context, Result, by_id, context_from_files,
                           evaluate)
from analysis.pareto import RING_RULE
from report.provenance import REPORT, markdown, pretty

TEMPLATE = "report/REPORT.template.md"
README = "README.md"
RELATED = "docs/related_work.md"

PLACEHOLDER = re.compile(r"\{\{(claim|table|appendix|stages|text|references)(?::([\w.]+))?\}\}")
REFERENCES = "docs/references.md"
CITATION = re.compile(r"(?<![\w`])\[(\d{1,2})\](?!\()")
BLOCK = re.compile(r"(<!-- BEGIN generated: ([\w-]+)[^>]*-->\n)(.*?)(<!-- END generated: \2 -->)", re.S)


class BuildError(RuntimeError):
    """A template names an unknown claim, or a generated block is malformed."""


def anchor(cid: str) -> str:
    return f"claim-{cid}"


def cite(r: Result, doc: str) -> str:
    """A claim's sentence for ``doc``: numbers linked, units pretty, and a
    superscript link to its entry in the report's appendix."""
    href = f"#{anchor(r.claim.id)}" if doc == REPORT else os.path.relpath(REPORT, os.path.dirname(doc) or ".") + \
        f"#{anchor(r.claim.id)}"
    return f"{pretty(markdown(r.marked, doc))} <sup>[{r.claim.id}]({href})</sup>"


def table_md(r: Result, doc: str) -> str:
    return pretty(markdown(r.marked, doc))


# ------------------------------------------------------------------ appendix

STAGE_KEYS_ORDER = ("contract", "params", "design_files", "figures", "rtl_regression", "rtl_accuracy", "acc_bounds",
                    "acc_decomp", "acc_model", "rtl_cycles", "rtl_gaps", "rtl_waveform", "workload", "syn",
                    "derived_syn", "variation", "syn_constraints", "gls", "gls_activity", "gls_rate", "gls_sim", "pnr",
                    "pnr_noise", "pnr_sim", "pnr_power", "derived_pnr", "robot", "records", "mixed")


def _cell(s: str) -> str:
    return s.replace("|", "/").replace("\n", " ")


SHORT_KIND = {"measured": "measured", "estimated": "estimate", "predicted": "predicted",
              "derived from measured values": "derived", "design value": "design value",
              "provenance (recorded by the runs)": "record", "target": "target", "assumed": "assumed"}


def kinds_of(r: Result) -> list[str]:
    """``kind, stage`` of every number a claim prints, in order."""
    return [f"{SHORT_KIND[k]}, {'+'.join(st)}" for k, st in r.number_kinds()]


def appendix(results: list[Result]) -> str:
    out = ["| Claim | Values, in the order the sentence prints them, each with its kind and stage | Kind | Stage | "
           "Source of each number (file: columns) | Declared reads |",
           "|---|---|---|---|---|---|"]
    for r in results:
        c = r.claim
        vals = "; ".join(f"{t} ({k})" for t, k in zip(r.number_texts(), kinds_of(r))) or "(no number)"
        stages = list(dict.fromkeys(st for _, sts in r.number_kinds() for st in sts)) or [c.stage]
        by_file: dict[str, list[str]] = {}
        for f, col in r.sources():
            if col and col not in by_file.setdefault(f, []):
                by_file[f].append(col)
            by_file.setdefault(f, [])
        srcs = "<br>".join(f"`{f}`" + (f": {', '.join(cols)}" if cols else "") for f, cols in sorted(by_file.items()))
        out.append(f"| <a id=\"{anchor(c.id)}\"></a>`{c.id}` | {_cell(pretty(vals))} | {c.kind} | "
                   f"{', '.join(f'`{x}`' for x in stages)} | {_cell(srcs) or '(none)'} | "
                   f"{'<br>'.join(_cell(code_span(x)) for x in c.reads)} |")
    return "\n".join(out)


def code_span(text: str) -> str:
    """``text`` with every path written as code, so that a placeholder such as
    ``<campaign>`` in it is shown, not taken for HTML."""
    return re.sub(r"((?:results|params|docs|analysis|syn|rtl)/\S*?)(?=[:,;]|\s|$)", r"`\1`", text)


def stage_legend(ctx: Context, results: list[Result]) -> str:
    from report.claims import stage_text
    used = []
    for r in results:
        for k in [r.claim.stage] + [st for _, sts in r.number_kinds() for st in sts]:
            if k not in used:
                used.append(k)
    order = [k for k in STAGE_KEYS_ORDER if k in used] + [k for k in used if k not in STAGE_KEYS_ORDER]
    return "\n".join(f"- `{k}`: {stage_text(ctx, k)}" for k in order)


# ------------------------------------------------------------------- report

def render_report(ctx: Context, results: list[Result], template: str, root: Path = ROOT) -> str:
    R = by_id(results)

    def rep(m):
        kind, cid = m.group(1), m.group(2)
        if kind == "appendix":
            return appendix(results)
        if kind == "stages":
            return stage_legend(ctx, results)
        if kind == "references":
            return m.group(0)
        if kind == "text":
            if cid not in TEXTS:
                raise BuildError(f"{TEMPLATE}: unknown text {cid}")
            return TEXTS[cid]
        if cid not in R:
            raise BuildError(f"{TEMPLATE}: unknown claim {cid}")
        return table_md(R[cid], REPORT) if kind == "table" else cite(R[cid], REPORT)
    out = PLACEHOLDER.sub(rep, template)
    body = out.split("{{references}}")[0]
    return out.replace("{{references}}", reference_list(sorted({int(n) for n in CITATION.findall(body)}), root))


def reference_entries(root: Path = ROOT) -> dict[int, str]:
    """Every entry of docs/references.md, its reading label and long links left to that file."""
    text = (root / REFERENCES).read_text()
    out = {}
    for m in re.finditer(r"^\[(\d+)\] (.*?)(?:\n\n|\Z)", text, re.S | re.M):
        e = " ".join(m.group(2).split())
        e = e.split("**[")[0].strip()
        e = re.sub(r"\[Online\]\. Available: \S+", "", e)
        e = re.sub(r"\(accessed [^)]*\)", "", e)
        e = re.sub(r"\s+", " ", e).strip()
        e = re.sub(r"\.(?:\s*\.)+", ".", e).rstrip(".") + "."
        out[int(m.group(1))] = e
    return out


def reference_list(numbers: list[int], root: Path = ROOT) -> str:
    entries = reference_entries(root)
    missing = [n for n in numbers if n not in entries]
    if missing:
        raise BuildError(f"{TEMPLATE}: cites {missing}, which {REFERENCES} does not list")
    return "\n".join(f"- [{n}] {entries[n]}" for n in numbers)


def used_claims(template: str) -> list[str]:
    return [m.group(2) for m in PLACEHOLDER.finditer(template) if m.group(2) and m.group(1) != "text"]


# Wording generated from the code that defines it, so a caption says what the code does.
TEXTS = {"ring_rule": RING_RULE}


# ------------------------------------------------------- generated blocks

MEASURED_LEAD = ("**Measured** (generated by `make report` from `results/`; every number links to its file, and each "
                 "sentence to its claim in `report/claims.py`):")


def readme_blocks(R: dict[str, Result]) -> dict[str, str]:
    d = README
    return {
        "five-designs": table_md(R["table.five"], d) + "\n\n" + (
            "*The five default designs. Peak error: largest component error of the RTL outputs against a float64 "
            "rotation over every tested vector of norm <= 1 (the target is 0.01 p.u.). Area: standard-cell area of "
            "the SAED 32 nm educational library after synthesis at one common clock constraint. Clocks: the "
            "shortest passing point of a ladder of trial periods, after synthesis (slow corner, wire-load model, "
            "ideal clock) and after place and route (signed off on two corners). Time per transform: initiation "
            "interval (II) times the post-synthesis clock. Energy: tool estimates for a full-rate stream of random "
            "vectors. Each column header links to its source file.*"),
        "answer": "\n\n".join(cite(R[c], d) for c in ("rq1.brief_order", "ans.cost_conditions", "ans.fold_price",
                                                    "rq1.rotators",
                                                    "ans.throughput", "rq2.answer")),
        "conditions": "**Conditions.** " + cite(R["ans.conditions"], d),
        "run-times": cite(R["repro.times"], d),
        "clean-run": cite(R["repro.clean_run"], d),
        "versions": cite(R["repro.versions"], d),
    }


def related_blocks(R: dict[str, Result], text: str) -> dict[str, str]:
    d = RELATED
    blocks = {
        "cordic-measured": MEASURED_LEAD + " " + " ".join(cite(R[c], d) for c in ("acc.bounds",)),
        "lut-measured": MEASURED_LEAD + " " + " ".join(cite(R[c], d) for c in ("acc.lut_edge",)),
        "prediction-pair": MEASURED_LEAD + " " + cite(R["rw.prediction_pair"], d),
        "implementations": MEASURED_LEAD + " " + " ".join(cite(R[c], d) for c in ("rw.folding", "rw.registers",
                                                                                     "rw.rom")),
        "techniques": MEASURED_LEAD + " " + " ".join(cite(R[c], d) for c in ("rw.loop_bound", "tech.depth",
                                                                                "tech.iterations")),
    }
    existing = {m.group(2): m.group(3) for m in BLOCK.finditer(text)}
    blocks["cordic-table"] = fill_table(existing.get("cordic-table", ""), R["rw.cordic_table"], d, key_col=0,
                                        cols=(-2, -1))
    blocks["lut-table"] = fill_table(existing.get("lut-table", ""), R["rw.lut_table"], d, key_col=0, cols=(-1,))
    return blocks


def _split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def fill_table(body: str, r: Result, doc: str, key_col: int, cols: tuple[int, ...]) -> str:
    """The Markdown table ``body`` with the cells ``cols`` of every data row
    replaced by the claim's values for that row's key (first column); every
    other cell is kept as written."""
    cells = r.values["cells"]
    lines = body.rstrip("\n").split("\n")
    if len(lines) < 3 or not lines[0].startswith("|"):
        raise BuildError(f"{doc}: the block for {r.claim.id} does not hold a Markdown table")
    out = lines[:2]
    seen = set()
    for line in lines[2:]:
        row = _split_row(line)
        key = row[key_col]
        if key not in cells:
            raise BuildError(f"{doc}: table row '{key}' has no value in claim {r.claim.id}")
        seen.add(key)
        vals = cells[key] if isinstance(cells[key], tuple) else (cells[key],)
        for c, v in zip(cols, vals):
            row[c] = pretty(markdown(v, doc))
        out.append("| " + " | ".join(row) + " |")
    missing = set(cells) - seen
    if missing:
        raise BuildError(f"{doc}: claim {r.claim.id} has values for rows the table lacks: {sorted(missing)}")
    return "\n".join(out) + "\n"


def replace_blocks(text: str, blocks: dict[str, str], doc: str) -> str:
    found = {m.group(2) for m in BLOCK.finditer(text)}
    missing = set(blocks) - found
    if missing:
        raise BuildError(f"{doc}: no generated block named {sorted(missing)}")

    def rep(m):
        name = m.group(2)
        if name not in blocks:
            raise BuildError(f"{doc}: unknown generated block {name}")
        body = blocks[name].rstrip("\n") + "\n"
        return m.group(1) + body + m.group(4)
    return BLOCK.sub(rep, text)


# ----------------------------------------------------------------- links

LINK = re.compile(r"!?\[(?:[^\]\[]|\[[^\]]*\])*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HTML_SRC = re.compile(r"<(?:img|a|source)\b[^>]*?\b(?:src|href)=\"([^\"]+)\"")
HTML_ID = re.compile(r"<a id=\"([^\"]+)\"")


def heading_anchor(h: str) -> str:
    """GitHub's anchor of a Markdown heading."""
    h = re.sub(r"[`*]", "", h.strip().lower())
    h = re.sub(r"[^\w\- ]", "", h)
    return h.replace(" ", "-")


def anchors_of(text: str) -> set[str]:
    out = set(HTML_ID.findall(text))
    for line in text.splitlines():
        m = re.match(r"#{1,6}\s+(.*)", line)
        if m:
            out.add(heading_anchor(m.group(1)))
    return out


def strip_code(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    return re.sub(r"`[^`\n]*`", "", text)


def broken_links(doc: str, text: str, root: Path = ROOT, texts: dict[str, str] | None = None) -> list[str]:
    """Relative links and images of ``doc`` whose file (or anchor) does not exist."""
    texts = texts or {}
    bad = []
    body = strip_code(text)
    for target in LINK.findall(body) + HTML_SRC.findall(body):
        if re.match(r"[a-z]+:", target):
            continue
        path, _, frag = target.partition("#")
        rel = os.path.normpath(os.path.join(os.path.dirname(doc), path)) if path else doc
        if path and not (root / rel).exists():
            bad.append(f"{doc}: {target} (no file {rel})")
            continue
        if frag and rel.endswith(".md"):
            t = texts.get(rel)
            if t is None:
                t = text if rel == doc else (root / rel).read_text()
            if frag not in anchors_of(t):
                bad.append(f"{doc}: {target} (no anchor #{frag} in {rel})")
    return bad


# -------------------------------------------------------------------- build

def render_all(root: Path = ROOT, ctx: Context | None = None) -> tuple[dict[str, str], list[Result]]:
    """Every file the build writes, as text, and the evaluated claims. Raises
    ClaimFailure when a claim no longer holds."""
    ctx = ctx or context_from_files(root)
    results = evaluate(ctx)
    R = by_id(results)
    template = (root / TEMPLATE).read_text()
    out = {REPORT: render_report(ctx, results, template, root)}
    readme = (root / README).read_text()
    out[README] = replace_blocks(readme, readme_blocks(R), README)
    related = (root / RELATED).read_text()
    out[RELATED] = replace_blocks(related, related_blocks(R, related), RELATED)
    return out, results


def write(root: Path = ROOT) -> list[str]:
    files, _ = render_all(root)
    for rel, text in files.items():
        (root / rel).write_text(text)
    return list(files)


def check(root: Path = ROOT) -> list[str]:
    try:
        files, _ = render_all(root)
    except (ClaimFailure, BuildError) as e:
        return [str(e)]
    problems = []
    for rel, text in files.items():
        if (root / rel).read_text() != text:
            problems.append(f"stale: {rel} (run `make report` and commit)")
        problems += broken_links(rel, text, root, files)
    return problems


def list_claims(results: list[Result]) -> str:
    lines = []
    for r in results:
        c = r.claim
        lines.append(f"{c.id}  [{c.kind}; stage {c.stage}; section {SECTIONS[c.section]}]"
                     f"  {'holds' if r.holds else 'DOES NOT HOLD'}")
        if c.statement:
            lines.append(f"  statement: {c.statement}")
        lines.append(f"  values:    {'; '.join(f'{t} ({k})' for t, k in zip(r.number_texts(), kinds_of(r))) or '(no number)'}")
        for f, col in r.sources():
            lines.append(f"  source:    {f}: {col}")
        for x in c.reads:
            lines.append(f"  reads:     {x}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m report", description=__doc__.splitlines()[0])
    ap.add_argument("what", nargs="?", choices=["build", "claims"], default="build",
                    help="build the deliverables (default) or list the claims")
    ap.add_argument("--check", action="store_true",
                    help="build: compare with the committed files; claims: evaluate every assertion only")
    args = ap.parse_args(argv)
    if args.what == "claims":
        ctx = context_from_files()
        results = evaluate(ctx, strict=False)
        if args.check:
            bad = [r for r in results if not r.holds]
            for r in bad:
                print(f"{r.claim.id}: expected '{r.claim.statement}'; now: {r.text}", file=sys.stderr)
            print(f"{len(results) - len(bad)} of {len(results)} claims hold")
            return 1 if bad else 0
        print(list_claims(results))
        return 0
    if args.check:
        problems = check()
        for p in problems:
            print(p, file=sys.stderr)
        if problems:
            return 1
        print(f"{REPORT}, {README} and {RELATED} are up to date; {len(REGISTRY)} claims hold")
        return 0
    for rel in write():
        print(rel)
    return 0
