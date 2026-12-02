#!/usr/bin/env python3
"""Compare a regenerated results/ and docs/figures with a commit, and record it.

    python scripts/reproducibility.py compare --before <commit> --steps build/all/steps.csv
    python scripts/reproducibility.py report

`make all` runs both at its end (target `reproducibility`), with the commit it
started from.  ``compare`` reads every file under results/ and docs/figures in
that commit and in the working tree and sorts each one into

  identical   the same bytes;
  volatile    differences only in fields that record when or how long
              something ran: dates and clock times, wall and tool run times,
              and the SHA-256 of a file whose own differences are volatile
              (a fixed point over the whole tree), or, for a PNG, its metadata
              with identical pixels;
  different   anything else: a measured number, a line, a column;
  added / removed  a file only in the working tree / only in the commit.

It writes results/reproducibility.csv (one row per file), results/
reproducibility_steps.csv (the steps of `make all` with their wall times, from
build/all/steps.csv) and results/reproducibility_run.json (the commit, the
tool versions the results record).  ``report`` joins the file rows with the
explanations in scripts/reproducibility_notes.csv (a glob per path) and
writes the explanation column and results/REPRODUCIBILITY.md; a file that is
neither identical nor volatile and matches no note is listed as unexplained.
``report`` reads only committed files, so the record regenerates in a fresh
clone (tests/test_reproducibility.py checks that).
"""

from __future__ import annotations

import argparse
import csv
import difflib
import fnmatch
import hashlib
import io
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TREES = ("results", "docs/figures")
FILES_CSV = "results/reproducibility.csv"
STEPS_CSV = "results/reproducibility_steps.csv"
RUN_JSON = "results/reproducibility_run.json"
REPORT_MD = "results/REPRODUCIBILITY.md"
NOTES = "scripts/reproducibility_notes.csv"
# The record itself is not compared (it describes the comparison).
OWN = {FILES_CSV, STEPS_CSV, RUN_JSON, REPORT_MD}
FILE_FIELDS = ("path", "kind", "status", "volatile_fields", "differences", "example", "explanation")
STEP_FIELDS = ("step", "command", "start_utc", "end_utc", "wall_s", "exit_status")

IDENTICAL, VOLATILE, DIFFERENT, ADDED, REMOVED = "identical", "volatile", "different", "added", "removed"
DATE, RUN_TIME, IMAGE_META = "date", "run time", "PNG metadata"
HASH = "hash of "            # + the path of the file the hash is of

# Field names (CSV columns, JSON keys) that hold when or how long a tool ran.
VOLATILE_NAME = re.compile(r"(^|_)wall_s$|^wall_min$|_wall$|^dc_session_s$|^icc_step_\w+_s$|"
                           r"(^|_)utc$|^date($|_)|^elapsed|_elapsed_s$|^duration_wall")
# Dates and clock times inside a line: ISO dates with an optional time and
# zone, ctime-like stamps ("Tue Dec  1 23:11:05 2026"), clock times.
DATE_IN_LINE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?|"
    r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w*,?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*"
    r"\s+\d{1,2}(?:,?\s+\d{1,2}:\d{2}(?::\d{2})?)?(?:\s+[A-Z]{3,4})?(?:,?\s+\d{4})?|"
    r"\b\d{1,2}:\d{2}:\d{2}\b")
# A run time with its unit inside a line ("5,635 s", "4 min", "in 188.81s").
DURATION_IN_LINE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?\s?(?:s|sec|min|h)\b")
# A whole value that is a date or a clock time.
DATE_VALUE = re.compile(rf"^(?:{DATE_IN_LINE.pattern})$")
# Whole lines that are a date stamp, a run-time report or the machine's load
# at the time: Design Compiler's "CPU Load: 67%, Ram Free: ..." and the
# compile-time lines of qor.rpt, IC Compiler's elapsed time and process
# memory, a runner's "<step>_seconds=97" or "step_seconds_place=86".
VOLATILE_LINE = re.compile(
    r"^\s*(\*+\s*)?Date\s*:|^\s*//\s*Date|^#?\s*(Generated|Created|Written) (on|at)\b|"
    r"\b(CPU|Elapsed|Wall|Real)[ -]?[Tt]ime\b|"
    r"^\s*(Mem|Memory) usage|\bcpu[ _]time\b|^Information: .*(CPU|Elapsed|seconds)|"
    r"^CPU Load: \d+%|^CPU usage for this session|^\s*(Resource Sharing|Logic Optimization|Mapping Optimization|"
    r"Overall Compile( Wall Clock)? Time):\s+[\d.]+\s*$|^\w*(_seconds(_\w+)?|wall_s)=[\d.]+\s*$|"
    r"\bTotal Proc Memory\(MB\)|\b[Ee]lapsed real time\b|\bCumulative run time\b")
# Values that are a run time with its unit ("5,635 s", "4 min", "0:03:08").
DURATION_VALUE = re.compile(r"^[\d,]+(\.\d+)?\s?(s|sec|min|h)$|^\d+:\d{2}:\d{2}$|^[\d.]+s$")
# A SHA-256, or a prefix of one that a report prints (at least 12 digits).
HEX64 = re.compile(r"^[0-9a-f]{12,64}$")
# Padding that a line's length decides (pytest's "==== 9 passed in 1.2s ====").
PADDING = re.compile(r"([=\-*#])\1{2,}")
TOKEN = re.compile(r"(\s+|[,|;=()\[\]{}<>\"'`])")
EXAMPLE_LEN = 160


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def kind_of(path: str, data: bytes | None) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".json":
        return "json"
    if suffix in (".png", ".gif", ".mp4", ".npz", ".jpg", ".pdf"):
        return "binary"
    try:
        (data or b"").decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary"


# ---------------------------------------------------------------------------
# Comparing one file
# ---------------------------------------------------------------------------

class Diff:
    """The differences of one file: volatile fields found, hash pairs to
    resolve, and the differences that are neither."""

    def __init__(self) -> None:
        self.fields: Counter = Counter()
        self.hashes: list[tuple[str, str]] = []
        self.other: list[str] = []

    def value(self, where: str, name: str, old: str, new: str) -> None:
        """One differing value, in a field called ``name`` ('' when unnamed)."""
        if name and VOLATILE_NAME.search(name):
            self.fields[DATE if ("utc" in name or name.startswith("date")) else RUN_TIME] += 1
        elif DATE_VALUE.match(old.strip()) and DATE_VALUE.match(new.strip()):
            self.fields[DATE] += 1
        elif DURATION_VALUE.match(old.strip()) and DURATION_VALUE.match(new.strip()):
            self.fields[RUN_TIME] += 1
        elif (HEX64.match(old.strip()) and HEX64.match(new.strip())
              and len(old.strip()) == len(new.strip())):
            self.hashes.append((old.strip(), new.strip()))
        else:
            self.other.append(f"{where}: {old!r} -> {new!r}")


def compare_lines(diff: Diff, old: str, new: str, label: str = "line") -> None:
    a, b = old.splitlines(), new.splitlines()
    if len(a) == len(b):
        # Same length: line k against line k (a report whose values changed),
        # which an alignment of the common lines could pair otherwise.
        for k, (x, y) in enumerate(zip(a, b)):
            compare_line(diff, f"{label} {k + 1}", x, y)
        return
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        if op == "replace" and i2 - i1 == j2 - j1:
            for k in range(i2 - i1):
                compare_line(diff, f"{label} {i1 + k + 1}", a[i1 + k], b[j1 + k])
            continue
        olds = [x for x in a[i1:i2] if not VOLATILE_LINE.search(x)]
        news = [x for x in b[j1:j2] if not VOLATILE_LINE.search(x)]
        dropped = (i2 - i1 - len(olds)) + (j2 - j1 - len(news))
        if dropped:
            diff.fields[RUN_TIME] += dropped
        if olds or news:
            diff.other.append(f"{label} {i1 + 1}: {len(olds)} line(s) -> {len(news)} line(s): "
                              f"{(olds or news)[0]!r}")


def compare_line(diff: Diff, where: str, old: str, new: str) -> None:
    if old == new:
        return
    if VOLATILE_LINE.search(old) and VOLATILE_LINE.search(new):
        diff.fields[DATE if "date" in old.lower() else RUN_TIME] += 1
        return
    # Mask dates and run times; count those that differ, then compare the rest.
    for pattern, field, mark in ((DATE_IN_LINE, DATE, "\x00D"), (DURATION_IN_LINE, RUN_TIME, "\x00T")):
        if pattern.findall(old) != pattern.findall(new):
            diff.fields[field] += 1
        old, new = pattern.sub(mark, old), pattern.sub(mark, new)
    old, new = PADDING.sub(r"\1\1\1", old), PADDING.sub(r"\1\1\1", new)
    if old == new:
        return
    ta, tb = TOKEN.split(old), TOKEN.split(new)
    if len(ta) != len(tb):
        diff.other.append(f"{where}: {old.strip()!r} -> {new.strip()!r}")
        return
    for x, y in zip(ta, tb):
        if x != y:
            diff.value(where, "", x, y)


def compare_csv(diff: Diff, old: str, new: str) -> None:
    a = list(csv.reader(io.StringIO(old)))
    b = list(csv.reader(io.StringIO(new)))
    if not a or not b or a[0] != b[0] or len(a) != len(b):
        if a and b and a[0] != b[0]:
            diff.other.append(f"header: {','.join(a[0])[:60]!r} -> {','.join(b[0])[:60]!r}")
        else:
            compare_lines(diff, old, new, "row")
        return
    header = a[0]
    for i, (ra, rb) in enumerate(zip(a[1:], b[1:]), start=2):
        if ra == rb:
            continue
        if len(ra) != len(rb):
            diff.other.append(f"row {i}: {len(ra)} -> {len(rb)} cells")
            continue
        for k, (x, y) in enumerate(zip(ra, rb)):
            if x != y:
                name = header[k] if k < len(header) else ""
                if "\n" in x or "\n" in y or (len(TOKEN.split(x)) > 3 and not VOLATILE_NAME.search(name)):
                    compare_line(diff, f"row {i} {name}", x, y)
                else:
                    diff.value(f"row {i} {name}", name, x, y)


def compare_json(diff: Diff, old: str, new: str) -> None:
    try:
        a, b = json.loads(old), json.loads(new)
    except json.JSONDecodeError:
        compare_lines(diff, old, new)
        return

    def walk(x, y, path: str, name: str) -> None:
        if isinstance(x, dict) and isinstance(y, dict):
            for key in sorted(set(x) | set(y)):
                if key not in x or key not in y:
                    diff.other.append(f"{path}.{key}: {'added' if key not in x else 'removed'}")
                else:
                    walk(x[key], y[key], f"{path}.{key}", key)
        elif isinstance(x, list) and isinstance(y, list):
            if len(x) != len(y):
                diff.other.append(f"{path}: {len(x)} -> {len(y)} entries")
                return
            for k, (u, v) in enumerate(zip(x, y)):
                walk(u, v, f"{path}[{k}]", name)
        elif x != y:
            if isinstance(x, str) and isinstance(y, str) and (len(TOKEN.split(x)) > 3 or "\n" in x):
                if name and VOLATILE_NAME.search(name):
                    diff.value(path, name, "x", "y")
                else:
                    compare_lines(diff, x, y, path)
            else:
                diff.value(path, name, str(x), str(y))
    walk(a, b, "", "")


def compare_png(diff: Diff, old: bytes, new: bytes) -> None:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(old)) as ia, Image.open(io.BytesIO(new)) as ib:
            same = (ia.size == ib.size and ia.mode == ib.mode and ia.tobytes() == ib.tobytes())
    except Exception as exc:     # an unreadable image counts as different
        diff.other.append(f"image: {exc}")
        return
    if same:
        diff.fields[IMAGE_META] += 1
    else:
        diff.other.append("pixels differ")


def compare_file(path: str, old: bytes, new: bytes) -> Diff:
    diff = Diff()
    kind = kind_of(path, new)
    if kind == "binary":
        if Path(path).suffix.lower() == ".png":
            compare_png(diff, old, new)
        else:
            diff.other.append("bytes differ")
        return diff
    a, b = old.decode("utf-8", "replace"), new.decode("utf-8", "replace")
    {"csv": compare_csv, "json": compare_json}.get(kind, compare_lines)(diff, a, b)
    return diff


# ---------------------------------------------------------------------------
# The whole tree
# ---------------------------------------------------------------------------

def git(*args: str, root: Path) -> bytes:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout


def tree_files(before: str, root: Path) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """{path: bytes} of results/ and docs/figures in the commit and the working tree."""
    names = git("ls-tree", "-r", "--name-only", before, "--", *TREES, root=root).decode().split("\n")
    old = {n: git("show", f"{before}:{n}", root=root) for n in names if n and n not in OWN}
    new = {}
    for top in TREES:
        for p in sorted((root / top).rglob("*")):
            rel = p.relative_to(root).as_posix()
            if p.is_file() and "__pycache__" not in p.parts and rel not in OWN:
                new[rel] = p.read_bytes()
    return old, new


def classify(old: dict[str, bytes], new: dict[str, bytes]) -> list[dict]:
    """One row per path; hashes resolved to a fixed point: a pair of SHA-256
    values is volatile when it is the old and the new hash of one file whose
    own differences are volatile."""
    rows, diffs = {}, {}
    old_sha = {p: sha256(b) for p, b in old.items()}
    new_sha = {p: sha256(b) for p, b in new.items()}
    for path in sorted(set(old) | set(new)):
        kind = kind_of(path, new.get(path, old.get(path)))
        row = {"path": path, "kind": kind, "status": "", "volatile_fields": "", "differences": 0,
               "example": "", "explanation": ""}
        if path not in old:
            row["status"] = ADDED
        elif path not in new:
            row["status"] = REMOVED
        elif old[path] == new[path]:
            row["status"] = IDENTICAL
        else:
            diffs[path] = compare_file(path, old[path], new[path])
        rows[path] = row
    changed_files = [(old_sha[p], new_sha[p], p) for p in old_sha if p in new_sha and old_sha[p] != new_sha[p]]
    full = {(o, n): p for o, n, p in changed_files}

    def of(pair: tuple[str, str]) -> str | None:
        """The file whose old and new SHA-256 the pair is (or begins) with."""
        if pair in full:
            return full[pair]
        return next((p for o, n, p in changed_files if o.startswith(pair[0]) and n.startswith(pair[1])),
                    None)
    by_pair = {pair: of(pair) for d in diffs.values() for pair in d.hashes}
    volatile: set[str] = set()
    changed = True
    while changed:
        changed = False
        for path, d in diffs.items():
            if path in volatile or d.other:
                continue
            if all(by_pair.get(pair) in volatile for pair in d.hashes):
                volatile.add(path)
                changed = True
    for path, d in diffs.items():
        row = rows[path]
        fields = Counter(d.fields)
        unresolved = []
        for pair in d.hashes:
            target = by_pair.get(pair)
            if target in volatile:
                fields[HASH + target] += 1
            else:
                unresolved.append(f"SHA-256 {pair[0][:12]}... -> {pair[1][:12]}..."
                                  + (f" (of {target}, which differs in more than volatile fields)" if target
                                     else " (of no file of the tree)"))
        others = d.other + unresolved
        row["status"] = VOLATILE if path in volatile else DIFFERENT
        row["volatile_fields"] = "; ".join(f"{k} ({v})" for k, v in sorted(fields.items()))
        row["differences"] = len(others)
        row["example"] = others[0][:EXAMPLE_LEN] if others else ""
    return [rows[p] for p in sorted(rows)]


def tool_versions(root: Path) -> dict[str, str]:
    """The tool versions the regenerated results record (no tool is started)."""
    out: dict[str, str] = {}

    def from_json(rel: str, *keys: str) -> str:
        try:
            value = json.loads((root / rel).read_text())
            for key in keys:
                value = value[key]
            return str(value)
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            return ""
    out["VCS"] = from_json("results/tests/versions_vcs.json", "simulator")
    out["Xcelium"] = from_json("results/tests/versions_xrun.json", "simulator")
    out["Python"] = from_json("results/tests/versions_vcs.json", "python")
    for name in ("numpy", "scipy", "matplotlib", "pytest"):
        out[name] = from_json("results/tests/versions_vcs.json", "packages", name)
    summary = root / "results/synth/synth_summary.csv"
    if summary.is_file():
        with open(summary, newline="") as fh:
            first = next(csv.DictReader(fh), {})
        out["Design Compiler"] = first.get("dc_version", "")
        out["cell library"] = first.get("library", "")
    record = root / "results/pnr/flow_record.txt"
    if record.is_file():
        text = record.read_text()
        for tool, label in (("icc_shell", "IC Compiler"), ("pt_shell", "PrimeTime and PrimePower")):
            m = re.search(rf"\b{tool} ([A-Z]-\d{{4}}\.\d{{2}}[\w.-]*)", text)
            if m:
                out[label] = m.group(1)
    return {k: v for k, v in out.items() if v}


def compare(before: str, steps: Path, root: Path = ROOT) -> None:
    old, new = tree_files(before, root)
    rows = classify(old, new)
    write_csv(root / FILES_CSV, FILE_FIELDS, rows)
    with open(steps, newline="") as fh:
        step_rows = [{k: r.get(k, "") for k in STEP_FIELDS} for r in csv.DictReader(fh)]
    write_csv(root / STEPS_CSV, STEP_FIELDS, step_rows)
    classified_at = git("rev-parse", "HEAD", root=root).decode().strip()
    run = {"before_commit": before, "compared_trees": list(TREES), "classified_at_commit": classified_at,
           "command": "make all (Makefile ALL_STEPS, then make reproducibility)",
           "tool_versions": tool_versions(root)}
    (root / RUN_JSON).write_text(json.dumps(run, indent=1, sort_keys=True) + "\n")
    print(f"compared {len(rows)} files with {before[:12]}; wrote {FILES_CSV}, {STEPS_CSV}, {RUN_JSON}")


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def write_csv(path: Path, fields, rows) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(fields), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def explain(rows: list[dict], notes: list[dict]) -> None:
    """Fill the explanation of every row that is neither identical nor
    volatile from the first note whose glob matches its path."""
    for r in rows:
        r["explanation"] = ""
        if r["status"] in (IDENTICAL, VOLATILE):
            continue
        note = next((n for n in notes if fnmatch.fnmatch(r["path"], n["pattern"])), None)
        r["explanation"] = note["explanation"] if note else ""


def hms(seconds: int) -> str:
    h, rest = divmod(int(seconds), 3600)
    return f"{h} h {rest // 60:02d} min" if h else f"{rest // 60} min {rest % 60:02d} s"


def md_table(header: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |" for r in rows]
    return out


def report(root: Path = ROOT) -> list[dict]:
    """Rewrite the explanation column of results/reproducibility.csv and
    results/REPRODUCIBILITY.md; returns the unexplained rows."""
    rows = read_csv(root / FILES_CSV)
    notes = read_csv(root / NOTES)
    explain(rows, notes)
    write_csv(root / FILES_CSV, FILE_FIELDS, rows)
    steps = read_csv(root / STEPS_CSV)
    run = json.loads((root / RUN_JSON).read_text())
    status = Counter(r["status"] for r in rows)
    volatile = [r for r in rows if r["status"] == VOLATILE]
    others = [r for r in rows if r["status"] in (DIFFERENT, ADDED, REMOVED)]
    unexplained = [r for r in others if not r["explanation"]]
    categories: Counter = Counter()
    for r in volatile:
        for part in r["volatile_fields"].split("; "):
            name = part.rsplit(" (", 1)[0]
            categories[HASH + "a file with volatile differences" if name.startswith(HASH) else name] += 1
    total = sum(int(s["wall_s"] or 0) for s in steps)
    lines = [
        "# Reproducibility of the results",
        "",
        "Generated by `scripts/reproducibility.py` (`make reproducibility`, the last step of `make all`)"
        f" from `{FILES_CSV}`, `{STEPS_CSV}`, `{RUN_JSON}` and the explanations in `{NOTES}`. Nothing "
        "here is edited by hand.",
        "",
        "## What was run",
        "",
        f"`make all` from an empty `build/` on commit `{run['before_commit']}`: every step that "
        "regenerates `results/` and `docs/figures`, in the dependency order the Makefile and "
        "docs/DESIGN.md section 8 give, then `make check`. Afterwards every file under "
        f"{' and '.join(f'`{t}/`' for t in run['compared_trees'])} was compared with that commit "
        "(the record itself excepted)"
        + (f", by `scripts/reproducibility.py` as of commit `{run['classified_at_commit']}`"
           if run.get("classified_at_commit") else "") + ".",
        "",
        "Conditions: both the starting commit's results and this run come from one checkout location "
        "on one shared machine, so the comparison does not show that a checkout elsewhere gives the "
        "same bytes. The records name files relative to the repository and simulator build "
        "directories by names that do not depend on its location (`sim/rtlsim.py` `build_dir`, "
        "checked by `tests/test_harness.py`); a run in another location has not been compared. Steps "
        "with a wall-clock limit (IC Compiler's, in place and route) can end at a different point "
        "under another load.",
        "",
    ]
    lines += md_table(["Step", "Command", "Started (UTC)", "Wall time", "Exit status"],
                      [[s["step"], f"`{s['command']}`", s["start_utc"], hms(int(s["wall_s"] or 0)),
                        s["exit_status"]] for s in steps])
    lines += ["", f"Total wall time of the steps: {hms(total)} ({total:,} s).", "",
              "Tool versions, as the regenerated results record them:", ""]
    lines += md_table(["Tool", "Version"], [[k, v] for k, v in sorted(run["tool_versions"].items())])
    lines += [
        "",
        "## Outcome",
        "",
        f"{len(rows)} files compared: {status[IDENTICAL]} byte-identical, {status[VOLATILE]} differing only "
        f"in volatile fields, {status[DIFFERENT]} differing in more, {status[ADDED]} added and "
        f"{status[REMOVED]} removed. Volatile fields are dates and clock times, wall and tool run times, "
        "the SHA-256 of a file whose own differences are volatile, and PNG metadata with identical "
        "pixels; everything else counts as a difference.",
        "",
    ]
    if categories:
        lines += ["Files with volatile differences only, by the kind of field that differs (a file can "
                  "count under several):", ""]
        lines += md_table(["Volatile field", "Files"], [[k, str(v)] for k, v in sorted(categories.items())])
        lines += [""]
    if others:
        lines += ["Every other difference, with its explanation:", ""]
        lines += md_table(["File", "Status", "Differences", "First difference", "Explanation"],
                          [[f"`{r['path']}`", r["status"], r["differences"], r["example"],
                            r["explanation"] or "**unexplained**"] for r in others])
        lines += [""]
    else:
        lines += ["No file differs in more than volatile fields.", ""]
    lines += [f"Unexplained differences: {len(unexplained)}."
              + ("" if not unexplained else " " + ", ".join(f"`{r['path']}`" for r in unexplained) + "."),
              ""]
    (root / REPORT_MD).write_text("\n".join(lines))
    print(f"wrote {REPORT_MD}: {dict(status)}; unexplained {len(unexplained)}")
    return unexplained


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    c = sub.add_parser("compare", help="compare the working tree with a commit")
    c.add_argument("--before", required=True, help="the commit make all started from")
    c.add_argument("--steps", type=Path, required=True, help="build/all/steps.csv of that make all")
    r = sub.add_parser("report", help="write the explanations and results/REPRODUCIBILITY.md")
    r.add_argument("--strict", action="store_true", help="exit 1 when a difference is unexplained")
    args = ap.parse_args(argv)
    if args.command == "compare":
        compare(args.before, args.steps)
        return 0
    unexplained = report()
    return 1 if unexplained and args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
