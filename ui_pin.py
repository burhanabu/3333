"""PIN screen: create a PIN on first run, ask for it afterwards."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QPushButton, QVBoxLayout

from .security import PinManager

MAX_ATTEMPTS = 5
MIN_LEN = 4


class PinDialog(QDialog):
    def __init__(self, pins: PinManager):
        super().__init__()
        self.pins = pins
        self.creating = not pins.is_set()
        self.fails = 0
        self.setWindowTitle("MY DESK")
        self.setMinimumWidth(340)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        lay = QVBoxLayout(self)
        title = QLabel("MY DESK")
        title.setStyleSheet("font-size:22px;font-weight:700;")
        self.info = QLabel("Create a PIN to protect MY DESK (at least 4 characters).\n"
                           "There is no way to recover a forgotten PIN, so remember it." if self.creating
                           else "Enter your PIN")
        self.info.setWordWrap(True)
        self.pin = QLineEdit()
        self.pin.setEchoMode(QLineEdit.EchoMode.Password)
        self.pin.setPlaceholderText("PIN")
        self.pin2 = QLineEdit()
        self.pin2.setEchoMode(QLineEdit.EchoMode.Password)
        self.pin2.setPlaceholderText("Type the PIN again")
        self.msg = QLabel("")
        self.msg.setStyleSheet("color:#b71c1c;")
        self.ok = QPushButton("Create PIN" if self.creating else "Open")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self._submit)
        for w in (title, self.info, self.pin):
            lay.addWidget(w)
        if self.creating:
            lay.addWidget(self.pin2)
        lay.addWidget(self.msg)
        lay.addWidget(self.ok)

    def _submit(self):
        text = self.pin.text()
        if self.creating:
            if len(text) < MIN_LEN:
                self.msg.setText(f"The PIN must have at least {MIN_LEN} characters.")
            elif text != self.pin2.text():
                self.msg.setText("The two PINs do not match.")
            else:
                try:
                    self.pins.set_pin(text)
                except OSError as exc:
                    self.msg.setText(f"Could not save the PIN: {exc}")
                    return
                self.accept()
            return
        if self.pins.verify(text):
            self.accept()
            return
        self.fails += 1
        self.pin.clear()
        if self.fails >= MAX_ATTEMPTS:
            self.reject()
        else:
            self.msg.setText(f"Wrong PIN ({MAX_ATTEMPTS - self.fails} attempts left).")
