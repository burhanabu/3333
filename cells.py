"""Qt-free helpers for cell values, CSV and searching (unit-testable headless)."""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from pathlib import Path

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import column_index_from_string, get_column_letter

_INT_RE = re.compile(r"[+-]?\d+")
_FLOAT_RE = re.compile(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?")


def clean_text(text: str) -> str:
    """Remove control characters Excel files cannot contain."""
    return ILLEGAL_CHARACTERS_RE.sub("", text)


def parse_input(text: str):
    """Turn what the user typed into a cell value (None, int, float or str)."""
    if text is None:
        return None
    text = clean_text(str(text))
    t = text.strip()
    if t == "":
        return None
    if t.startswith("="):
        return t  # formula (stored as text; this app does not calculate formulas)
    digits = t.lstrip("+-")
    if _INT_RE.fullmatch(t):
        # keep phone numbers / codes with leading zeros, and very long numbers, as text
        if (len(digits) > 1 and digits.startswith("0")) or len(digits) > 15:
            return text
        return int(t)
    if _FLOAT_RE.fullmatch(t):
        try:
            return float(t)
        except ValueError:
            return text
    return text


def display_text(value) -> str:
    """Text shown in a cell (and offered when editing it)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return repr(value)
    if isinstance(value, dt.datetime):
        if value.hour or value.minute or value.second:
            return value.strftime("%Y-%m-%d %H:%M:%S")
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return str(value)


def explode_column_groups(ws) -> None:
    """openpyxl stores 'columns B..E share width 12' as one entry; split them so a
    single column can be resized without changing the whole group."""
    try:
        for key, dim in list(ws.column_dimensions.items()):
            lo = dim.min or column_index_from_string(key)
            hi = dim.max or lo
            if lo < hi <= lo + 2000:
                width, hidden = dim.width, dim.hidden
                dim.min = lo
                dim.max = lo
                for c in range(lo + 1, hi + 1):
                    nd = ws.column_dimensions[get_column_letter(c)]
                    nd.width = width
                    nd.hidden = hidden
    except Exception:  # cosmetic only - never block opening a sheet
        pass


def column_widths(ws) -> dict[int, float]:
    """1-based column index -> width in Excel character units."""
    out: dict[int, float] = {}
    for key, dim in ws.column_dimensions.items():
        if dim.width:
            lo = dim.min or column_index_from_string(key)
            hi = dim.max or lo
            for c in range(lo, min(hi, lo + 2000) + 1):
                out[c] = dim.width
    return out


def find_cells(ws, text: str, col: int | None = None) -> list[tuple[int, int]]:
    """Sorted (row, col) zero-based positions whose text contains ``text`` (case-insensitive).
    ``col`` is a zero-based column to restrict to, or None for all columns."""
    needle = text.lower()
    if not needle:
        return []
    hits = []
    for (r, c), cell in ws._cells.items():  # noqa: SLF001 - avoids creating cells
        if col is not None and c - 1 != col:
            continue
        if needle in display_text(cell.value).lower():
            hits.append((r - 1, c - 1))
    hits.sort()
    return hits


# ----------------------------------------------------------------------- CSV
def read_csv_rows(path) -> list[list[str]]:
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    csv.field_size_limit(10_000_000)
    return [row for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]


def import_csv_into(ws, path) -> int:
    """Fill an (empty) worksheet from a CSV file. Returns number of rows read."""
    rows = read_csv_rows(path)
    for r, row in enumerate(rows, start=1):
        for c, raw in enumerate(row, start=1):
            value = parse_input(raw)
            if value is not None:
                ws.cell(row=r, column=c, value=value)
    return len(rows)


def export_ws_csv(ws, path) -> int:
    """Write a worksheet to CSV (UTF-8 with BOM so Excel shows Urdu/Hindi text correctly)."""
    count = 0
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        for row in ws.iter_rows(values_only=True):
            writer.writerow([display_text(v) for v in row])
            count += 1
    return count


# ---------------------------------------------------------------------- sort
def _sort_key(value):
    if isinstance(value, bool):
        return (1, str(value))
    if isinstance(value, (int, float)):
        return (0, value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return (2, value.isoformat())
    return (3, str(value).casefold())


def sort_rows(ws, col: int, ascending: bool = True, has_header: bool = True) -> int:
    """Sort the rows of a worksheet by zero-based column ``col``. Empty cells always go last.
    Values and cell formatting move together. Returns the number of rows sorted.
    (Formulas are moved as text; references inside them are NOT rewritten.)"""
    from copy import copy

    from openpyxl.styles.cell_style import StyleArray

    first = 2 if has_header else 1
    max_r, max_c = ws.max_row, ws.max_column
    if max_r < first + 1 or col < 0 or col >= max_c:
        return 0
    rows = []
    for r in range(first, max_r + 1):
        row = []
        for c in range(1, max_c + 1):
            cell = ws._cells.get((r, c))  # noqa: SLF001
            row.append((cell.value, copy(cell._style)) if cell is not None else (None, None))
        rows.append(row)

    def is_empty(row):
        v = row[col][0]
        return v is None or (isinstance(v, str) and v.strip() == "")

    filled = sorted((r for r in rows if not is_empty(r)), key=lambda r: _sort_key(r[col][0]),
                    reverse=not ascending)
    ordered = filled + [r for r in rows if is_empty(r)]
    for i, row in enumerate(ordered):
        r = first + i
        for c, (value, style) in enumerate(row, start=1):
            existing = ws._cells.get((r, c))  # noqa: SLF001
            if value is None and style is None and existing is None:
                continue
            cell = ws.cell(row=r, column=c)
            cell.value = value
            cell._style = style if style is not None else StyleArray()
    return len(rows)
