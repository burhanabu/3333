"""MY DESK main window: navigation rail + pages."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from .cleaner import SafetyGuard
from .security import PinManager
from .settings import SettingsStore
from .store import WorkbookStore
from .ui_cleaner import CleanerPage
from .ui_manage import ManageFilesPage
from .ui_settings import SettingsPage
from .ui_spreadsheet import SpreadsheetPage

NAV_QSS = """
#nav { background:#1f2937; }
#nav QLabel { color:#ffffff; font-size:20px; font-weight:700; padding:14px 14px 10px 14px; }
#nav QPushButton { color:#d1d5db; background:transparent; border:none; text-align:left;
                   padding:12px 18px; font-size:14px; }
#nav QPushButton:hover { background:#374151; color:#ffffff; }
#nav QPushButton:checked { background:#2563eb; color:#ffffff; font-weight:600; }
"""


class MainWindow(QMainWindow):
    PAGES = ("Spreadsheet", "Manage Files", "PC Cleaner", "Settings")

    def __init__(self, store: WorkbookStore, pins: PinManager, settings: SettingsStore, data_dir: Path):
        super().__init__()
        self.setWindowTitle("MY DESK")
        self.resize(1280, 800)           # window size/position are deliberately never saved
        self.store = store

        self.sheet = SpreadsheetPage(store, lambda: self.switch(1))
        self.manage = ManageFilesPage(store)
        self.manage.data_changed.connect(self.sheet.reset_after_manage)
        guard = SafetyGuard(data_dir=data_dir)
        self.cleaner = CleanerPage(settings, guard, lambda: (len(store.books()), store.db_size()),
                                   lambda: self.switch(1))
        self.settings_page = SettingsPage(settings, pins, data_dir, self.close)

        self.stack = QStackedWidget()
        for w in (self.sheet, self.manage, self.cleaner, self.settings_page):
            self.stack.addWidget(w)

        nav = QWidget()
        nav.setObjectName("nav")
        nav.setFixedWidth(200)
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(2)
        nl.addWidget(QLabel("MY DESK"))
        self.group = QButtonGroup(self)
        self.buttons = []
        for i, name in enumerate(self.PAGES):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, i=i: self.switch(i))
            self.group.addButton(b, i)
            self.buttons.append(b)
            nl.addWidget(b)
        nl.addStretch(1)
        nav.setStyleSheet(NAV_QSS)

        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(nav)
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.buttons[0].setChecked(True)
        if store.problems:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Some data could not be read",
                                "These stored items are damaged or were made on another PC and were skipped:\n\n"
                                + "\n".join(store.problems))

    def switch(self, index: int):
        current = self.stack.currentIndex()
        if index == 1 and current != 1 and not self.sheet.prepare_leave():
            self.buttons[current].setChecked(True)
            return
        if index == 1:
            self.manage.refresh()
        self.stack.setCurrentIndex(index)
        self.buttons[index].setChecked(True)

    def closeEvent(self, event):  # noqa: N802
        if not self.sheet.confirm_close():
            event.ignore()
            return
        event.accept()
