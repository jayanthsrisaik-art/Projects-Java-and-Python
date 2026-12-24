"""Run configuration loaded from JSON and validated up front."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .timeparse import parse_ts

UNKNOWN_POLICIES = ("exclude", "down")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ServiceConfig:
    name: str
    regions: tuple[str, ...]
    quorum: int
    target: float


@dataclass(frozen=True)
class Config:
    start: int
    end: int
    stale_after_s: int
    min_down_s: int
    incident_merge_s: int
    unknown_policy: str
    services: dict[str, ServiceConfig] = field(default_factory=dict)

    @staticmethod
    def from_dict(d: dict) -> "Config":
        try:
            start = parse_ts(d["window"]["start"])
            end = parse_ts(d["window"]["end"])
        except KeyError as exc:
            raise ConfigError(f"missing config key {exc}") from exc
        if end <= start:
            raise ConfigError("window.end must be after window.start")
        stale = int(d.get("stale_after_s", 150))
        min_down = int(d.get("min_down_s", 90))
        merge = int(d.get("incident_merge_s", 300))
        policy = d.get("unknown_policy", "exclude")
        if stale <= 0:
            raise ConfigError("stale_after_s must be positive")
        if min_down < 0 or merge < 0:
            raise ConfigError("min_down_s and incident_merge_s must be >= 0")
        if policy not in UNKNOWN_POLICIES:
            raise ConfigError(f"unknown_policy must be one of {UNKNOWN_POLICIES}")
        services: dict[str, ServiceConfig] = {}
        for name, s in (d.get("services") or {}).items():
            regions = tuple(s.get("regions") or ())
            if not regions or len(set(regions)) != len(regions):
                raise ConfigError(f"service {name}: regions must be non-empty and unique")
            quorum = int(s.get("quorum", len(regions) // 2 + 1))
            if not 1 <= quorum <= len(regions):
                raise ConfigError(f"service {name}: quorum must be in 1..{len(regions)}")
            target = float(s.get("target", 0.999))
            if not 0.0 < target < 1.0:
                raise ConfigError(f"service {name}: target must be in (0, 1)")
            services[name] = ServiceConfig(name, regions, quorum, target)
        if not services:
            raise ConfigError("at least one service must be configured")
        return Config(start, end, stale, min_down, merge, policy, services)

    @staticmethod
    def load(path: str | Path) -> "Config":
        return Config.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
