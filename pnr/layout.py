"""Read placed-and-routed layouts: LEF macro sizes, DEF components, pins and wires.

Used by parse_pnr.py (to build the committed placement extracts) and by
render_layout.py (which can also draw straight from a DEF).  Only the subset of
LEF/DEF 5.7 that IC Compiler writes for this flow is understood; anything else
raises instead of being skipped silently.

Block of a cell, from its hierarchical instance name (docs/DESIGN.md sections 4
and 9.2):
    u_dp/...                       datapath  (the multiplier datapath of ARCH 0..2)
    <g_*_u_trig>/u_rom_<x>/...     rom_<x>   (one block per ROM copy of ARCH 0)
    <g_*_u_trig>/...               trig      (trig engine without its ROMs)
    <g_*_u_rot>/...                rotator   (the rotator core of ARCH 3, 4)
    anything else                  top       (top-level glue, e.g. tie cells)
Clock-tree cells and fillers are classified by the flow's cell table, not by
name, and override the hierarchical block.
"""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

# Drawing / table order of the categories.
CATEGORIES = ("datapath", "trig", "rom_a", "rom_b", "rotator", "clock", "top")


def block_of(name: str) -> str:
    parts = name.split("/")
    if parts[0] == "u_dp":
        return "datapath"
    if parts[0].endswith("u_rot"):
        return "rotator"
    if parts[0].endswith("u_trig"):
        if len(parts) > 2 and parts[1].startswith("u_rom_"):
            return "rom_" + parts[1][len("u_rom_"):]
        return "trig"
    return "top"


def read_lef_sizes(path: Path) -> dict[str, tuple[float, float]]:
    """MACRO name -> (width, height) in um."""
    sizes = {}
    macro = None
    with open(path, errors="replace") as fh:
        for line in fh:
            s = line.split()
            if not s:
                continue
            if s[0] == "MACRO":
                macro = s[1]
            elif s[0] == "SIZE" and macro:
                sizes[macro] = (float(s[1]), float(s[3]))
            elif s[0] == "END" and len(s) > 1 and s[1] == macro:
                macro = None
    return sizes


_VIA_LAYERS = re.compile(r"VIA(\d)(\d)")


def _tokens(text: str):
    return text.replace("(", " ( ").replace(")", " ) ").replace(";", " ; ").split()


def read_def(path: Path, with_wires: bool = True) -> dict:
    """Parse a DEF file into die/core boxes, components, pins and wire segments.

    Wire segments are (layer, x0, y0, x1, y1) in um, from the NETS section's
    ROUTED/NEW statements; a via changes the current layer to the other metal
    of the via (names VIA<a><b>, e.g. VIA23SQ_C between M2 and M3).
    """
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", errors="replace") as fh:
        text = fh.read()
    units = float(re.search(r"UNITS DISTANCE MICRONS (\d+)", text).group(1))
    die = [int(v) / units for v in re.search(
        r"DIEAREA \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)", text).groups()]
    rows = []
    for m in re.finditer(r"^ROW \S+ (\S+) (-?\d+) (-?\d+) (\S+) DO (\d+) BY (\d+) STEP (\d+) (\d+)", text, re.M):
        site, x, y, orient, nx, ny, sx, sy = m.groups()
        rows.append((int(x) / units, int(y) / units, int(nx) * int(sx) / units))
    comps = []
    body = re.search(r"^COMPONENTS \d+ ;(.*?)^END COMPONENTS", text, re.S | re.M).group(1)
    for m in re.finditer(r"^\s*- (\S+) (\S+)(.*?);", body, re.S | re.M):
        name, macro, rest = m.groups()
        pm = re.search(r"\+ (PLACED|FIXED) \( (-?\d+) (-?\d+) \) (\S+)", rest)
        if not pm:
            raise ValueError(f"{path}: component {name} is not placed")
        comps.append({"name": name, "macro": macro, "x": int(pm.group(2)) / units,
                      "y": int(pm.group(3)) / units, "orient": pm.group(4),
                      "source": "DIST" if "SOURCE DIST" in rest else ""})
    pins = []
    pbody = re.search(r"^PINS \d+ ;(.*?)^END PINS", text, re.S | re.M)
    if pbody:
        for m in re.finditer(r"^\s*- (\S+) (.*?);", pbody.group(1), re.S | re.M):
            name, rest = m.groups()
            pm = re.search(r"\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)", rest)
            dm = re.search(r"DIRECTION (\w+)", rest)
            if pm:
                pins.append({"name": name, "x": int(pm.group(1)) / units, "y": int(pm.group(2)) / units,
                             "direction": dm.group(1) if dm else ""})
    wires = []
    if with_wires:
        nbody = re.search(r"^NETS \d+ ;(.*?)^END NETS", text, re.S | re.M).group(1)
        wires = _route_segments(nbody, units)
    return {"units": units, "die": die, "rows": rows, "components": comps, "pins": pins,
            "wires": wires}


def _route_segments(nets_text: str, units: float) -> list[tuple]:
    segs = []
    layer = None
    last = None
    state = None          # None outside routing, "route" inside ROUTED/NEW statements
    toks = _tokens(nets_text)
    i = 0
    n = len(toks)
    while i < n:
        t = toks[i]
        if t == ";" or t == "-":
            state, layer, last = None, None, None
            i += 1
            continue
        if t == "+":
            kw = toks[i + 1] if i + 1 < n else ""
            if kw in ("ROUTED", "FIXED", "COVER", "NOSHIELD"):
                state, layer, last = "route", toks[i + 2], None
                i += 3
                continue
            state = None
            i += 2
            continue
        if state != "route":
            i += 1
            continue
        if t == "NEW":
            layer, last = toks[i + 1], None
            i += 2
            continue
        if t == "(":
            j = toks.index(")", i)
            vals = toks[i + 1:j]
            x = last[0] if vals[0] == "*" else int(vals[0]) / units
            y = last[1] if vals[1] == "*" else int(vals[1]) / units
            if last is not None and (x, y) != last:
                segs.append((layer, last[0], last[1], x, y))
            last = (x, y)
            i = j + 1
            continue
        m = _VIA_LAYERS.match(t)
        if m:
            a, b = f"M{m.group(1)}", f"M{m.group(2)}"
            layer = b if layer == a else a
            i += 1
            # an optional via orientation follows the via name
            if i < n and toks[i] in ("N", "S", "E", "W", "FN", "FS", "FE", "FW"):
                i += 1
            continue
        if t in ("TAPER", "MASK", "VIRTUAL", "RECT", "STYLE", "TAPERRULE"):
            raise ValueError(f"unsupported DEF routing keyword {t}")
        i += 1
    return segs


def write_json_gz(path: Path, data: dict) -> None:
    """Deterministic gzip JSON (no timestamp in the gzip header, sorted keys)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    with open(path, "wb") as fh, gzip.GzipFile(fileobj=fh, mode="wb", mtime=0, filename="") as gz:
        gz.write(raw)


def read_json_gz(path: Path) -> dict:
    with gzip.open(path, "rt") as fh:
        return json.load(fh)
