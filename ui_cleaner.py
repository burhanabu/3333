"""PC Cleaner page: scan -> report -> you decide -> review -> confirm -> clean -> summary."""
from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QProgressBar, QPushButton, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QTextBrowser, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from . import cleaner as C
from . import winutils

GROUP_COLORS = {C.G_SAFE: "#E8F5E9", C.G_REVIEW: "#FFF8E1", C.G_PERSONAL: "#E3F2FD",
                C.G_SYSTEM: "#FFEBEE", C.G_DESK: "#F3E5F5", C.G_VIDEO: "#FFF3E0"}
MODE_TEXT = {
    "quick": "<b>Quick Clean</b> looks for temporary files, temporary folders, thumbnails, browser cache and other "
             "junk that is normally safe to remove. It does <b>not</b> scan your personal files.<br><br>"
             "Nothing is deleted until you have read the report, ticked what you want and confirmed.",
    "full": "<b>Full Clean</b> also scans personal areas: Downloads, Documents, Pictures, Desktop, Videos, browser "
            "profile data and any folders you add. <b>Nothing is selected or deleted automatically.</b> Personal "
            "files can only be removed one by one, by you, after a confirmation.",
}


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


# ------------------------------------------------------------------ workers
class ScanWorker(QThread):
    progress = Signal(str)

    def __init__(self, cats, guard):
        super().__init__()
        self.cats, self.guard = cats, guard
        self.cancel = threading.Event()

    def run(self):
        now = time.time()
        todo = [c for c in self.cats if not c.scanned]
        for i, cat in enumerate(todo, 1):
            if self.cancel.is_set():
                break
            self.progress.emit(f"Scanning {cat.name}…  ({i}/{len(todo)})")
            try:
                C.scan_category(cat, self.guard, now, self.cancel)
            except Exception as exc:  # noqa: BLE001 - one bad folder must not stop the scan
                cat.error = str(exc)
                cat.scanned = True


class CleanWorker(QThread):
    progress = Signal(str, int, int)
    finished_ok = Signal(object)

    def __init__(self, cats, guard, recycle):
        super().__init__()
        self.cats, self.guard, self.recycle = cats, guard, recycle
        self.cancel = threading.Event()

    def run(self):
        try:
            summary = C.run_clean(self.cats, self.guard, self.recycle, self.cancel,
                                  lambda m, d, t: self.progress.emit(m, d, t))
        except Exception as exc:  # noqa: BLE001
            summary = C.CleanSummary(errors=[f"Unexpected error: {exc}"])
        self.finished_ok.emit(summary)


# ------------------------------------------------------------------ dialogs
class FilePickDialog(QDialog):
    """Tick individual files. Nothing is ticked unless you tick it."""

    def __init__(self, cat: C.Category, parent=None):
        super().__init__(parent)
        self.cat = cat
        self.setWindowTitle(f"Review files – {cat.name}")
        self.resize(900, 600)
        lay = QVBoxLayout(self)
        note = f"Largest files first. Tick only files you are sure you want to remove. {plural(len(cat.entries), 'file')} listed"
        if cat.truncated:
            note += f" (the largest {C.MAX_PICK_ENTRIES} of {cat.count})"
        lay.addWidget(QLabel(note + "."))
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name or folder…")
        self.filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self.filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["File", "Size", "Modified", "Folder"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setColumnWidth(0, 300)
        self.tree.setColumnWidth(1, 90)
        self.tree.setColumnWidth(2, 90)
        lay.addWidget(self.tree, 1)
        self.tree.blockSignals(True)
        for e in cat.entries:
            it = QTreeWidgetItem([os.path.basename(e.path), C.fmt_size(e.size),
                                  time.strftime("%Y-%m-%d", time.localtime(e.mtime)), os.path.dirname(e.path)])
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            it.setCheckState(0, Qt.CheckState.Checked if e.path in cat.chosen else Qt.CheckState.Unchecked)
            it.setData(0, Qt.ItemDataRole.UserRole, (e.path, e.size))
            self.tree.addTopLevelItem(it)
        self.tree.blockSignals(False)
        self.tree.itemChanged.connect(self._update)
        self.summary = QLabel()
        lay.addWidget(self.summary)
        row = QHBoxLayout()
        b_shown = QPushButton("Tick shown files")
        b_none = QPushButton("Untick all")
        b_shown.clicked.connect(lambda: self._bulk(True))
        b_none.clicked.connect(lambda: self._bulk(False))
        b_cancel = QPushButton("Cancel")
        b_cancel.clicked.connect(self.reject)
        b_done = QPushButton("Done")
        b_done.setDefault(True)
        b_done.clicked.connect(self._done)
        for w in (b_shown, b_none):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(b_cancel)
        row.addWidget(b_done)
        lay.addLayout(row)
        self._update()

    def _apply_filter(self, text):
        t = text.lower()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            it.setHidden(bool(t) and t not in (it.text(0) + " " + it.text(3)).lower())

    def _bulk(self, on):
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if on and it.isHidden():
                continue
            it.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.tree.blockSignals(False)
        self._update()

    def _ticked(self):
        out = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.checkState(0) == Qt.CheckState.Checked:
                out.append(it.data(0, Qt.ItemDataRole.UserRole))
        return out

    def _update(self, *_):
        t = self._ticked()
        self.summary.setText(f"Ticked: {plural(len(t), 'file')}, {C.fmt_size(sum(s for _, s in t))}")

    def _done(self):
        self.cat.chosen = {p for p, _ in self._ticked()}
        self.accept()


class ReviewDialog(QDialog):
    """Exactly which categories will be affected."""

    def __init__(self, plan, recycle, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Review before cleaning")
        self.resize(720, 460)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>These categories will be affected.</b> Nothing else will be touched."))
        table = QTableWidget(len(plan), 4)
        table.setHorizontalHeaderLabels(["Category", "What will happen", "Files", "Size"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        for r, line in enumerate(plan):
            vals = [line.cat.name, C.action_text(line.cat, recycle), str(line.files), C.fmt_size(line.size)]
            for c, v in enumerate(vals):
                table.setItem(r, c, QTableWidgetItem(v))
        lay.addWidget(table, 1)
        total_files = sum(p.files for p in plan)
        total_size = sum(p.size for p in plan)
        lay.addWidget(QLabel(f"Total: {plural(total_files, 'file')}, about {C.fmt_size(total_size)}"))
        if any(p.cat.group in (C.G_PERSONAL, C.G_VIDEO) for p in plan):
            warn = QLabel("⚠ This includes personal files that you selected yourself.")
            warn.setStyleSheet("color:#b71c1c;font-weight:600;")
            lay.addWidget(warn)
        self.chk = QCheckBox("I have read this list and it is what I want")
        lay.addWidget(self.chk)
        row = QHBoxLayout()
        row.addStretch(1)
        b_cancel = QPushButton("Cancel")
        b_cancel.setDefault(True)
        b_cancel.clicked.connect(self.reject)
        self.b_go = QPushButton("Continue to final confirmation")
        self.b_go.setEnabled(False)
        self.b_go.clicked.connect(self.accept)
        self.chk.toggled.connect(self.b_go.setEnabled)
        row.addWidget(b_cancel)
        row.addWidget(self.b_go)
        lay.addLayout(row)


class ProgressDialog(QDialog):
    def __init__(self, cats, guard, recycle, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cleaning…")
        self.setMinimumWidth(520)
        self.summary = None
        lay = QVBoxLayout(self)
        self.label = QLabel("Starting…")
        self.label.setWordWrap(True)
        self.bar = QProgressBar()
        self.cancel_btn = QPushButton("Stop")
        self.cancel_btn.clicked.connect(self._stop)
        for w in (self.label, self.bar, self.cancel_btn):
            lay.addWidget(w)
        self.worker = CleanWorker(cats, guard, recycle)
        self.worker.progress.connect(self._progress)
        self.worker.finished_ok.connect(self._finished)

    def run(self):
        self.worker.start()
        self.exec()
        self.worker.wait()
        return self.summary

    def _progress(self, msg, done, total):
        self.bar.setMaximum(max(total, 1))
        self.bar.setValue(min(done, max(total, 1)))
        self.label.setText(msg[:120])

    def _finished(self, summary):
        self.summary = summary
        self.accept()

    def _stop(self):
        self.worker.cancel.set()
        self.label.setText("Stopping after the current file…")
        self.cancel_btn.setEnabled(False)

    def reject(self):  # Esc / window close = stop, never leave a half-closed worker
        self._stop()


# ------------------------------------------------------------------ page
class CleanerPage(QWidget):
    def __init__(self, settings, guard, desk_info, open_manage, parent=None):
        super().__init__(parent)
        self.settings, self.guard, self.desk_info, self.open_manage = settings, guard, desk_info, open_manage
        self.mode = "quick"
        self.cats: list = []
        self.items: dict = {}
        self.extra_folders: list = []
        self._updating = False
        self.scan_worker = None

        lay = QVBoxLayout(self)
        title = QLabel("PC Cleaner")
        title.setStyleSheet("font-size:20px;font-weight:600;")
        lay.addWidget(title)
        row = QHBoxLayout()
        self.mode_btns = {}
        for key, label in (("quick", "Quick Clean"), ("full", "Full Clean"), ("wipe", "Complete PC Wipe")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setMinimumHeight(36)
            b.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            self.mode_btns[key] = b
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self._build_scan_page()
        self._build_report_page()
        self._build_wipe_page()
        self.set_mode("quick")

    # --------------------------------------------------------------- pages
    def _build_scan_page(self):
        p = QWidget()
        v = QVBoxLayout(p)
        self.mode_label = QLabel()
        self.mode_label.setWordWrap(True)
        self.mode_label.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.mode_label)
        self.folder_box = QWidget()
        fb = QHBoxLayout(self.folder_box)
        fb.setContentsMargins(0, 0, 0, 0)
        b_add = QPushButton("Add a folder to scan…")
        b_add.clicked.connect(self.add_folder)
        b_clr = QPushButton("Clear folders")
        b_clr.clicked.connect(self.clear_folders)
        self.folder_label = QLabel("No extra folders.")
        self.folder_label.setWordWrap(True)
        fb.addWidget(b_add)
        fb.addWidget(b_clr)
        fb.addWidget(self.folder_label, 1)
        v.addWidget(self.folder_box)
        self.btn_scan = QPushButton("Scan my PC")
        self.btn_scan.setMinimumHeight(42)
        self.btn_scan.setStyleSheet("QPushButton{background:#1565c0;color:white;font-weight:600;border-radius:5px;}"
                                    "QPushButton:disabled{background:#9db7d5;}")
        self.btn_scan.clicked.connect(self.start_scan)
        v.addWidget(self.btn_scan)
        self.scan_bar = QProgressBar()
        self.scan_bar.setRange(0, 0)
        self.scan_bar.hide()
        self.scan_status = QLabel("")
        self.btn_scan_cancel = QPushButton("Cancel scan")
        self.btn_scan_cancel.hide()
        self.btn_scan_cancel.clicked.connect(self.cancel_scan)
        for w in (self.scan_bar, self.scan_status, self.btn_scan_cancel):
            v.addWidget(w)
        v.addStretch(1)
        self.stack.addWidget(p)

    def _build_report_page(self):
        p = QWidget()
        v = QVBoxLayout(p)
        tb = QHBoxLayout()
        self.b_select = QPushButton("Select")
        self.b_deselect = QPushButton("Deselect")
        self.b_safe = QPushButton("Select all safe items")
        self.b_keep = QPushButton("Keep all personal files")
        self.b_vid = QPushButton("Protect videos")
        self.b_vid.setCheckable(True)
        self.b_vid.setChecked(True)
        self.b_desk = QPushButton("Protect MY DESK data")
        self.b_desk.setCheckable(True)
        self.b_desk.setChecked(True)
        self.b_select.clicked.connect(self.select_current)
        self.b_deselect.clicked.connect(self.deselect_current)
        self.b_safe.clicked.connect(self.select_safe)
        self.b_keep.clicked.connect(self.keep_personal)
        self.b_vid.toggled.connect(self.toggle_videos)
        self.b_desk.toggled.connect(self.toggle_desk)
        for b in (self.b_select, self.b_deselect, self.b_safe, self.b_keep, self.b_vid, self.b_desk):
            tb.addWidget(b)
        tb.addStretch(1)
        v.addLayout(tb)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Category", "Size", "Files", "Used for", "If deleted", "Recommended action", "Your choice"])
        for i, w in enumerate((290, 85, 65, 260, 260, 220, 150)):
            self.tree.setColumnWidth(i, w)
        self.tree.setUniformRowHeights(True)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.currentItemChanged.connect(self._show_detail)
        self.tree.itemDoubleClicked.connect(lambda *_: self.select_current())
        v.addWidget(self.tree, 1)
        self.detail = QLabel("Click a category to see what it is, what happens if you delete it, and what we recommend.")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setStyleSheet("background:#fff;border:1px solid #ccc;padding:8px;")
        self.detail.setMinimumHeight(90)
        v.addWidget(self.detail)
        bottom = QHBoxLayout()
        b_back = QPushButton("← Back")
        b_back.clicked.connect(self.back_to_scan)
        self.summary_label = QLabel("")
        self.b_review = QPushButton("Review && Clean…")
        self.b_review.setMinimumHeight(38)
        self.b_review.setStyleSheet("QPushButton{background:#c62828;color:white;font-weight:600;border-radius:5px;padding:0 14px;}"
                                    "QPushButton:disabled{background:#c9a0a0;}")
        self.b_review.clicked.connect(self.review_and_clean)
        bottom.addWidget(b_back)
        bottom.addWidget(self.summary_label, 1)
        bottom.addWidget(self.b_review)
        v.addLayout(bottom)
        self.stack.addWidget(p)

    def _build_wipe_page(self):
        p = QWidget()
        v = QVBoxLayout(p)
        info = QTextBrowser()
        info.setOpenExternalLinks(False)
        info.setHtml(
            "<h3>Complete PC Wipe – done by Windows, not by MY DESK</h3>"
            "<p>MY DESK does <b>not</b> wipe drives and contains no hidden or silent wipe code. For a complete wipe "
            "(for example before selling or giving away this PC) use Windows' own <b>Reset this PC</b>. Windows shows "
            "its own screens and asks you to confirm.</p>"
            "<p><b>What you can choose in Windows:</b></p><ul>"
            "<li><b>Keep my files</b> – reinstalls Windows, removes apps and settings, keeps your personal files.</li>"
            "<li><b>Remove everything</b> – reinstalls Windows and removes all files, apps and settings.</li>"
            "<li><b>Cloud download</b> or <b>Local reinstall</b> – cloud needs internet; local does not.</li>"
            "<li><b>Clean data</b> (under 'Change settings' when you choose Remove everything) – takes longer but "
            "makes your old files much harder to recover. Recommended if the PC leaves your hands.</li></ul>"
            "<p><b>Before you start:</b> back up everything you want to keep to an external drive, make sure you have "
            "your Microsoft account details and any BitLocker recovery key, sign out of accounts and licensed apps, "
            "and keep the charger plugged in. On an SSD this usually takes 30–90 minutes.</p>"
            "<p>The button below only opens <i>Settings &gt; System &gt; Recovery</i>. Nothing is erased until you "
            "start the reset there and confirm.</p>")
        v.addWidget(info, 1)
        self.wipe_checks = []
        for text in ("I have backed up everything I want to keep",
                     "I have my Microsoft account details / BitLocker recovery key (if used)",
                     "The charger is plugged in",
                     "I understand that Windows, not MY DESK, will do the reset and that it cannot be undone"):
            c = QCheckBox(text)
            c.toggled.connect(self._wipe_update)
            self.wipe_checks.append(c)
            v.addWidget(c)
        self.btn_wipe = QPushButton("Open Windows 'Reset this PC'…")
        self.btn_wipe.setEnabled(False)
        self.btn_wipe.setMinimumHeight(38)
        self.btn_wipe.clicked.connect(self.open_reset)
        v.addWidget(self.btn_wipe)
        self.stack.addWidget(p)

    def _wipe_update(self, *_):
        self.btn_wipe.setEnabled(all(c.isChecked() for c in self.wipe_checks))

    def open_reset(self):
        r = QMessageBox.question(self, "Open Reset this PC",
                                 "Windows Settings will open on the Recovery page. Nothing is erased until you start "
                                 "the reset there and confirm. Continue?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                 QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Yes and not winutils.open_reset_settings():
            QMessageBox.information(self, "Reset this PC",
                                    "Open Windows Settings > System > Recovery > Reset this PC yourself.")

    # ---------------------------------------------------------------- modes
    def set_mode(self, mode):
        if self.scan_worker is not None and self.scan_worker.isRunning():
            self.mode_btns[self.mode].setChecked(True)
            return
        for k, b in self.mode_btns.items():
            b.setChecked(k == mode)
        if mode == "wipe":
            self.stack.setCurrentIndex(2)
            return
        if mode != self.mode or self.stack.currentIndex() == 2:
            self.cats = []
        self.mode = mode
        self.mode_label.setText(MODE_TEXT[mode])
        self.folder_box.setVisible(mode == "full")
        self.stack.setCurrentIndex(1 if self.cats else 0)

    def back_to_scan(self):
        self.stack.setCurrentIndex(0)

    # ------------------------------------------------------- extra folders
    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder to scan", os.path.expanduser("~"),
                                                  QFileDialog.Option.DontUseNativeDialog | QFileDialog.Option.ShowDirsOnly)
        if not folder:
            return
        folder = os.path.normpath(folder)
        why = self.guard.reason(folder, resolve=True)
        if why or os.path.dirname(folder) == folder:
            QMessageBox.warning(self, "Cannot scan this folder",
                                "This folder is protected or is a whole drive. Choose a normal folder of your own.")
            return
        if folder not in self.extra_folders:
            self.extra_folders.append(folder)
        self.folder_label.setText("Extra folders: " + "; ".join(self.extra_folders))

    def clear_folders(self):
        self.extra_folders = []
        self.folder_label.setText("No extra folders.")

    # ----------------------------------------------------------------- scan
    def start_scan(self):
        self.cats = C.default_categories(self.mode, extra_folders=list(self.extra_folders),
                                         min_age_hours=self.settings.value.min_age_hours)
        n_books, size = self.desk_info()
        for c in self.cats:
            if c.id == "desk":
                c.count, c.size, c.scanned = n_books, size, True
        self.btn_scan.setEnabled(False)
        for b in self.mode_btns.values():
            b.setEnabled(False)
        self.scan_bar.show()
        self.btn_scan_cancel.show()
        self.scan_worker = ScanWorker(self.cats, self.guard)
        self.scan_worker.progress.connect(self.scan_status.setText)
        self.scan_worker.finished.connect(self._scan_done)
        self.scan_worker.start()

    def cancel_scan(self):
        if self.scan_worker:
            self.scan_worker.cancel.set()
            self.scan_status.setText("Cancelling…")

    def _scan_done(self):
        cancelled = self.scan_worker.cancel.is_set()
        self.scan_bar.hide()
        self.btn_scan_cancel.hide()
        self.btn_scan.setEnabled(True)
        for b in self.mode_btns.values():
            b.setEnabled(True)
        self.scan_status.setText("")
        if cancelled:
            self.cats = []
            return
        self.b_vid.blockSignals(True)
        self.b_vid.setChecked(True)
        self.b_vid.blockSignals(False)
        self.populate()
        self.stack.setCurrentIndex(1)

    # --------------------------------------------------------------- report
    def populate(self):
        self._updating = True
        self.tree.clear()
        self.items = {}
        bold = QFont()
        bold.setBold(True)
        for group in C.GROUP_ORDER:
            members = [c for c in self.cats if c.group == group]
            if not members:
                continue
            top = QTreeWidgetItem([f"{C.GROUP_TITLES[group]}  ({len(members)})"])
            top.setFlags(Qt.ItemFlag.ItemIsEnabled)
            top.setFont(0, bold)
            for col in range(7):
                top.setBackground(col, QBrush(QColor(GROUP_COLORS[group])))
                top.setForeground(col, QBrush(QColor("#202020")))
            self.tree.addTopLevelItem(top)
            top.setFirstColumnSpanned(True)
            for cat in members:
                it = QTreeWidgetItem()
                it.setData(0, Qt.ItemDataRole.UserRole, cat.id)
                top.addChild(it)
                self.items[cat.id] = it
                self._fill_row(cat)
            top.setExpanded(True)
        self._updating = False
        self.update_summary()

    def _checkable(self, cat):
        return cat.mode in ("whole", "recycle") and cat.can_delete

    def _fill_row(self, cat):
        it = self.items[cat.id]
        size = ("≥ " if cat.approx else "") + C.fmt_size(cat.size)
        count = f"{'≥ ' if cat.approx else ''}{cat.count:,}"
        if cat.mode == "recycle":
            size, count = C.fmt_size(cat.size), f"{cat.count:,}"
        if cat.id == "desk":
            count = f"{cat.count:,} workbook{'' if cat.count == 1 else 's'}"
        name = cat.name + (f"   (skipped {cat.skipped} protected/recent)" if cat.skipped else "")
        if cat.error:
            name += "   (could not be read fully)"
        vals = [name, size, count, cat.used_for, cat.if_deleted, cat.recommendation, self._choice_text(cat)]
        for i, v in enumerate(vals):
            it.setText(i, v)
            if i >= 3:
                it.setToolTip(i, v)
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if self._checkable(cat):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
            it.setCheckState(0, Qt.CheckState.Checked if cat.selected else Qt.CheckState.Unchecked)
        it.setFlags(flags)
        grey = not cat.can_delete
        for i in range(7):
            it.setForeground(i, QBrush(QColor("#777777" if grey else "#202020")))

    def _choice_text(self, cat):
        if cat.mode == "view" or (cat.mode == "pick" and cat.locked):
            return "Protected"
        if cat.mode == "pick":
            n, s = cat.chosen_count_size()
            return f"{n} file(s), {C.fmt_size(s)}" if n else "Nothing selected"
        return "Selected" if cat.selected else ""

    def _cat(self, item):
        cid = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        return next((c for c in self.cats if c.id == cid), None)

    def _refresh(self, cat):
        self._updating = True
        self._fill_row(cat)
        self._updating = False
        self.update_summary()

    def _on_item_changed(self, item, col):
        if self._updating or col != 0:
            return
        cat = self._cat(item)
        if cat and self._checkable(cat):
            cat.selected = item.checkState(0) == Qt.CheckState.Checked
            self._refresh(cat)

    def _show_detail(self, item, _prev):
        cat = self._cat(item)
        if not cat:
            return
        where = "; ".join(cat.roots[:3]) if cat.roots else "(managed by MY DESK / Windows)"
        self.detail.setText(
            f"<b>{cat.name}</b><br><b>Used for:</b> {cat.used_for}<br><b>If deleted:</b> {cat.if_deleted}<br>"
            f"<b>Recommended:</b> {cat.recommendation}<br><span style='color:#666'>Location: {where}</span>")

    def update_summary(self):
        plan = C.build_plan(self.cats)
        files = sum(p.files for p in plan)
        size = sum(p.size for p in plan)
        if plan:
            self.summary_label.setText(f"  Selected: {plural(len(plan), 'category')}, {plural(files, 'file')}, "
                                       f"{C.fmt_size(size)}.  Nothing is deleted until you confirm.")
        else:
            self.summary_label.setText("  Nothing selected. Nothing will be deleted.")
        self.b_review.setEnabled(bool(plan))

    # -------------------------------------------------------------- buttons
    def select_current(self):
        cat = self._cat(self.tree.currentItem())
        if not cat:
            QMessageBox.information(self, "Select", "Click a category first.")
            return
        if not cat.can_delete:
            msg = ("Videos are protected. Click 'Protect videos' to turn the protection off first."
                   if cat.mode == "pick" else "This category is protected and cannot be deleted by MY DESK.")
            if cat.id == "desk":
                msg = "MY DESK workbooks can only be deleted in 'Manage Files', never by the cleaner."
            QMessageBox.information(self, "Protected", msg)
            return
        if cat.mode == "pick":
            if not cat.entries:
                QMessageBox.information(self, "Review files", "No files were found in this category.")
                return
            if FilePickDialog(cat, self).exec():
                self._refresh(cat)
        else:
            cat.selected = True
            self._refresh(cat)

    def deselect_current(self):
        cat = self._cat(self.tree.currentItem())
        if cat:
            cat.selected = False
            cat.chosen = set()
            self._refresh(cat)

    def select_safe(self):
        for c in self.cats:
            if c.group == C.G_SAFE and c.mode == "whole":
                c.selected = True
                self._refresh(c)

    def keep_personal(self):
        for c in self.cats:
            if c.group in (C.G_PERSONAL, C.G_VIDEO, C.G_DESK):
                c.selected = False
                c.chosen = set()
                if c.group == C.G_VIDEO:
                    c.locked = True
                self._refresh(c)
        self.b_vid.blockSignals(True)
        self.b_vid.setChecked(True)
        self.b_vid.blockSignals(False)

    def toggle_videos(self, on):
        for c in self.cats:
            if c.group == C.G_VIDEO:
                c.locked = on
                if on:
                    c.chosen = set()
                self._refresh(c)
        if not on:
            QMessageBox.information(self, "Videos unprotected",
                                    "You can now review videos and tick individual files. Nothing is deleted "
                                    "unless you tick it and confirm.")

    def toggle_desk(self, on):
        if on:
            return
        r = QMessageBox.question(self, "MY DESK workbooks",
                                 "For safety the cleaner can never delete MY DESK workbooks. To delete workbooks, "
                                 "use the 'Manage Files' page.\n\nOpen Manage Files now?",
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                 QMessageBox.StandardButton.No)
        self.b_desk.blockSignals(True)
        self.b_desk.setChecked(True)
        self.b_desk.blockSignals(False)
        if r == QMessageBox.StandardButton.Yes:
            self.open_manage()

    # ----------------------------------------------------------- cleaning
    def review_and_clean(self):
        plan = C.build_plan(self.cats)
        if not plan:
            return
        recycle = self.settings.value.recycle_personal
        for p in plan:
            p.action = C.action_text(p.cat, recycle)
        if not ReviewDialog(plan, recycle, self).exec():
            return
        # browsers: only ever closed with permission, never force-killed
        exes = {p.cat.browser for p in plan if p.cat.browser}
        running = winutils.running_processes(exes)
        if running:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle("Browsers are open")
            box.setText("These browsers are running: " + ", ".join(sorted(running)) +
                        "\n\nTheir cache can only be cleaned when they are closed. May MY DESK ask them to close? "
                        "Save anything you are doing in the browser first (open tabs can be restored when you reopen it).")
            close = box.addButton("Ask browsers to close", QMessageBox.ButtonRole.AcceptRole)
            skip = box.addButton("Skip browser caches", QMessageBox.ButtonRole.DestructiveRole)
            cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel)
            box.exec()
            clicked = box.clickedButton()
            if clicked is cancel:
                return
            if clicked is close:
                left = winutils.close_processes_gracefully(running)
                if left:
                    QMessageBox.information(self, "Still open",
                                            "Still running: " + ", ".join(sorted(left)) +
                                            "\nTheir cache files in use will be skipped.")
            else:
                for p in plan:
                    if p.cat.browser and p.cat.browser.lower() in running:
                        p.cat.selected = False
                plan = C.build_plan(self.cats)
                self.update_summary()
                if not plan:
                    return
        # final confirmation
        lines = "\n".join(f"• {p.cat.name}: {plural(p.files, 'file')}, {C.fmt_size(p.size)}" for p in plan)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Final confirmation")
        box.setText("Start cleaning now?\n\n" + lines + "\n\nDeleted junk cannot be restored."
                    + ("\nPersonal files you selected go to the Recycle Bin." if recycle and any(
                        p.cat.mode == "pick" for p in plan) else ""))
        go = box.addButton("Clean now", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        summary = ProgressDialog([p.cat for p in plan], self.guard, recycle, self).run()
        self._show_summary(summary)
        self.cats = []
        self.items = {}
        self.stack.setCurrentIndex(0)

    def _show_summary(self, s: C.CleanSummary):
        if s is None:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("Cleaning summary")
        text = ("Cleaning was stopped. Some files were already removed.\n\n" if s.cancelled else "Cleaning finished.\n\n")
        text += (f"Files removed: {s.deleted:,}\nSpace freed: {C.fmt_size(s.freed)}\n"
                 f"Skipped because in use / locked: {s.in_use:,}\nSkipped because protected / changed: {s.skipped_protected:,}")
        if s.errors:
            text += f"\nProblems: {len(s.errors)} (see details)"
        box.setText(text)
        detail = []
        for cid, (files, freed) in s.per_category.items():
            detail.append(f"{cid}: {files} file(s), {C.fmt_size(freed)}")
        detail.extend(s.errors[:50])
        if detail:
            box.setDetailedText("\n".join(detail))
        box.exec()
