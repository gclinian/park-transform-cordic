"""Result files of the accuracy experiment: CSV, JSON and the axis-sweep archive.

Everything is written deterministically, so a rerun on the same tools gives
byte-identical files: fixed column order, fixed number formats, sorted JSON
keys and a zip archive with fixed member timestamps.

The axis-sweep archive (``.npz``, readable with ``numpy.load``) holds the RTL
output codes of the whole axis sweep, one int16 array per configuration of
shape (transaction, component, phase code) = (4, 2, 65536), delta-coded along
the phase axis to compress well; :func:`read_axis_codes` undoes the coding.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path
from typing import Iterable, Mapping

import numpy as np

ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)          # earliest zip timestamp: no wall-clock time
AXIS_ENCODING = ("int16 RTL output codes, axes (transaction, component u/v, phase code); "
                 "stored as differences along the phase axis: codes = numpy.cumsum(a, axis=-1)")


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    """Rows as CSV with exactly ``columns``; a missing value is an empty cell."""
    with open(path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in columns})


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def write_json(path: Path, data: Mapping) -> None:
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def _npy_bytes(array: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    np.lib.format.write_array(buffer, np.ascontiguousarray(array), allow_pickle=False)
    return buffer.getvalue()


def write_npz(path: Path, arrays: Mapping[str, np.ndarray]) -> None:
    """``numpy.savez_compressed`` equivalent with reproducible member timestamps."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, array in arrays.items():
            info = zipfile.ZipInfo(f"{name}.npy", date_time=ZIP_EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, _npy_bytes(array), compresslevel=9)


def encode_axis_codes(codes: np.ndarray) -> np.ndarray:
    """Delta-code int16 output codes along the last (phase) axis."""
    return np.diff(codes.astype(np.int16), axis=-1, prepend=np.int16(0)).astype(np.int16)


def write_axis_archive(path: Path, codes: Mapping[str, np.ndarray],
                       vectors: Iterable[Iterable[int]]) -> None:
    """``codes``: configuration name -> (4, 2, phase) RTL output codes."""
    arrays = {"axis_vectors_mode_x_y": np.array(list(map(list, vectors)), dtype=np.int32),
              "encoding": np.array(AXIS_ENCODING)}
    arrays.update({name: encode_axis_codes(c) for name, c in codes.items()})
    write_npz(path, arrays)


def read_axis_archive(path: Path) -> tuple[list[tuple[int, ...]], dict[str, np.ndarray]]:
    """The (mode, x, y) of the transactions, and configuration name -> (4, 2, phase)
    int64 RTL output codes in file order."""
    with np.load(path, allow_pickle=False) as archive:
        vectors = [tuple(map(int, row)) for row in archive["axis_vectors_mode_x_y"]]
        names = [n for n in archive.files if n not in ("axis_vectors_mode_x_y", "encoding")]
        codes = {n: np.cumsum(archive[n], axis=-1, dtype=np.int16).astype(np.int64)
                 for n in names}
    return vectors, codes
