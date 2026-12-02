"""Where MY DESK keeps its data: ONE private folder."""
from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    """%LOCALAPPDATA%\\MyDesk (override for testing with the MYDESK_DATA environment variable)."""
    override = os.environ.get("MYDESK_DATA")
    if override:
        base = Path(override)
    else:
        root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
        base = Path(root) / "MyDesk"
    base.mkdir(parents=True, exist_ok=True)
    return base
