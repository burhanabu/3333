"""Qt table model + table view on top of an openpyxl worksheet."""
from __future__ import annotations

import csv
import io
from copy import copy

from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QKeySequence
from PySide6.QtWidgets import QAbstractItemView, QApplication, QTableView

from . import cells

MIN_ROWS = 100
MIN_COLS = 26
MAX_ROWS = 1_048_576
MAX_COLS = 16_384
PX_PER_CHAR = 7


def _qcolor(color):
    try:
        if color is not None and color.type == "rgb" and isinstance(color.rgb, str) and len(color.rgb) == 8:
            return QColor("#" + color.rgb[2:])
    except Exception:
        pass
    return None


class SheetModel(QAbstractTableModel):
    edited = Signal()

    def __init__(self, ws, parent=None):
        super().__init__(parent)
        self.ws = ws
        cells.explode_column_groups(ws)
        self._rows = max(ws.max_row, MIN_ROWS)
        self._cols = max(ws.max_column, MIN_COLS)

    # --------------------------------------------------------------- basics
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._rows

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._cols

    def _peek(self, row, col):
        return self.ws._cells.get((row + 1, col + 1))  # noqa: SLF001 - never creates cells

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            return get_column_letter(section + 1) if orientation == Qt.Orientation.Horizontal else str(section + 1)
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        cell = self._peek(index.row(), index.column())
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return "" if cell is None else cells.display_text(cell.value)
        if cell is None:
            return None
        if role == Qt.ItemDataRole.FontRole:
            f = cell.font
            if f is not None and (f.b or f.i or f.u):
                qf = QFont()
                qf.setBold(bool(f.b))
                qf.setItalic(bool(f.i))
                qf.setUnderline(bool(f.u))
                return qf
        elif role == Qt.ItemDataRole.BackgroundRole:
            fill = cell.fill
            if fill is not None and fill.fill_type == "solid":
                col = _qcolor(fill.fgColor)
                if col is not None:
                    return QBrush(col)
        elif role == Qt.ItemDataRole.ForegroundRole:
            f = cell.font
            col = _qcolor(f.color) if f is not None else None
            if col is not None:
                return QBrush(col)
        elif role == Qt.ItemDataRole.TextAlignmentRole:
            h = cell.alignment.horizontal if cell.alignment is not None else None
            v = Qt.AlignmentFlag.AlignVCenter
            if h == "center":
                return Qt.AlignmentFlag.AlignHCenter | v
            if h == "right" or (h is None and isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool)):
                return Qt.AlignmentFlag.AlignRight | v
            return Qt.AlignmentFlag.AlignLeft | v
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not index.isValid():
            return False
        old = self._peek(index.row(), index.column())
        old_text = "" if old is None else cells.display_text(old.value)
        if str(value) == old_text:
            return True  # unchanged: do not rewrite (keeps dates/floats exactly as stored)
        self._write(index.row(), index.column(), cells.parse_input(str(value)))
        self.dataChanged.emit(index, index)
        self.edited.emit()
        return True

    def _write(self, row, col, value):
        if value is None and self._peek(row, col) is None:
            return
        self.ws.cell(row=row + 1, column=col + 1).value = value

    # -------------------------------------------------------- bulk editing
    def _ensure_size(self, rows, cols):
        rows, cols = min(rows, MAX_ROWS), min(cols, MAX_COLS)
        if rows > self._rows:
            self.beginInsertRows(QModelIndex(), self._rows, rows - 1)
            self._rows = rows
            self.endInsertRows()
        if cols > self._cols:
            self.beginInsertColumns(QModelIndex(), self._cols, cols - 1)
            self._cols = cols
            self.endInsertColumns()

    def set_block(self, top, left, matrix):
        if not matrix:
            return
        height = len(matrix)
        width = max(len(r) for r in matrix)
        self._ensure_size(top + height, left + width)
        for i, row in enumerate(matrix):
            for j, text in enumerate(row):
                if top + i < self._rows and left + j < self._cols:
                    self._write(top + i, left + j, cells.parse_input(text))
        self.dataChanged.emit(self.index(top, left),
                              self.index(min(top + height, self._rows) - 1, min(left + width, self._cols) - 1))
        self.edited.emit()

    def fill_cells(self, indexes, text):
        value = cells.parse_input(text)
        for ix in indexes:
            self._write(ix.row(), ix.column(), value)
        self._emit_box(indexes)
        self.edited.emit()

    def _emit_box(self, indexes):
        if not indexes:
            return
        r1 = min(i.row() for i in indexes)
        r2 = max(i.row() for i in indexes)
        c1 = min(i.column() for i in indexes)
        c2 = max(i.column() for i in indexes)
        self.dataChanged.emit(self.index(r1, c1), self.index(r2, c2))

    # --------------------------------------------------- rows and columns
    def insert_rows(self, at, count=1):
        if self._rows + count > MAX_ROWS:
            return
        self.beginInsertRows(QModelIndex(), at, at + count - 1)
        self.ws.insert_rows(at + 1, count)
        self._rows += count
        self.endInsertRows()
        self.edited.emit()

    def delete_rows(self, at, count=1):
        count = min(count, self._rows - at)
        if count <= 0:
            return
        self.beginRemoveRows(QModelIndex(), at, at + count - 1)
        self.ws.delete_rows(at + 1, count)
        self._rows -= count
        self.endRemoveRows()
        if self._rows < MIN_ROWS:
            self.beginInsertRows(QModelIndex(), self._rows, MIN_ROWS - 1)
            self._rows = MIN_ROWS
            self.endInsertRows()
        self.edited.emit()

    def insert_cols(self, at, count=1):
        if self._cols + count > MAX_COLS:
            return
        self.beginInsertColumns(QModelIndex(), at, at + count - 1)
        self.ws.insert_cols(at + 1, count)
        self._cols += count
        self.endInsertColumns()
        self.edited.emit()

    def delete_cols(self, at, count=1):
        count = min(count, self._cols - at)
        if count <= 0:
            return
        self.beginRemoveColumns(QModelIndex(), at, at + count - 1)
        self.ws.delete_cols(at + 1, count)
        self._cols -= count
        self.endRemoveColumns()
        if self._cols < MIN_COLS:
            self.beginInsertColumns(QModelIndex(), self._cols, MIN_COLS - 1)
            self._cols = MIN_COLS
            self.endInsertColumns()
        self.edited.emit()

    def sort_column(self, col, ascending=True, has_header=True):
        self.beginResetModel()
        try:
            n = cells.sort_rows(self.ws, col, ascending, has_header)
        finally:
            self.endResetModel()
        if n:
            self.edited.emit()
        return n

    # ------------------------------------------------------------ formatting
    def style_state(self, indexes, attr):
        """True if every selected cell already has bold/italic/underline set."""
        if not indexes:
            return False
        for ix in indexes:
            c = self._peek(ix.row(), ix.column())
            if c is None or not getattr(c.font, attr, False):
                return False
        return True

    def apply_style(self, indexes, *, bold=None, italic=None, underline=None,
                    font_color=None, fill=None, clear_fill=False, align=None):
        for ix in indexes:
            cell = self.ws.cell(row=ix.row() + 1, column=ix.column() + 1)
            if any(v is not None for v in (bold, italic, underline, font_color)):
                f = copy(cell.font)
                if bold is not None:
                    f.bold = bold
                if italic is not None:
                    f.italic = italic
                if underline is not None:
                    f.underline = "single" if underline else None
                if font_color is not None:
                    f.color = font_color.lstrip("#").upper()
                cell.font = f
            if fill is not None:
                hexv = fill.lstrip("#").upper()
                cell.fill = PatternFill(fill_type="solid", start_color=hexv, end_color=hexv)
            elif clear_fill:
                cell.fill = PatternFill(fill_type=None)
            if align is not None:
                a = copy(cell.alignment)
                a.horizontal = align
                cell.alignment = a
        self._emit_box(indexes)
        self.edited.emit()


class SheetView(QTableView):
    """Table view with Excel-like copy / cut / paste / delete and column widths."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.horizontalHeader().setDefaultSectionSize(90)
        self.verticalHeader().setDefaultSectionSize(24)
        self.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                             | QAbstractItemView.EditTrigger.EditKeyPressed
                             | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.horizontalHeader().sectionResized.connect(self._on_section_resized)
        self._loading = False

    def set_sheet_model(self, model):
        self._loading = True
        self.setModel(model)
        widths = cells.column_widths(model.ws)
        for c in range(model.columnCount()):
            w = widths.get(c + 1)
            self.setColumnWidth(c, int(w * PX_PER_CHAR + 5) if w else 90)
        self._loading = False
        if model.rowCount() and model.columnCount():
            self.setCurrentIndex(model.index(0, 0))

    def _on_section_resized(self, logical, _old, new):
        model = self.model()
        if self._loading or not isinstance(model, SheetModel):
            return
        letter = get_column_letter(logical + 1)
        model.ws.column_dimensions[letter].width = max(new - 5, 10) / PX_PER_CHAR
        model.edited.emit()

    # ------------------------------------------------------------ clipboard
    def _selected(self):
        sm = self.selectionModel()
        return sm.selectedIndexes() if sm is not None else []

    def copy_selection(self):
        idx = self._selected()
        model = self.model()
        if not idx or model is None:
            return
        r1, r2 = min(i.row() for i in idx), max(i.row() for i in idx)
        c1, c2 = min(i.column() for i in idx), max(i.column() for i in idx)
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
        for r in range(r1, r2 + 1):
            writer.writerow([model.index(r, c).data() or "" for c in range(c1, c2 + 1)])
        QApplication.clipboard().setText(buf.getvalue())

    def clear_selection_values(self):
        idx = self._selected()
        if idx and isinstance(self.model(), SheetModel):
            self.model().fill_cells(idx, "")

    def paste(self):
        model = self.model()
        text = QApplication.clipboard().text()
        if not isinstance(model, SheetModel) or not text:
            return
        if text.endswith("\n"):
            text = text[:-1]
        matrix = [list(r) for r in csv.reader(io.StringIO(text), delimiter="\t")] or [[""]]
        idx = self._selected()
        if len(matrix) == 1 and len(matrix[0]) == 1 and len(idx) > 1:
            model.fill_cells(idx, matrix[0][0])
            return
        cur = self.currentIndex()
        if idx:
            top, left = min(i.row() for i in idx), min(i.column() for i in idx)
        elif cur.isValid():
            top, left = cur.row(), cur.column()
        else:
            return
        model.set_block(top, left, matrix)

    def keyPressEvent(self, event):
        editing = self.state() == QAbstractItemView.State.EditingState
        if not editing:
            if event.matches(QKeySequence.StandardKey.Copy):
                self.copy_selection()
                return
            if event.matches(QKeySequence.StandardKey.Cut):
                self.copy_selection()
                self.clear_selection_values()
                return
            if event.matches(QKeySequence.StandardKey.Paste):
                self.paste()
                return
            if event.key() == Qt.Key.Key_Delete:
                self.clear_selection_values()
                return
        super().keyPressEvent(event)
