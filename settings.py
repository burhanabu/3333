"""Small, non-sensitive preferences. Never stores file names, paths or history."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .security import atomic_write


@dataclass
class Settings:
    recycle_personal: bool = True      # personal files / videos go to the Recycle Bin (recoverable)
    min_age_hours: int = 24            # temp files newer than this are never touched


class SettingsStore:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "settings.json"
        self.value = Settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.value.recycle_personal = bool(raw.get("recycle_personal", True))
            self.value.min_age_hours = max(1, min(int(raw.get("min_age_hours", 24)), 24 * 30))
        except (OSError, ValueError, TypeError):
            pass

    def save(self) -> None:
        try:
            atomic_write(self.path, json.dumps(asdict(self.value)).encode("utf-8"))
        except OSError:
            pass
