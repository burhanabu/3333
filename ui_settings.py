"""Settings page."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from . import winutils
from .security import PinManager
from .settings import SettingsStore


class SettingsPage(QWidget):
    def __init__(self, settings: SettingsStore, pins: PinManager, data_dir: Path, quit_app, parent=None):
        super().__init__(parent)
        self.settings, self.pins, self.data_dir, self.quit_app = settings, pins, data_dir, quit_app
        lay = QVBoxLayout(self)
        title = QLabel("Settings")
        title.setStyleSheet("font-size:20px;font-weight:600;")
        lay.addWidget(title)

        self.chk_recycle = QCheckBox("Move personal files and videos to the Recycle Bin instead of deleting them permanently (recommended)")
        self.chk_recycle.setChecked(settings.value.recycle_personal)
        self.chk_recycle.toggled.connect(self._changed)
        lay.addWidget(self.chk_recycle)

        row = QHBoxLayout()
        row.addWidget(QLabel("Never clean temporary files newer than (hours):"))
        self.age = QSpinBox()
        self.age.setRange(1, 24 * 30)
        self.age.setValue(settings.value.min_age_hours)
        self.age.valueChanged.connect(self._changed)
        row.addWidget(self.age)
        row.addStretch(1)
        lay.addLayout(row)

        btn_pin = QPushButton("Change PIN…")
        btn_pin.clicked.connect(self.change_pin)
        lay.addWidget(btn_pin)

        lay.addSpacing(10)
        privacy = QLabel(f"All data stays on this PC in:\n{data_dir}\n"
                         "MY DESK never connects to the internet, keeps no list of recent files and does not reopen "
                         "your last workbook.")
        privacy.setWordWrap(True)
        lay.addWidget(privacy)

        lay.addSpacing(10)
        self.btn_un = QPushButton("Uninstall MY DESK…")
        self.btn_un.clicked.connect(self.uninstall)
        lay.addWidget(self.btn_un)
        lay.addStretch(1)

    def _changed(self, *_):
        self.settings.value.recycle_personal = self.chk_recycle.isChecked()
        self.settings.value.min_age_hours = self.age.value()
        self.settings.save()

    def change_pin(self):
        cur, ok = QInputDialog.getText(self, "Change PIN", "Current PIN:", QLineEdit.EchoMode.Password)
        if not ok:
            return
        if not self.pins.verify(cur):
            QMessageBox.warning(self, "Change PIN", "The current PIN is not correct.")
            return
        new, ok = QInputDialog.getText(self, "Change PIN", "New PIN (at least 4 characters):", QLineEdit.EchoMode.Password)
        if not ok:
            return
        if len(new) < 4:
            QMessageBox.warning(self, "Change PIN", "The PIN must have at least 4 characters.")
            return
        again, ok = QInputDialog.getText(self, "Change PIN", "Type the new PIN again:", QLineEdit.EchoMode.Password)
        if not ok:
            return
        if again != new:
            QMessageBox.warning(self, "Change PIN", "The two PINs do not match. The PIN was not changed.")
            return
        try:
            self.pins.set_pin(new)
            QMessageBox.information(self, "Change PIN", "The PIN was changed.")
        except OSError as exc:
            QMessageBox.warning(self, "Change PIN", f"Could not save the new PIN: {exc}")

    def uninstall(self):
        """Never silent: asks first, then starts the normal Windows uninstaller (its own screens)."""
        r = QMessageBox.question(
            self, "Uninstall MY DESK",
            "Do you want to uninstall MY DESK?\n\nThe normal uninstaller will open and ask you again. "
            "It will also ask whether your workbooks and settings should be kept or deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if r != QMessageBox.StandardButton.Yes:
            return
        unins = Path(sys.executable).parent / "unins000.exe"
        if getattr(sys, "frozen", False) and unins.is_file():
            try:
                subprocess.Popen([str(unins)])  # noqa: S603 - the installer's own uninstaller
            except OSError as exc:
                QMessageBox.warning(self, "Uninstall", f"Could not start the uninstaller: {exc}")
                return
            self.quit_app()
            return
        if winutils.open_apps_settings():
            QMessageBox.information(self, "Uninstall",
                                    "This copy was not installed with the MY DESK installer. Windows "
                                    "'Installed apps' is opening - uninstall MY DESK from there, or simply "
                                    "delete the MY DESK folder if you use the portable version.")
        else:
            QMessageBox.information(self, "Uninstall",
                                    "Uninstall MY DESK from Windows Settings > Apps > Installed apps, or delete the "
                                    "MY DESK folder if you use the portable version.")
