"""Expected-energy models and daily performance scores.

Three ways to say what a site *should* have produced in each hour:

``prior``  physics only: PVWatts-style model driven by regional irradiance and
           the operator's metadata (tilt / azimuth / ratings, default losses).
``peer``   no weather at all: leave-one-out median specific power of the other
           sites in the same region in the same hour, times this site's DC size.
``ml``     physics prior x a per-site learned correction (gradient boosting on
           sun position, clearness, temperature) fitted only on the commissioning
           window. It absorbs what the metadata gets wrong - recorded azimuth
           errors, permanent horizon shading, site-specific losses.

Each method's daily score is (actual / expected) over hours with telemetry,
divided by that site's median ratio on valid commissioning days, so a healthy
site scores ~1.0 regardless of its absolute loss level.
"""
from __future__ import annotations

import datetime as dt
import warnings
from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from . import solar

METHODS = ("prior", "peer", "ml")
MIN_COVERAGE = 0.6        # share of the day's expected energy that must be observed
MIN_DAY_KWH_PER_KWAC = 0.5  # very dark days give noisy ratios; mark them invalid
DAYLIGHT_FRAC = 0.02      # hours with expected < 2% of AC rating are ignored


@dataclass
class SiteFrame:
    site_id: str
    region: str
    lat: float
    dc_kw: float
    ac_kw: float
    tilt: float
    azimuth: float
    ts: np.ndarray        # str
    date: np.ndarray      # str YYYY-MM-DD
    hour: np.ndarray
    doy: np.ndarray
    ghi: np.ndarray
    t_air: np.ndarray
    actual: np.ndarray    # nan where telemetry is missing


def load_sites(conn) -> list[SiteFrame]:
    frames = []
    for s in conn.execute("SELECT * FROM sites ORDER BY site_id").fetchall():
        rows = conn.execute(
            """SELECT w.ts, w.ghi_wm2, w.t_air_c, t.ac_kwh
               FROM weather w LEFT JOIN telemetry t ON t.site_id = ? AND t.ts = w.ts
               WHERE w.region = ? ORDER BY w.ts""",
            (s["site_id"], s["region"]),
        ).fetchall()
        if not rows:
            continue
        ts = np.array([r[0] for r in rows])
        dates = np.array([t[:10] for t in ts])
        doy = np.array([dt.date.fromisoformat(d).timetuple().tm_yday for d in dates])
        frames.append(SiteFrame(
            s["site_id"], s["region"], s["lat"], s["dc_kw"], s["ac_kw"], s["tilt_deg"], s["azimuth_deg"],
            ts, dates, np.array([int(t[11:13]) for t in ts]), doy,
            np.array([r[1] for r in rows], dtype=float), np.array([r[2] for r in rows], dtype=float),
            np.array([np.nan if r[3] is None else r[3] for r in rows], dtype=float),
        ))
    return frames


def physics_prior(f: SiteFrame):
    elev, az = solar.sun_position(f.doy, f.hour, f.lat)
    p = solar.poa(f.ghi, elev, az, f.doy, f.tilt, f.azimuth)
    prior = solar.ac_power(p, f.t_air, f.dc_kw, f.ac_kw)
    kt = solar.clearness_index(f.ghi, elev, f.doy)
    feats = np.column_stack([elev, az, kt, f.t_air, prior / f.ac_kw])
    return prior, feats


class Corrector:
    """Per-site multiplicative correction of the physics prior."""

    def __init__(self, seed: int = 0):
        self.model = HistGradientBoostingRegressor(
            loss="absolute_error", max_iter=150, learning_rate=0.08, max_leaf_nodes=15,
            min_samples_leaf=40, l2_regularization=1.0, random_state=seed,
        )
        self.fallback = 1.0
        self.fitted = False

    def fit(self, feats, prior, actual, ac_kw) -> "Corrector":
        ok = (~np.isnan(actual)) & (prior > 0.05 * ac_kw) & (actual > 0.02 * prior)
        if ok.sum() < 200:
            if ok.any():
                self.fallback = float(np.median(actual[ok] / prior[ok]))
            return self
        y = np.clip(actual[ok] / prior[ok], 0.0, 1.5)
        self.fallback = float(np.median(y))
        self.model.fit(feats[ok], y)
        self.fitted = True
        return self

    def predict(self, feats, prior, ac_kw):
        corr = np.full(len(prior), self.fallback)
        if self.fitted:
            m = prior > 0.0
            if m.any():
                corr[m] = self.model.predict(feats[m])
        return np.minimum(prior * np.clip(corr, 0.2, 1.5), ac_kw)


def peer_expected(frames: list[SiteFrame]) -> dict[str, np.ndarray]:
    """Leave-one-out regional median specific power x DC size."""
    out = {}
    by_region: dict[str, list[SiteFrame]] = {}
    for f in frames:
        by_region.setdefault(f.region, []).append(f)
    for fs in by_region.values():
        # all frames of a region share the weather timeline
        mat = np.vstack([f.actual / f.dc_kw for f in fs])
        for i, f in enumerate(fs):
            others = np.delete(mat, i, axis=0)
            if len(others) == 0:
                out[f.site_id] = np.full(len(f.ts), np.nan)
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN hours -> NaN
                med = np.nanmedian(others, axis=0)
            out[f.site_id] = np.minimum(med * f.dc_kw, f.ac_kw)
    return out


def compute_expected(conn, train_end: str, seed: int = 0) -> list[SiteFrame]:
    """Fit correctors on data strictly before ``train_end`` and store hourly
    expectations for every method."""
    frames = load_sites(conn)
    peers = peer_expected(frames)
    rows = []
    for f in frames:
        prior, feats = physics_prior(f)
        train = f.date < train_end
        corr = Corrector(seed).fit(feats[train], prior[train], f.actual[train], f.ac_kw)
        ml = corr.predict(feats, prior, f.ac_kw)
        peer = peers[f.site_id]
        for i in range(len(f.ts)):
            if prior[i] <= 0 and ml[i] <= 0:
                continue
            pv = None if np.isnan(peer[i]) else float(peer[i])
            rows.append((f.site_id, str(f.ts[i]), float(prior[i]), float(ml[i]), pv))
    with conn:
        conn.execute("DELETE FROM expected")
        conn.executemany("INSERT INTO expected VALUES (?,?,?,?,?)", rows)
    return frames


DAILY_SQL = """
WITH h AS (
  SELECT e.site_id, substr(e.ts, 1, 10) AS date, s.ac_kw,
         e.{col} AS exp_kwh, t.ac_kwh AS act
  FROM expected e JOIN sites s USING (site_id)
  LEFT JOIN telemetry t ON t.site_id = e.site_id AND t.ts = e.ts
  WHERE e.ml_kwh >= {daylight} * s.ac_kw
)
SELECT site_id, date, MAX(ac_kw) AS ac_kw,
       SUM(CASE WHEN act IS NOT NULL AND exp_kwh IS NOT NULL THEN act END) AS actual_kwh,
       SUM(CASE WHEN act IS NOT NULL AND exp_kwh IS NOT NULL THEN exp_kwh END) AS expected_kwh,
       SUM(exp_kwh) AS full_expected_kwh
FROM h GROUP BY site_id, date ORDER BY site_id, date
"""


def compute_daily(conn, train_end: str) -> None:
    """Aggregate hourly expectations to daily scores (in SQL), then normalise
    each site/method by its median ratio on valid commissioning days."""
    out = []
    for method, col in (("prior", "prior_kwh"), ("peer", "peer_kwh"), ("ml", "ml_kwh")):
        recs = conn.execute(DAILY_SQL.format(col=col, daylight=DAYLIGHT_FRAC)).fetchall()
        by_site: dict[str, list] = {}
        for r in recs:
            by_site.setdefault(r["site_id"], []).append(r)
        for sid, rs in by_site.items():
            raw = []
            for r in rs:
                full = r["full_expected_kwh"] or 0.0
                expv = r["expected_kwh"] or 0.0
                cov = expv / full if full > 0 else 0.0
                valid = cov >= MIN_COVERAGE and full >= MIN_DAY_KWH_PER_KWAC * r["ac_kw"] and expv > 0
                ratio = (r["actual_kwh"] or 0.0) / expv if expv > 0 else None
                raw.append((r, cov, valid, ratio))
            base = [ratio for r, _, v, ratio in raw if v and r["date"] < train_end and ratio and ratio > 0.2]
            norm = float(np.median(base)) if base else 1.0
            for r, cov, valid, ratio in raw:
                score = None if ratio is None else ratio / norm
                out.append((sid, r["date"], method, r["actual_kwh"], r["expected_kwh"], cov, score, int(valid)))
    with conn:
        conn.execute("DELETE FROM daily")
        conn.executemany("INSERT INTO daily VALUES (?,?,?,?,?,?,?,?)", out)
