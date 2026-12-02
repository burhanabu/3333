"""Spreadsheet page: sidebar (workbooks + sheets) and the grid. Embedded in the MY DESK window."""
from __future__ import annotations

import re
from bisect import bisect_right
from pathlib import Path

from openpyxl.utils import get_column_letter
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QKeySequence
from PySide6.QtWidgets import (QAbstractItemDelegate, QApplication, QColorDialog, QComboBox,
                               QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter,
                               QStackedWidget, QStyle, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from . import cells
from .ui_manage import plural
from .sheetmodel import SheetModel, SheetView
from .store import StoreError, WorkbookStore, unique_sheet_name, validate_sheet_name

_NO_NATIVE = QFileDialog.Option.DontUseNativeDialog  # native dialogs write Windows "recent" lists


class Doc:
    """A workbook currently loaded in memory."""

    def __init__(self, book_id, wb):
        self.id = book_id
        self.wb = wb
        self.dirty = False


class SpreadsheetPage(QMainWindow):
    def __init__(self, store: WorkbookStore, on_manage):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Widget)   # embedded page, not a separate window
        self.store = store
        self.on_manage = on_manage
        self.docs: dict[str, Doc] = {}
        self.current: tuple[str, str] | None = None
        self.model: SheetModel | None = None
        self._refreshing = False
        self._filter_active = False

        self._build_sidebar()
        self._build_content()
        splitter = QSplitter()
        splitter.addWidget(self.sidebar)
        splitter.addWidget(self.stack)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 960])
        self.setCentralWidget(splitter)
        self._build_menus()
        self.refresh_tree()
        self.statusBar().showMessage("Ready")
        if self.store.problems:
            QMessageBox.warning(self, "Some files could not be read",
                                "These stored files are damaged and were skipped:\n\n" + "\n".join(self.store.problems))

    # ------------------------------------------------------------------ UI
    def _build_sidebar(self):
        self.sidebar = QWidget()
        lay = QVBoxLayout(self.sidebar)
        lay.setContentsMargins(8, 8, 8, 8)
        btn_new = QPushButton("＋  New Workbook")
        btn_new.clicked.connect(self.new_workbook)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.currentItemChanged.connect(self._on_tree_selected)
        self.btn_manage = QPushButton("Manage Files")
        self.btn_manage.setMinimumHeight(40)
        self.btn_manage.setStyleSheet("QPushButton{background:#c62828;color:white;font-weight:600;"
                                      "font-size:14px;border-radius:5px;}QPushButton:hover{background:#d32f2f;}")
        self.btn_manage.clicked.connect(self.manage_files)
        lay.addWidget(btn_new)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.btn_manage)

    def _build_content(self):
        self.stack = QStackedWidget()
        empty = QLabel("Select a workbook on the left, or create a new one.")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setStyleSheet("color:#777;font-size:15px;")
        self.stack.addWidget(empty)

        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(6, 6, 6, 6)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find / filter text…")
        self.search.returnPressed.connect(self.find_next)
        self.search_col = QComboBox()
        self.search_col.setToolTip("Search in all columns or just one")
        b_find = QPushButton("Find Next")
        b_find.clicked.connect(self.find_next)
        b_filter = QPushButton("Filter")
        b_filter.setToolTip("Show only rows that contain the text (row 1 stays visible as the header)")
        b_filter.clicked.connect(self.apply_filter)
        b_clear = QPushButton("Clear")
        b_clear.clicked.connect(self.clear_filter)
        for w in (self.search, self.search_col, b_find, b_filter, b_clear):
            bar.addWidget(w)
        bar.setStretch(0, 1)
        self.view = SheetView()
        v.addLayout(bar)
        v.addWidget(self.view, 1)
        self.stack.addWidget(page)

    def _act(self, text, slot, shortcut=None):
        a = QAction(text, self)
        a.triggered.connect(lambda _=False: slot())
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        return a

    def _build_menus(self):
        mb = self.menuBar()
        f = mb.addMenu("&File")
        f.addAction(self._act("New Workbook…", self.new_workbook, "Ctrl+N"))
        f.addAction(self._act("Open Excel File(s) (.xlsx)…", self.open_xlsx, "Ctrl+O"))
        f.addSeparator()
        f.addAction(self._act("Save", self.save_current, "Ctrl+S"))
        f.addAction(self._act("Save All", self.save_all, "Ctrl+Shift+S"))
        f.addAction(self._act("Save As (new workbook name)…", self.save_as))
        f.addSeparator()
        f.addAction(self._act("Import CSV into New Sheet…", self.import_csv))
        f.addAction(self._act("Export Sheet to CSV…", self.export_csv))
        f.addAction(self._act("Export Workbook to Excel (.xlsx)…", self.export_xlsx))
        f.addSeparator()
        f.addAction(self._act("Manage Files…", self.manage_files))

        e = mb.addMenu("&Edit")
        e.addAction(self._act("Insert Row Above", lambda: self._insert("row")))
        e.addAction(self._act("Insert Column Left", lambda: self._insert("col")))
        e.addAction(self._act("Delete Selected Row(s)", lambda: self._delete("row")))
        e.addAction(self._act("Delete Selected Column(s)", lambda: self._delete("col")))
        e.addSeparator()
        e.addSeparator()
        self.act_header = QAction("First row is a header (for sorting)", self)
        self.act_header.setCheckable(True)
        self.act_header.setChecked(True)
        e.addAction(self.act_header)
        e.addAction(self._act("Sort Column A → Z", lambda: self._sort(True)))
        e.addAction(self._act("Sort Column Z → A", lambda: self._sort(False)))
        e.addSeparator()
        e.addAction(self._act("Find…", lambda: self.search.setFocus(), "Ctrl+F"))
        e.addAction(self._act("Clear Filter", self.clear_filter))

        fm = mb.addMenu("F&ormat")
        fm.addAction(self._act("Bold", lambda: self._toggle("b"), "Ctrl+B"))
        fm.addAction(self._act("Italic", lambda: self._toggle("i"), "Ctrl+I"))
        fm.addAction(self._act("Underline", lambda: self._toggle("u"), "Ctrl+U"))
        fm.addSeparator()
        fm.addAction(self._act("Fill Colour…", lambda: self._pick_color("fill")))
        fm.addAction(self._act("Remove Fill", lambda: self._style(clear_fill=True)))
        fm.addAction(self._act("Text Colour…", lambda: self._pick_color("font")))
        fm.addSeparator()
        for label, al in (("Align Left", "left"), ("Align Centre", "center"), ("Align Right", "right")):
            fm.addAction(self._act(label, lambda al=al: self._style(align=al)))

    # --------------------------------------------------------------- helpers
    def _warn(self, text, title="Problem"):
        QMessageBox.warning(self, title, text)

    def _ask_name(self, title, label, default=""):
        text, ok = QInputDialog.getText(self, title, label, QLineEdit.EchoMode.Normal, default)
        return text.strip() if ok else None

    def _doc(self, book_id) -> Doc:
        doc = self.docs.get(book_id)
        if doc is None:
            doc = Doc(book_id, self.store.load(book_id))
            self.docs[book_id] = doc
        return doc

    def _commit_editor(self):
        w = QApplication.focusWidget()
        if w is not None and w is not self.view and self.view.isAncestorOf(w):
            self.view.commitData(w)
            self.view.closeEditor(w, QAbstractItemDelegate.EndEditHint.NoHint)

    def _sheet_names(self, book_id):
        d = self.docs.get(book_id)
        return list(d.wb.sheetnames) if d else list(self.store.get(book_id).sheets)

    # ---------------------------------------------------------------- tree
    def refresh_tree(self, select: tuple[str, str] | None = None):
        expanded = {self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)["id"]
                    for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()}
        if select:
            expanded.add(select[0])
        self._refreshing = True
        self.tree.clear()
        style = self.style()
        target = None
        for b in self.store.books():
            doc = self.docs.get(b.id)
            sheets = list(doc.wb.sheetnames) if doc else b.sheets
            top = QTreeWidgetItem([b.name + ("  •" if doc and doc.dirty else "")])
            top.setIcon(0, style.standardIcon(QStyle.StandardPixmap.SP_DirIcon))
            top.setData(0, Qt.ItemDataRole.UserRole, {"kind": "book", "id": b.id, "name": b.name})
            for s in sheets:
                child = QTreeWidgetItem([s])
                child.setIcon(0, style.standardIcon(QStyle.StandardPixmap.SP_FileIcon))
                child.setData(0, Qt.ItemDataRole.UserRole, {"kind": "sheet", "id": b.id, "name": s})
                top.addChild(child)
                if select and select == (b.id, s):
                    target = child
            self.tree.addTopLevelItem(top)
            top.setExpanded(b.id in expanded)
        if target is not None:
            self.tree.setCurrentItem(target)
        self._refreshing = False

    def _on_tree_selected(self, item, _prev):
        if self._refreshing or item is None:
            return
        meta = item.data(0, Qt.ItemDataRole.UserRole)
        try:
            if meta["kind"] == "sheet":
                self.show_sheet(meta["id"], meta["name"])
            else:
                names = self._sheet_names(meta["id"])
                if names:
                    self.show_sheet(meta["id"], names[0])
                item.setExpanded(True)
        except StoreError as exc:
            self._warn(str(exc), "Cannot open")
            self.show_empty()

    def show_empty(self):
        self.current = None
        self.model = None
        self.view.setModel(None)
        self.stack.setCurrentIndex(0)

    def show_sheet(self, book_id, sheet_name):
        self._commit_editor()
        doc = self._doc(book_id)
        ws = doc.wb[sheet_name]
        model = SheetModel(ws)
        model.edited.connect(self._on_edited)
        self.view.set_sheet_model(model)
        self.model = model
        self.current = (book_id, sheet_name)
        self._reset_filter_ui()
        self.stack.setCurrentIndex(1)
        self._update_title()

    def _update_title(self):
        if not self.current:
            return
        bid, sn = self.current
        doc = self.docs.get(bid)
        self.statusBar().showMessage(f"{self.store.get(bid).name} – {sn}" + ("   (unsaved changes)" if doc and doc.dirty else ""))

    def _mark_dirty(self, book_id):
        self.docs[book_id].dirty = True
        self._update_dirty_marks()

    def _on_edited(self):
        if self.current:
            self._mark_dirty(self.current[0])

    def _update_dirty_marks(self):
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            meta = top.data(0, Qt.ItemDataRole.UserRole)
            doc = self.docs.get(meta["id"])
            top.setText(0, meta["name"] + ("  •" if doc and doc.dirty else ""))
        self._update_title()

    def _tree_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        meta = item.data(0, Qt.ItemDataRole.UserRole)
        bid, name = meta["id"], meta["name"]
        m = QMenu(self)
        if meta["kind"] == "book":
            m.addAction("Add Sheet", lambda: self.add_sheet(bid))
            m.addAction("Rename Workbook…", lambda: self.rename_book(bid))
            m.addAction("Duplicate Workbook", lambda: self.duplicate_book(bid))
            m.addAction("Export to Excel (.xlsx)…", lambda: self.export_xlsx(bid))
            m.addSeparator()
            m.addAction("Delete Workbook…", lambda: self.delete_book(bid))
        else:
            m.addAction("Rename Sheet…", lambda: self.rename_sheet(bid, name))
            m.addAction("Duplicate Sheet", lambda: self.duplicate_sheet(bid, name))
            m.addAction("Add Sheet", lambda: self.add_sheet(bid))
            m.addSeparator()
            m.addAction("Delete Sheet…", lambda: self.delete_sheet(bid, name))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    # ------------------------------------------------------ workbook actions
    def new_workbook(self):
        name = self._ask_name("New Workbook", "Workbook name:", self.store.unique_book_name("Workbook"))
        if name is None:
            return
        try:
            info = self.store.create_book(name)
            self.refresh_tree(select=(info.id, info.sheets[0]))
        except StoreError as exc:
            self._warn(str(exc))

    def rename_book(self, book_id):
        info = self.store.get(book_id)
        name = self._ask_name("Rename Workbook", "New name:", info.name)
        if name is None or name == info.name:
            return
        try:
            self.store.rename_book(book_id, name)
        except StoreError as exc:
            self._warn(str(exc))
            return
        if book_id in self.docs:
            self.docs[book_id].wb.properties.title = name
        self.refresh_tree(select=self.current)
        self._update_title()

    def duplicate_book(self, book_id):
        self._commit_editor()
        try:
            doc = self.docs.get(book_id)
            new_name = self.store.unique_book_name(self.store.get(book_id).name + " (copy)")
            info = self.store.duplicate_book(book_id, new_name, doc.wb if doc else None)
            self.refresh_tree(select=(info.id, info.sheets[0]))
        except StoreError as exc:
            self._warn(str(exc))

    def save_as(self):
        if not self.current:
            return
        self._commit_editor()
        bid = self.current[0]
        name = self._ask_name("Save As", "Save a copy under this workbook name:",
                              self.store.unique_book_name(self.store.get(bid).name + " (copy)"))
        if name is None:
            return
        try:
            info = self.store.duplicate_book(bid, name, self.docs[bid].wb)
            self.refresh_tree(select=(info.id, info.sheets[0]))
        except StoreError as exc:
            self._warn(str(exc))

    def delete_book(self, book_id):
        info = self.store.get(book_id)
        r = QMessageBox.question(
            self, "Delete workbook",
            f"Permanently delete the workbook \"{info.name}\" with {plural(len(info.sheets), 'sheet')}?\n\n"
            "This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if r != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.delete_books([book_id])
        except StoreError as exc:
            self._warn(str(exc))
            return
        self.docs.pop(book_id, None)
        if self.current and self.current[0] == book_id:
            self.show_empty()
        self.refresh_tree()

    # -------------------------------------------------------- sheet actions
    def add_sheet(self, book_id):
        try:
            doc = self._doc(book_id)
            default = unique_sheet_name(f"Sheet{len(doc.wb.sheetnames) + 1}", doc.wb.sheetnames)
            name = self._ask_name("Add Sheet", "Sheet name:", default)
            if name is None:
                return
            name = validate_sheet_name(name, doc.wb.sheetnames)
            doc.wb.create_sheet(name)
            self._mark_dirty(book_id)
            self.refresh_tree(select=(book_id, name))
        except StoreError as exc:
            self._warn(str(exc))

    def rename_sheet(self, book_id, old):
        try:
            doc = self._doc(book_id)
            name = self._ask_name("Rename Sheet", "New name:", old)
            if name is None or name == old:
                return
            name = validate_sheet_name(name, doc.wb.sheetnames, ignore=old)
            doc.wb[old].title = name
            self._mark_dirty(book_id)
            if self.current == (book_id, old):
                self.current = (book_id, name)
            self.refresh_tree(select=self.current)
        except StoreError as exc:
            self._warn(str(exc))

    def duplicate_sheet(self, book_id, name):
        try:
            self._commit_editor()
            doc = self._doc(book_id)
            copy_ws = doc.wb.copy_worksheet(doc.wb[name])
            copy_ws.title = unique_sheet_name(name + " copy", [s for s in doc.wb.sheetnames if s != copy_ws.title])
            self._mark_dirty(book_id)
            self.refresh_tree(select=(book_id, copy_ws.title))
        except StoreError as exc:
            self._warn(str(exc))

    def delete_sheet(self, book_id, name):
        try:
            doc = self._doc(book_id)
        except StoreError as exc:
            self._warn(str(exc))
            return
        if len(doc.wb.sheetnames) <= 1:
            self._warn("A workbook needs at least one sheet. Delete the whole workbook instead.")
            return
        r = QMessageBox.question(self, "Delete sheet",
                                 f"Permanently delete the sheet \"{name}\"?\n\nThis cannot be undone.",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                 QMessageBox.StandardButton.Cancel)
        if r != QMessageBox.StandardButton.Yes:
            return
        doc.wb.remove(doc.wb[name])
        try:
            self.store.save(book_id, doc.wb)  # deletion is permanent right away
            doc.dirty = False
        except StoreError as exc:
            self._warn(str(exc))
        if self.current == (book_id, name):
            self.show_empty()
            self.current = None
        self.refresh_tree()

    # -------------------------------------------------------------- saving
    def save_current(self):
        if self.current:
            self._commit_editor()
            self._save_docs([self.docs[self.current[0]]])

    def save_all(self):
        self._commit_editor()
        return self._save_docs([d for d in self.docs.values() if d.dirty])

    def _save_docs(self, docs) -> bool:
        ok = True
        for d in docs:
            try:
                self.store.save(d.id, d.wb)
                d.dirty = False
            except StoreError as exc:
                ok = False
                self._warn(str(exc), "Save failed")
        self._update_dirty_marks()
        if ok:
            self.statusBar().showMessage("Saved", 3000)
        return ok

    # ----------------------------------------------------- import / export
    def open_xlsx(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Open Excel file(s)", str(Path.home()),
                                                "Excel workbooks (*.xlsx *.xlsm)", options=_NO_NATIVE)
        last = None
        for p in paths:
            try:
                last = self.store.import_xlsx(p)
            except StoreError as exc:
                self._warn(str(exc), "Cannot open")
        if last:
            self.refresh_tree(select=(last.id, last.sheets[0]))
            self.statusBar().showMessage("Imported into the app's encrypted storage (the original file is untouched).", 6000)

    def export_xlsx(self, book_id=None):
        book_id = book_id or (self.current[0] if self.current else None)
        if not book_id:
            return
        self._commit_editor()
        try:
            name = self.store.get(book_id).name
            doc = self.docs.get(book_id)
            wb = doc.wb if doc else self.store.load(book_id)
            safe = re.sub(r'[\\/:*?"<>|]+', "_", name)
            path, _ = QFileDialog.getSaveFileName(self, "Export to Excel", str(Path.home() / f"{safe}.xlsx"),
                                                  "Excel workbook (*.xlsx)", options=_NO_NATIVE)
            if path:
                if not path.lower().endswith(".xlsx"):
                    path += ".xlsx"
                self.store.export_xlsx(wb, path)
                self.statusBar().showMessage("Exported", 4000)
        except StoreError as exc:
            self._warn(str(exc))

    def import_csv(self):
        if not self.current:
            self._warn("Select or create a workbook first - the CSV is added as a new sheet in it.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import CSV", str(Path.home()),
                                              "CSV files (*.csv *.txt)", options=_NO_NATIVE)
        if not path:
            return
        bid = self.current[0]
        try:
            doc = self._doc(bid)
            title = unique_sheet_name(Path(path).stem, doc.wb.sheetnames)
            safe = re.sub(r"[\[\]:*?/\\]", "_", title)[:31] or "CSV"
            ws = doc.wb.create_sheet(safe)
            try:
                rows = cells.import_csv_into(ws, path)
            except Exception:
                doc.wb.remove(ws)
                raise
            self._mark_dirty(bid)
            self.refresh_tree(select=(bid, ws.title))
            self.statusBar().showMessage(f"Imported {plural(rows, 'row')}", 5000)
        except StoreError as exc:
            self._warn(str(exc))
        except (OSError, ValueError) as exc:
            self._warn(f"Could not import the CSV file: {exc}")

    def export_csv(self):
        if not self.current:
            return
        self._commit_editor()
        bid, sn = self.current
        safe = re.sub(r'[\\/:*?"<>|]+', "_", sn)
        path, _ = QFileDialog.getSaveFileName(self, "Export sheet to CSV",
                                              str(Path.home() / (safe + ".csv")),
                                              "CSV file (*.csv)", options=_NO_NATIVE)
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            n = cells.export_ws_csv(self.docs[bid].wb[sn], path)
            self.statusBar().showMessage(f"Exported {plural(n, 'row')}", 4000)
        except OSError as exc:
            self._warn(f"Could not write the CSV file: {exc}")

    # ---------------------------------------------------------- manage files
    def manage_files(self):
        self.on_manage()

    def prepare_leave(self) -> bool:
        """Called before the Manage Files page opens: unsaved work must be saved first."""
        self._commit_editor()
        if not any(d.dirty for d in self.docs.values()):
            return True
        r = QMessageBox.question(self, "Unsaved changes",
                                 "Open workbooks have unsaved changes. Save them before managing files?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                 QMessageBox.StandardButton.Yes)
        return r == QMessageBox.StandardButton.Yes and self.save_all()

    def reset_after_manage(self):
        """Files were deleted elsewhere: forget everything that is cached in memory."""
        self.docs.clear()
        self.show_empty()
        self.refresh_tree()

    # ------------------------------------------------- rows, columns, style
    @staticmethod
    def _ranges(nums):
        """[3,4,5,9] -> [(3,3 count)...] as (start, count) tuples."""
        out, nums = [], sorted(set(nums))
        for n in nums:
            if out and n == out[-1][0] + out[-1][1]:
                out[-1][1] += 1
            else:
                out.append([n, 1])
        return [(a, b) for a, b in out]

    def _insert(self, kind):
        if not self.model:
            return
        cur = self.view.currentIndex()
        self.clear_filter()
        if kind == "row":
            self.model.insert_rows(cur.row() if cur.isValid() else 0)
        else:
            self.model.insert_cols(cur.column() if cur.isValid() else 0)
            self._fill_col_combo()

    def _delete(self, kind):
        if not self.model:
            return
        idx = self.view.selectionModel().selectedIndexes()
        if not idx:
            return
        nums = {i.row() if kind == "row" else i.column() for i in idx}
        word = "row" if kind == "row" else "column"
        r = QMessageBox.question(self, f"Delete {word}s",
                                 f"Delete {plural(len(nums), word)}? This cannot be undone.",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                 QMessageBox.StandardButton.Cancel)
        if r != QMessageBox.StandardButton.Yes:
            return
        self.clear_filter()
        for start, count in reversed(self._ranges(nums)):
            (self.model.delete_rows if kind == "row" else self.model.delete_cols)(start, count)

    def _selection(self):
        return self.view.selectionModel().selectedIndexes() if self.model else []

    def _style(self, **kw):
        idx = self._selection()
        if idx:
            self.model.apply_style(idx, **kw)

    def _toggle(self, which):
        idx = self._selection()
        if not idx:
            return
        attr = {"b": "b", "i": "i", "u": "u"}[which]
        new = not self.model.style_state(idx, attr)
        self.model.apply_style(idx, **{{"b": "bold", "i": "italic", "u": "underline"}[which]: new})

    def _pick_color(self, target):
        if not self._selection():
            return
        col = QColorDialog.getColor(QColor("#ffff00" if target == "fill" else "#000000"), self, "Choose colour")
        if col.isValid():
            self._style(**({"fill": col.name()} if target == "fill" else {"font_color": col.name()}))

    def _sort(self, ascending):
        if not self.model:
            return
        cur = self.view.currentIndex()
        if not cur.isValid():
            self._warn("Click a cell in the column you want to sort by.")
            return
        self.clear_filter()
        n = self.model.sort_column(cur.column(), ascending, self.act_header.isChecked())
        self.statusBar().showMessage(f"Sorted {plural(n, 'row')} by column {get_column_letter(cur.column() + 1)}", 5000)

    # ----------------------------------------------------- search / filter
    def _fill_col_combo(self):
        self.search_col.blockSignals(True)
        self.search_col.clear()
        self.search_col.addItem("All columns", None)
        if self.model:
            for c in range(self.model.columnCount()):
                self.search_col.addItem(f"Column {get_column_letter(c + 1)}", c)
        self.search_col.blockSignals(False)

    def _reset_filter_ui(self):
        self.search.clear()
        self._filter_active = False
        self._fill_col_combo()

    def find_next(self):
        if not self.model:
            return
        text = self.search.text()
        hits = cells.find_cells(self.model.ws, text, self.search_col.currentData())
        if not hits:
            self.statusBar().showMessage("No matches", 4000)
            return
        cur = self.view.currentIndex()
        pos = (cur.row(), cur.column()) if cur.isValid() else (-1, -1)
        i = bisect_right(hits, pos)
        if i >= len(hits):
            i = 0
        r, c = hits[i]
        ix = self.model.index(r, c)
        self.view.setCurrentIndex(ix)
        self.view.scrollTo(ix)
        self.statusBar().showMessage(f"Match {i + 1} of {len(hits)}", 4000)

    def apply_filter(self):
        if not self.model:
            return
        text = self.search.text()
        if not text:
            self.clear_filter()
            return
        rows = {r for r, _c in cells.find_cells(self.model.ws, text, self.search_col.currentData())}
        for r in range(self.model.rowCount()):
            self.view.setRowHidden(r, r != 0 and r not in rows)
        self._filter_active = True
        self.statusBar().showMessage(f"Showing {plural(len(rows), 'matching row')}", 5000)

    def clear_filter(self):
        if self.model and self._filter_active:
            for r in range(self.model.rowCount()):
                self.view.setRowHidden(r, False)
        self._filter_active = False

    # --------------------------------------------------------------- closing
    def confirm_close(self) -> bool:
        """Ask to save unsaved workbooks. Returns False if the user cancels."""
        self._commit_editor()
        dirty = [d for d in self.docs.values() if d.dirty]
        if not dirty:
            return True
        names = "\n".join("• " + self.store.get(d.id).name for d in dirty)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Unsaved changes")
        box.setText("Save changes to these workbooks before closing?\n\n" + names)
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Don't Save", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.exec()
        clicked = box.clickedButton()
        if clicked is cancel:
            return False
        if clicked is save:
            return self.save_all()
        return True
