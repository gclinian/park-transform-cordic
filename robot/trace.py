"""Per-tick trace of one closed-loop run and its CSV form.

One row per controller tick k, describing what the controller saw and did
during that tick.  Sampled quantities (angle, speed, true currents) are the
plant state at ``t_k``; the stationary voltages in row k are the ones returned
during tick k, which the plant receives from tick ``k + command_delay_ticks``.

Number format.  The columns the tracking and deviation metrics are computed
from (joint angle, its reference and the plant i_q) are written losslessly, as
the shortest decimal that reads back to the same float64: deviations from the
float run are differences of nearly equal values and need every digit, and the
phase code sent can be recomputed from the recorded angle.  The other float
columns are written with 7 significant digits (``%.7g``), integers exactly.
The float reference run has the same columns with the transaction fields
(angle code, clip flags, sequence ids, cycle stamps) left empty.
"""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# (name, kind, unit, description).  kind: "exact" (float written losslessly),
# "float" (7 significant digits), "flag" (0/1), "txn" (integer transaction
# field, empty for the float run) or "text".
SCHEMA = (
    ("time_s", "float", "s", "controller tick time t_k"),
    ("theta_ref_rad", "exact", "rad", "joint-angle reference at t_k"),
    ("theta_rad", "exact", "rad", "measured (simulated) joint angle at t_k; 0 = pointing down"),
    ("omega_rad_s", "float", "rad/s", "measured joint speed at t_k"),
    ("id_ref_a", "float", "A", "d-axis current reference (always 0)"),
    ("iq_ref_a", "float", "A", "q-axis current reference from the position PD, after limiting"),
    ("id_fb_a", "float", "A", "i_d returned by the forward transform of the backend"),
    ("iq_fb_a", "float", "A", "i_q returned by the forward transform of the backend"),
    ("id_true_a", "float", "A", "plant d-axis current at t_k (true angle, float)"),
    ("iq_true_a", "exact", "A", "plant q-axis current at t_k (true angle, float)"),
    ("vd_cmd_v", "float", "V", "d-axis voltage command after vector limiting"),
    ("vq_cmd_v", "float", "V", "q-axis voltage command after vector limiting"),
    ("valpha_v", "float", "V", "stationary voltage returned by the inverse transform (zero under fault injection)"),
    ("vbeta_v", "float", "V", "stationary voltage returned by the inverse transform (zero under fault injection)"),
    ("iq_ref_limited", "flag", "", "1 when the current-reference limit was active"),
    ("v_limited", "flag", "", "1 when the voltage-vector limit (anti-windup) was active"),
    ("theta_code", "txn", "code", "16-bit electrical phase code sent with both transactions"),
    ("fwd_input_clip", "txn", "", "1 when quantising i_alpha or i_beta saturated"),
    ("inv_input_clip", "txn", "", "1 when quantising v_d or v_q saturated"),
    ("fwd_seq", "txn", "", "accepted-transaction index of the forward transform"),
    ("fwd_accept_cycle", "txn", "cycle", "input transfer edge of the forward transform"),
    ("fwd_output_cycle", "txn", "cycle", "output transfer edge of the forward transform"),
    ("inv_seq", "txn", "", "accepted-transaction index of the inverse transform"),
    ("inv_accept_cycle", "txn", "cycle", "input transfer edge of the inverse transform"),
    ("inv_output_cycle", "txn", "cycle", "output transfer edge of the inverse transform"),
    ("config", "text", "", "core configuration (lut256, fold14, pipe14, ...) or float"),
    ("backend", "text", "", "float, model (integer oracle) or rtl (live RTL simulator)"),
)
COLUMNS = tuple(name for name, *_ in SCHEMA)
_KIND = {name: kind for name, kind, *_ in SCHEMA}
FORMAT_DESCRIPTION = {"exact": "lossless float64", "float": "7 significant digits",
                      "flag": "0 or 1", "txn": "integer (empty for the float run)", "text": "text"}
FLOAT_COLUMNS = tuple(n for n in COLUMNS if _KIND[n] in ("exact", "float"))
EXACT_COLUMNS = tuple(n for n in COLUMNS if _KIND[n] == "exact")
TXN_COLUMNS = tuple(n for n in COLUMNS if _KIND[n] == "txn")
# Order of the per-tick value tuples passed to Trace.from_rows.
ROW_COLUMNS = tuple(n for n in COLUMNS if _KIND[n] != "text")


@dataclass
class Trace:
    """Columns of one run.  ``data`` maps every numeric and transaction column to
    an array (float64 for "exact" and "float", int64 for "flag" and "txn");
    transaction columns are absent for the float reference run.  ``seq_source``
    says where the transaction ids came from (``None`` without transactions)."""
    run: str
    config: str
    backend: str
    data: dict[str, np.ndarray]
    seq_source: str | None = None

    @classmethod
    def from_rows(cls, run: str, config: str, backend: str, rows: list[tuple],
                  has_transactions: bool, seq_source: str | None = None) -> Trace:
        """Build a trace from per-tick tuples ordered as ``ROW_COLUMNS``.  For the
        float run the transaction fields of every tuple are ``None``."""
        data = {}
        for name, values in zip(ROW_COLUMNS, zip(*rows)):
            if _KIND[name] in ("exact", "float"):
                data[name] = np.array(values, dtype=np.float64)
            elif _KIND[name] == "flag" or has_transactions:
                if any(v is None for v in values):
                    raise ValueError(f"backend returned no {name} for some transaction")
                data[name] = np.array(values, dtype=np.int64)
        return cls(run, config, backend, data, seq_source)

    @property
    def has_transactions(self) -> bool:
        return TXN_COLUMNS[0] in self.data

    def __len__(self) -> int:
        return len(self.data["time_s"])

    def __getitem__(self, column: str) -> np.ndarray:
        return self.data[column]

    def to_csv(self) -> str:
        # One %-format string per row: constant text columns are baked into it
        # and empty transaction fields become empty strings.  "%r" of a Python
        # float is its shortest round-trip representation.
        formats = {"exact": "%r", "float": "%.7g", "flag": "%d", "txn": "%d"}
        fields, values = [], []
        for name, kind, *_ in SCHEMA:
            if kind == "text":
                fields.append(getattr(self, name))
            elif kind == "txn" and not self.has_transactions:
                fields.append("")
            else:
                fields.append(formats[kind])
                values.append(self.data[name].tolist())
        row_format = ",".join(fields)
        lines = [",".join(COLUMNS)]
        lines.extend(row_format % row for row in zip(*values))
        return "\n".join(lines) + "\n"

    def write_csv(self, path: Path) -> str:
        """Write the CSV and return its SHA-256."""
        text = self.to_csv()
        path.write_text(text)
        return hashlib.sha256(text.encode()).hexdigest()


def read_csv(path: Path) -> dict[str, list[str]]:
    """Raw string columns of a trace CSV (used by tests and comparisons)."""
    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    header, body = rows[0], rows[1:]
    return {name: [r[i] for r in body] for i, name in enumerate(header)}
