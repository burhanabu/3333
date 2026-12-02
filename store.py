"""Encrypted workbook storage in SQLite. (No Qt here.)

One file, ``mydesk.db``. Each row = one workbook ("workspace"):
    id    random hex id
    meta  ENCRYPTED json {"name": ..., "sheets": [...]}   (names are unreadable at rest)
    data  ENCRYPTED .xlsx bytes
``PRAGMA secure_delete=ON`` makes SQLite overwrite deleted rows with zeros.
Nothing here records recent files, last-opened workbook or any history.
"""
from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import Workbook, load_workbook

from .security import Crypto, DecryptionError

_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_BAD_SHEET_CHARS = set('[]:*?/\\')


class StoreError(Exception):
    """A problem with a user-facing message."""


@dataclass
class BookInfo:
    id: str
    name: str
    sheets: list[str] = field(default_factory=list)


def validate_sheet_name(name: str, existing: list[str], ignore: str | None = None) -> str:
    name = (name or "").strip()
    if not name:
        raise StoreError("The sheet name cannot be empty.")
    if len(name) > 31:
        raise StoreError("A sheet name can have at most 31 characters (Excel limit).")
    if any(ch in _BAD_SHEET_CHARS for ch in name):
        raise StoreError("A sheet name cannot contain  [ ] : * ? / \\")
    if name.startswith("'") or name.endswith("'"):
        raise StoreError("A sheet name cannot start or end with an apostrophe.")
    if name.lower() in {s.lower() for s in existing if s != ignore}:
        raise StoreError(f"A sheet named \"{name}\" already exists in this workbook.")
    return name


def unique_sheet_name(base: str, existing: list[str]) -> str:
    base = base[:28].strip() or "Sheet"
    low = {s.lower() for s in existing}
    if base.lower() not in low:
        return base
    n = 2
    while f"{base} ({n})".lower() in low:
        n += 1
    return f"{base} ({n})"


class WorkbookStore:
    def __init__(self, data_dir: Path, crypto: Crypto):
        self.root = Path(data_dir)
        self.crypto = crypto
        self.db_path = self.root / "mydesk.db"
        self.problems: list[str] = []
        self._index: dict[str, BookInfo] = {}
        try:
            self.conn = sqlite3.connect(str(self.db_path), timeout=10)
            self.conn.execute("PRAGMA secure_delete=ON")
            self.conn.execute("PRAGMA journal_mode=DELETE")
            self.conn.execute("PRAGMA synchronous=FULL")
            self.conn.execute("CREATE TABLE IF NOT EXISTS books("
                              "id TEXT PRIMARY KEY, meta BLOB NOT NULL, data BLOB NOT NULL)")
            self.conn.commit()
        except sqlite3.Error as exc:
            raise StoreError(f"Cannot open the database: {exc}") from exc
        self._load_index()

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------- index
    def _load_index(self) -> None:
        self._index = {}
        self.problems = []
        for book_id, meta in self.conn.execute("SELECT id, meta FROM books"):
            try:
                m = json.loads(self.crypto.decrypt(bytes(meta)))
                self._index[book_id] = BookInfo(book_id, m["name"], list(m.get("sheets", [])))
            except (DecryptionError, ValueError, KeyError, TypeError) as exc:
                self.problems.append(f"{book_id[:8]}: {exc}")

    def books(self) -> list[BookInfo]:
        return sorted(self._index.values(), key=lambda b: b.name.lower())

    def get(self, book_id: str) -> BookInfo:
        try:
            return self._index[book_id]
        except KeyError:
            raise StoreError("That workbook no longer exists.") from None

    def book_names(self) -> list[str]:
        return [b.name for b in self._index.values()]

    def db_size(self) -> int:
        try:
            return os.path.getsize(self.db_path)
        except OSError:
            return 0

    def validate_book_name(self, name: str, ignore_id: str | None = None) -> str:
        name = (name or "").strip()
        if not name:
            raise StoreError("The workbook name cannot be empty.")
        if len(name) > 120:
            raise StoreError("The workbook name is too long (maximum 120 characters).")
        for b in self._index.values():
            if b.id != ignore_id and b.name.lower() == name.lower():
                raise StoreError(f"A workbook named \"{name}\" already exists.")
        return name

    def unique_book_name(self, base: str) -> str:
        base = (base or "Workbook").strip()[:110] or "Workbook"
        low = {n.lower() for n in self.book_names()}
        if base.lower() not in low:
            return base
        n = 2
        while f"{base} ({n})".lower() in low:
            n += 1
        return f"{base} ({n})"

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _check_id(book_id: str) -> str:
        if not _ID_RE.match(book_id or ""):
            raise StoreError("Invalid workbook id.")
        return book_id

    def _put(self, book_id: str, name: str, wb: Workbook) -> None:
        buf = io.BytesIO()
        try:
            wb.save(buf)
        except Exception as exc:
            raise StoreError(f"Could not save the workbook: {exc}") from exc
        meta = json.dumps({"name": name, "sheets": list(wb.sheetnames)}).encode("utf-8")
        try:
            with self.conn:
                self.conn.execute("INSERT OR REPLACE INTO books(id, meta, data) VALUES (?,?,?)",
                                  (book_id, self.crypto.encrypt(meta), self.crypto.encrypt(buf.getvalue())))
        except sqlite3.Error as exc:
            raise StoreError(f"Could not write to the database: {exc}") from exc
        self._index[book_id] = BookInfo(book_id, name, list(wb.sheetnames))

    # ---------------------------------------------------------- operations
    def load(self, book_id: str) -> Workbook:
        self._check_id(book_id)
        self.get(book_id)
        try:
            row = self.conn.execute("SELECT data FROM books WHERE id=?", (book_id,)).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"Could not read the database: {exc}") from exc
        if row is None:
            raise StoreError("The workbook data is missing.")
        try:
            data = self.crypto.decrypt(bytes(row[0]))
            return load_workbook(io.BytesIO(data))
        except DecryptionError as exc:
            raise StoreError(str(exc)) from exc
        except Exception as exc:
            raise StoreError(f"The workbook data is damaged: {exc}") from exc

    def save(self, book_id: str, wb: Workbook) -> None:
        self._put(book_id, self.get(book_id).name, wb)

    def create_book(self, name: str, wb: Workbook | None = None) -> BookInfo:
        name = self.validate_book_name(name)
        if wb is None:
            wb = Workbook()
            wb.active.title = "Sheet1"
        book_id = uuid.uuid4().hex
        self._put(book_id, name, wb)
        return self._index[book_id]

    def rename_book(self, book_id: str, new_name: str) -> None:
        info = self.get(book_id)
        new_name = self.validate_book_name(new_name, ignore_id=book_id)
        meta = json.dumps({"name": new_name, "sheets": info.sheets}).encode("utf-8")
        try:
            with self.conn:
                self.conn.execute("UPDATE books SET meta=? WHERE id=?", (self.crypto.encrypt(meta), book_id))
        except sqlite3.Error as exc:
            raise StoreError(f"Could not rename: {exc}") from exc
        info.name = new_name

    def duplicate_book(self, book_id: str, new_name: str, wb: Workbook | None = None) -> BookInfo:
        return self.create_book(new_name, wb if wb is not None else self.load(book_id))

    def import_xlsx(self, path: str | Path, name: str | None = None) -> BookInfo:
        path = Path(path)
        try:
            wb = load_workbook(path)
        except Exception as exc:
            raise StoreError(f"\"{path.name}\" is not a readable .xlsx file: {exc}") from exc
        return self.create_book(self.unique_book_name(name or path.stem), wb)

    @staticmethod
    def export_xlsx(wb: Workbook, path: str | Path) -> None:
        try:
            wb.save(str(path))
        except Exception as exc:
            raise StoreError(f"Could not write the file: {exc}") from exc

    def delete_books(self, ids: list[str]) -> None:
        for book_id in ids:
            self._check_id(book_id)
        try:
            with self.conn:
                for book_id in ids:
                    self.conn.execute("DELETE FROM books WHERE id=?", (book_id,))
        except sqlite3.Error as exc:
            raise StoreError(f"Could not delete: {exc}") from exc
        for book_id in ids:
            self._index.pop(book_id, None)

    def delete_sheets(self, book_id: str, sheet_names: list[str]) -> None:
        wb = self.load(book_id)
        remaining = [s for s in wb.sheetnames if s not in set(sheet_names)]
        if not remaining:
            raise StoreError("A workbook needs at least one sheet. Delete the whole workbook instead.")
        for s in sheet_names:
            if s in wb.sheetnames:
                wb.remove(wb[s])
        self.save(book_id, wb)

    def delete_all(self) -> tuple[int, int]:
        n_books = len(self._index)
        n_sheets = sum(len(b.sheets) for b in self._index.values())
        try:
            with self.conn:
                self.conn.execute("DELETE FROM books")
            self.conn.execute("VACUUM")
        except sqlite3.Error as exc:
            raise StoreError(f"Could not delete: {exc}") from exc
        self._index = {}
        return n_books, n_sheets
