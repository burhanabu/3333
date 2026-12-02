"""MY DESK entry point."""
import sys
import traceback


def main() -> int:
    from PySide6.QtGui import QColor, QFont, QPalette
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

    app = QApplication(sys.argv)
    app.setApplicationName("MY DESK")
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    pal = QPalette()
    for role, colour in ((QPalette.ColorRole.Window, "#f3f4f6"), (QPalette.ColorRole.WindowText, "#111827"),
                         (QPalette.ColorRole.Base, "#ffffff"), (QPalette.ColorRole.AlternateBase, "#f9fafb"),
                         (QPalette.ColorRole.Text, "#111827"), (QPalette.ColorRole.Button, "#e5e7eb"),
                         (QPalette.ColorRole.ButtonText, "#111827"), (QPalette.ColorRole.Highlight, "#2563eb"),
                         (QPalette.ColorRole.HighlightedText, "#ffffff")):
        pal.setColor(role, QColor(colour))
    app.setPalette(pal)

    def excepthook(exc_type, exc, tb):  # nothing is written to disk: no logs, no history
        try:
            QMessageBox.critical(None, "MY DESK", f"{exc_type.__name__}: {exc}")
        except Exception:
            traceback.print_exception(exc_type, exc, tb)

    sys.excepthook = excepthook

    from mydesk import paths
    from mydesk.security import Crypto, KeyUnavailableError, PinManager
    from mydesk.settings import SettingsStore
    from mydesk.store import StoreError, WorkbookStore
    from mydesk.ui_pin import PinDialog

    try:
        data_dir = paths.data_dir()
        pins = PinManager(data_dir)
    except OSError as exc:
        QMessageBox.critical(None, "MY DESK", f"Cannot use the data folder: {exc}")
        return 1

    if PinDialog(pins).exec() != QDialog.DialogCode.Accepted:
        return 0
    try:
        store = WorkbookStore(data_dir, Crypto(data_dir))
        settings = SettingsStore(data_dir)
        from mydesk.app import MainWindow
        win = MainWindow(store, pins, settings, data_dir)
    except (KeyUnavailableError, StoreError, OSError) as exc:
        QMessageBox.critical(None, "MY DESK", str(exc))
        return 1
    win.show()
    code = app.exec()
    store.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
