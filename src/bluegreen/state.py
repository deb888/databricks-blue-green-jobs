"""The scheduler pointer: which colour is live. One small JSON state file."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class PointerState:
    active: str = "blue"          # "blue" | "green"
    previous: str | None = None

    @classmethod
    def load(cls, path: str | Path) -> "PointerState":
        path = Path(path)
        if not path.exists():
            return cls()          # blue is live by default
        data = json.loads(path.read_text())
        return cls(active=data["active"], previous=data.get("previous"))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(
            {"active": self.active, "previous": self.previous}, indent=2))

    def point_to(self, env: str) -> None:
        if env != self.active:
            self.previous, self.active = self.active, env
