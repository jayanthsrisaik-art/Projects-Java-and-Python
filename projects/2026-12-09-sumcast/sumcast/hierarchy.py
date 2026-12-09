"""Two-level hierarchy (total -> region -> store), summing matrix and data loading."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = ("date", "region", "store", "sales")


class DataError(ValueError):
    """Raised when the input sales table is not usable."""


@dataclass(frozen=True)
class Hierarchy:
    """Node order is: total, regions (sorted), stores (sorted by region, then name)."""

    regions: tuple[str, ...]
    stores: tuple[str, ...]
    store_region: tuple[str, ...]  # region of each store, aligned with `stores`

    @classmethod
    def from_pairs(cls, pairs: list[tuple[str, str]]) -> "Hierarchy":
        """Build from (region, store) pairs. A store may belong to exactly one region."""
        seen: dict[str, str] = {}
        for region, store in pairs:
            prev = seen.get(store)
            if prev is not None and prev != region:
                raise DataError(f"store {store!r} appears in regions {prev!r} and {region!r}")
            seen[store] = region
        if not seen:
            raise DataError("no stores found")
        regions = tuple(sorted(set(seen.values())))
        if set(regions) & set(seen):
            raise DataError("a region and a store share a name; node names must be unique")
        if "total" in seen or "total" in regions:
            raise DataError("'total' is reserved for the top node")
        ordered = sorted(seen.items(), key=lambda kv: (kv[1], kv[0]))
        return cls(
            regions=regions,
            stores=tuple(s for s, _ in ordered),
            store_region=tuple(r for _, r in ordered),
        )

    @property
    def n_bottom(self) -> int:
        return len(self.stores)

    @property
    def n_nodes(self) -> int:
        return 1 + len(self.regions) + len(self.stores)

    @property
    def nodes(self) -> list[str]:
        return ["total", *self.regions, *self.stores]

    @property
    def levels(self) -> list[str]:
        return ["total"] + ["region"] * len(self.regions) + ["store"] * len(self.stores)

    @property
    def parents(self) -> list[str | None]:
        return [None] + ["total"] * len(self.regions) + list(self.store_region)

    def summing_matrix(self) -> np.ndarray:
        """S with shape (n_nodes, n_bottom): all_series = S @ bottom_series."""
        s = np.zeros((self.n_nodes, self.n_bottom))
        s[0, :] = 1.0
        for j, region in enumerate(self.store_region):
            s[1 + self.regions.index(region), j] = 1.0
        s[1 + len(self.regions) :, :] = np.eye(self.n_bottom)
        return s

    def aggregate(self, bottom: np.ndarray) -> np.ndarray:
        """bottom: (..., n_bottom) -> (..., n_nodes)."""
        return bottom @ self.summing_matrix().T

    def level_index(self, level: str) -> np.ndarray:
        return np.array([i for i, lv in enumerate(self.levels) if lv == level])


@dataclass
class SalesPanel:
    hierarchy: Hierarchy
    dates: pd.DatetimeIndex
    bottom: np.ndarray  # (n_days, n_bottom)
    filled_zero_rows: int

    @property
    def all_series(self) -> np.ndarray:
        """(n_days, n_nodes) in hierarchy node order."""
        return self.hierarchy.aggregate(self.bottom)


def panel_from_frame(df: pd.DataFrame) -> SalesPanel:
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise DataError(f"missing columns: {missing}")
    df = df.loc[:, list(REQUIRED_COLUMNS)].copy()
    if df.empty:
        raise DataError("input has no rows")
    for col in ("region", "store"):
        if df[col].isna().any() or (df[col].astype(str).str.strip() == "").any():
            raise DataError(f"empty {col} value")
        df[col] = df[col].astype(str).str.strip()
    try:
        df["date"] = pd.to_datetime(df["date"], format="%Y-%m-%d")
    except (ValueError, TypeError) as exc:
        raise DataError(f"dates must be YYYY-MM-DD: {exc}") from None
    df["sales"] = pd.to_numeric(df["sales"], errors="coerce")
    if df["sales"].isna().any():
        raise DataError("sales has missing or non-numeric values")
    if not np.isfinite(df["sales"].to_numpy()).all():
        raise DataError("sales has non-finite values")
    if (df["sales"] < 0).any():
        raise DataError("sales must be non-negative (returns belong in a separate series)")
    dup = df.duplicated(subset=["date", "store"])
    if dup.any():
        row = df[dup].iloc[0]
        raise DataError(f"duplicate row for store {row['store']!r} on {row['date'].date()}")

    pairs = list(df[["region", "store"]].drop_duplicates().itertuples(index=False, name=None))
    hier = Hierarchy.from_pairs(pairs)
    dates = pd.date_range(df["date"].min(), df["date"].max(), freq="D")
    wide = df.pivot(index="date", columns="store", values="sales").reindex(
        index=dates, columns=list(hier.stores)
    )
    filled = int(wide.isna().to_numpy().sum())
    bottom = wide.fillna(0.0).to_numpy(dtype=float)
    return SalesPanel(hierarchy=hier, dates=dates, bottom=bottom, filled_zero_rows=filled)


def load_csv(path: str) -> SalesPanel:
    try:
        df = pd.read_csv(path, dtype={"region": str, "store": str})
    except FileNotFoundError:
        raise DataError(f"file not found: {path}") from None
    return panel_from_frame(df)
