"""Configuration loading. Secrets come from the environment, never the file."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class EnvConfig:
    name: str                 # "blue" / "green"
    job_name: str
    job_id: int | None = None
    definition: dict = field(default_factory=dict)  # Jobs API settings payload


@dataclass
class Config:
    blue: EnvConfig
    green: EnvConfig
    host: str = ""
    token: str = ""
    quality_checks: list[str] = field(default_factory=list)

    def env(self, name: str) -> EnvConfig:
        if name == "blue":
            return self.blue
        if name == "green":
            return self.green
        raise ValueError(f"unknown environment: {name!r} (expected blue|green)")

    @staticmethod
    def other(name: str) -> str:
        return "green" if name == "blue" else "blue"


def _env(raw: dict, name: str) -> EnvConfig:
    if "job_name" not in raw:
        raise ValueError(f"config: {name}.job_name is required")
    return EnvConfig(name=name, job_name=raw["job_name"],
                     job_id=raw.get("job_id"),
                     definition=raw.get("definition", {}))


def load_config(path: str | Path) -> Config:
    path = Path(path)
    text = path.read_text()
    if path.suffix in (".yaml", ".yml"):
        try:
            import yaml  # optional dependency
        except ImportError as exc:
            raise RuntimeError(
                "YAML config needs PyYAML (pip install pyyaml) "
                "or use a .json config") from exc
        raw = yaml.safe_load(text)
    else:
        raw = json.loads(text)
    return Config(
        blue=_env(raw["blue"], "blue"),
        green=_env(raw["green"], "green"),
        host=os.environ.get("DATABRICKS_HOST", raw.get("host", "")),
        token=os.environ.get("DATABRICKS_TOKEN", ""),
        quality_checks=raw.get("quality_checks", []),
    )
