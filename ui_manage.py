"""Manage Files page: view, select and permanently delete workbooks / sheets stored by MY DESK."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .store import StoreError, WorkbookStore


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class ManageFilesPage(QWidget):
    data_changed = Signal()

    def __init__(self, store: WorkbookStore, parent=None):
        super().__init__(parent)
        self.store = store

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemChanged.connect(self._update_summary)
        self.summary = QLabel()
        self.summary.setWordWrap(True)

        btn_all = QPushButton("Select All")
        btn_none = QPushButton("Select None")
        btn_all.clicked.connect(lambda: self._set_all(Qt.CheckState.Checked))
        btn_none.clicked.connect(lambda: self._set_all(Qt.CheckState.Unchecked))
        self.btn_delete = QPushButton("Delete Selected…")
        self.btn_delete.clicked.connect(self._delete_selected)
        self.btn_delete_all = QPushButton("Delete Everything…")
        self.btn_delete_all.clicked.connect(self._delete_everything)
        for b in (self.btn_delete, self.btn_delete_all):
            b.setStyleSheet("QPushButton{background:#b71c1c;color:white;padding:6px 10px;border-radius:4px;}"
                            "QPushButton:disabled{background:#999;}")

        top = QHBoxLayout()
        top.addWidget(btn_all)
        top.addWidget(btn_none)
        top.addStretch(1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.btn_delete)
        bottom.addWidget(self.btn_delete_all)
        bottom.addStretch(1)

        lay = QVBoxLayout(self)
        title = QLabel("Manage Files")
        title.setStyleSheet("font-size:20px;font-weight:600;")
        lay.addWidget(title)
        lay.addWidget(QLabel("All workbooks stored by MY DESK. Tick workbooks or individual sheets. "
                             "Ticking every sheet of a workbook selects the whole workbook."))
        lay.addLayout(top)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.summary)
        lay.addLayout(bottom)
        self.refresh()

    # ---------------------------------------------------------------- data
    def refresh(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        for b in self.store.books():
            top = QTreeWidgetItem([f"{b.name}   ({plural(len(b.sheets), 'sheet')})"])
            top.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                         | Qt.ItemFlag.ItemIsAutoTristate)
            top.setData(0, Qt.ItemDataRole.UserRole, {"id": b.id, "name": b.name, "n": len(b.sheets)})
            for s in b.sheets:
                child = QTreeWidgetItem([s])
                child.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Unchecked)
                child.setData(0, Qt.ItemDataRole.UserRole, {"sheet": s})
                top.addChild(child)
            top.setCheckState(0, Qt.CheckState.Unchecked)
            self.tree.addTopLevelItem(top)
        self.tree.expandAll()
        self.tree.blockSignals(False)
        self._update_summary()

    def _set_all(self, state):
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            top.setCheckState(0, state)
            for j in range(top.childCount()):
                top.child(j).setCheckState(0, state)
        self.tree.blockSignals(False)
        self._update_summary()

    def selection(self):
        """-> (whole_books, single_sheets)
        whole_books: [{'id','name','n'}]   single_sheets: [(book_id, book_name, sheet_name)]"""
        books, sheets = [], []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            meta = top.data(0, Qt.ItemDataRole.UserRole)
            checked = [top.child(j).data(0, Qt.ItemDataRole.UserRole)["sheet"]
                       for j in range(top.childCount())
                       if top.child(j).checkState(0) == Qt.CheckState.Checked]
            if len(checked) == top.childCount() and checked:
                books.append(meta)
            else:
                sheets.extend((meta["id"], meta["name"], s) for s in checked)
        return books, sheets

    def _update_summary(self, *_):
        books, sheets = self.selection()
        in_books = sum(b["n"] for b in books)
        total_books = self.tree.topLevelItemCount()
        self.summary.setText(
            f"Selected: {plural(len(books), 'workbook')} (containing {plural(in_books, 'sheet')}) "
            f"and {plural(len(sheets), 'individual sheet')}.   "
            f"Stored in total: {plural(total_books, 'workbook')}.")
        self.btn_delete.setEnabled(bool(books or sheets))
        self.btn_delete_all.setEnabled(total_books > 0)

    # ------------------------------------------------------------- deleting
    def _delete_selected(self):
        books, sheets = self.selection()
        if not books and not sheets:
            return
        in_books = sum(b["n"] for b in books)
        other_books = len({s[0] for s in sheets})
        lines = [f"• {plural(len(books), 'workbook')}, containing {plural(in_books, 'sheet')} in total",
                 f"• {plural(len(sheets), 'individual sheet')}"
                 + (f", from {plural(other_books, 'other workbook')}" if sheets else "")]
        detail = [f"Workbook: {b['name']}" for b in books] + [f"Sheet: {s[1]} / {s[2]}" for s in sheets]
        if not self._confirm("Permanently delete?",
                             "This will permanently delete:\n\n" + "\n".join(lines)
                             + "\n\nThis cannot be undone.", "\n".join(detail)):
            return
        errors = []
        try:
            self.store.delete_books([b["id"] for b in books])
        except StoreError as exc:
            errors.append(str(exc))
        grouped: dict[str, list[str]] = {}
        for bid, _name, s in sheets:
            grouped.setdefault(bid, []).append(s)
        for bid, names in grouped.items():
            try:
                self.store.delete_sheets(bid, names)
            except StoreError as exc:
                errors.append(str(exc))
        self.data_changed.emit()
        self.refresh()
        if errors:
            QMessageBox.warning(self, "Some items were not deleted", "\n".join(errors))

    def _delete_everything(self):
        books = self.store.books()
        n_sheets = sum(len(b.sheets) for b in books)
        if not self._confirm("Delete EVERYTHING?",
                             f"This will permanently delete ALL data in the application:\n\n"
                             f"• {plural(len(books), 'workbook')}\n• {plural(n_sheets, 'sheet')}\n\n"
                             "This cannot be undone.", "\n".join(b.name for b in books)):
            return
        word, ok = QInputDialog.getText(self, "Final confirmation",
                                        "Type DELETE (in capitals) to confirm:", QLineEdit.EchoMode.Normal)
        if not ok or word.strip() != "DELETE":
            QMessageBox.information(self, "Cancelled", "Nothing was deleted.")
            return
        try:
            nb, ns = self.store.delete_all()
        except StoreError as exc:
            QMessageBox.warning(self, "Delete failed", str(exc))
        else:
            QMessageBox.information(self, "Done", f"Deleted {plural(nb, 'workbook')} and {plural(ns, 'sheet')}.")
        self.data_changed.emit()
        self.refresh()

    def _confirm(self, title, text, detail="") -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        if detail:
            box.setDetailedText(detail)
        yes = box.addButton("Delete permanently", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is yes
