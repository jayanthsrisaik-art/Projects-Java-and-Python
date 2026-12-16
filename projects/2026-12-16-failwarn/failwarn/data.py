"""Load, validate and save the four observable tables."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

SENSORS = ["temperature", "vibration", "pressure", "load"]
SCHEMA = {
    "machines.csv": ["machine_id", "model", "install_date"],
    "telemetry.csv": ["machine_id", "date", *SENSORS],
    "failures.csv": ["machine_id", "date"],
    "maintenance.csv": ["machine_id", "date", "kind"],
}


class DataError(ValueError):
    pass


@dataclass
class Tables:
    machines: pd.DataFrame
    telemetry: pd.DataFrame
    failures: pd.DataFrame
    maintenance: pd.DataFrame


def save(tables, out_dir: str | Path) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, cols in SCHEMA.items():
        frame = getattr(tables, name.removesuffix(".csv"))[cols].copy()
        for c in ("date", "install_date"):
            if c in frame:
                frame[c] = pd.to_datetime(frame[c]).dt.strftime("%Y-%m-%d")
        frame.to_csv(out / name, index=False)


def load(data_dir: str | Path) -> Tables:
    root = Path(data_dir)
    frames = {}
    for name, cols in SCHEMA.items():
        path = root / name
        if not path.exists():
            raise DataError(f"missing {path}")
        df = pd.read_csv(path)
        missing = [c for c in cols if c not in df.columns]
        if missing:
            raise DataError(f"{name}: missing columns {missing}")
        for c in ("date", "install_date"):
            if c in df:
                df[c] = pd.to_datetime(df[c], format="%Y-%m-%d", errors="raise")
        frames[name.removesuffix(".csv")] = df[cols]
    tables = Tables(**frames)
    validate(tables)
    return tables


def validate(t: Tables) -> None:
    tel = t.telemetry
    if tel.duplicated(["machine_id", "date"]).any():
        dup = tel[tel.duplicated(["machine_id", "date"], keep=False)].head(3)
        raise DataError(f"duplicate telemetry rows, e.g.\n{dup}")
    known = set(t.machines["machine_id"])
    for name in ("telemetry", "failures", "maintenance"):
        unknown = set(getattr(t, name)["machine_id"]) - known
        if unknown:
            raise DataError(f"{name}: unknown machine ids {sorted(unknown)[:5]}")
    if t.failures.duplicated(["machine_id", "date"]).any():
        raise DataError("duplicate failure records")
    clash = t.failures.merge(tel[["machine_id", "date"]], on=["machine_id", "date"])
    if len(clash):
        raise DataError(
            "telemetry exists on a failure day; failures must be logged on the first "
            f"offline day (e.g. {clash.iloc[0].to_dict()})"
        )
