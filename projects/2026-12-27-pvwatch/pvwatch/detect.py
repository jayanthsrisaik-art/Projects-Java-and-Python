"""Turn daily scores into alert episodes and diagnose a likely cause.

Alerting is identical for every method so the comparison isolates the quality
of the expected-energy model:

* an episode opens after ``k`` consecutive *valid* days with score < ``thr``,
  or immediately on a valid day with score < ``outage_thr``;
* it closes after ``close_days`` valid days with score >= ``thr + margin``;
* invalid days (comms gaps, too little data, very dark days) change nothing:
  silence is "unknown", never "zero production".
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field

import numpy as np

CAUSES = ("outage", "string_failure", "soiling", "shading", "derate")
OUTAGE_DAY_SCORE = 0.2  # a valid day producing <20% of expected counts as down


@dataclass(frozen=True)
class Params:
    thr: float = 0.88
    k: int = 2
    margin: float = 0.03
    close_days: int = 2
    outage_thr: float = 0.2


@dataclass
class Episode:
    site_id: str
    start: str          # first low day of the run that opened the episode
    opened_on: str      # day the alert was raised
    end: str | None     # last day before recovery (None = still open)
    min_score: float
    days: list = field(default_factory=list)  # dates the episode was open
    cause: str | None = None
    evidence: dict = field(default_factory=dict)


def detect(site_id: str, dates, scores, valid, params: Params, start_date: str) -> list[Episode]:
    eps: list[Episode] = []
    cur: Episode | None = None
    streak: list[str] = []
    good = 0
    for d, s, v in zip(dates, scores, valid):
        if d < start_date:
            continue
        if cur is not None:
            cur.days.append(d)
        if not v or s is None:
            continue
        if cur is None:
            if s < params.outage_thr:
                cur = Episode(site_id, d, d, None, s, [d])
                streak = []
            elif s < params.thr:
                streak.append(d)
                if len(streak) >= params.k:
                    cur = Episode(site_id, streak[0], d, None, s, [d])
                    streak = []
            else:
                streak = []
            good = 0
        else:
            cur.min_score = min(cur.min_score, s)
            if s >= params.thr + params.margin:
                good += 1
                if good >= params.close_days:
                    # drop the recovery days from the open span
                    cur.days = cur.days[: len(cur.days) - _tail_len(cur.days, d, good, dates, valid)]
                    cur.end = cur.days[-1] if cur.days else cur.opened_on
                    eps.append(cur)
                    cur, good = None, 0
            else:
                good = 0
    if cur is not None:
        eps.append(cur)
    return eps


def _tail_len(open_days, today, good, dates, valid) -> int:
    """Number of trailing open days that belong to the recovery run."""
    idx = len(open_days) - 1
    seen = 0
    valid_by_day = dict(zip(dates, valid))
    while idx >= 0 and seen < good:
        if valid_by_day.get(open_days[idx]):
            seen += 1
        idx -= 1
    return len(open_days) - 1 - idx


def step_vs_ramp(xs, ys, max_rate: float = 0.012) -> dict:
    """Compare the best single-step fit with the best "flat, then linear
    decline" (hinge) fit of a score series. A failed string is a step; soiling
    builds up gradually. Returns both SSEs and the hinge slope."""
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    if len(x) < 10:
        return {"step_sse": None, "ramp_sse": None, "ramp_slope": 0.0}
    best_step = best_ramp = np.inf
    ramp_slope = 0.0
    for c in np.unique(x)[2:-2]:
        pre, post = y[x < c], y[x >= c]
        sse = ((pre - pre.mean()) ** 2).sum() + ((post - post.mean()) ** 2).sum()
        best_step = min(best_step, sse)
        basis = np.column_stack([np.ones_like(x), np.maximum(x - c, 0.0)])
        coef, *_ = np.linalg.lstsq(basis, y, rcond=None)
        if -max_rate <= coef[1] < 0:
            sse = ((basis @ coef - y) ** 2).sum()
            if sse < best_ramp:
                best_ramp, ramp_slope = sse, float(coef[1])
    return {"step_sse": round(float(best_step), 4),
            "ramp_sse": None if best_ramp == np.inf else round(float(best_ramp), 4),
            "ramp_slope": round(ramp_slope, 4)}


def diagnose(conn, ep: Episode, method: str = "ml", window: int = 7) -> tuple[str, dict]:
    """Rule-based cause from the hourly loss pattern of the first valid days."""
    site = conn.execute("SELECT ac_kw FROM sites WHERE site_id=?", (ep.site_id,)).fetchone()
    ac_kw = site["ac_kw"]
    daily = conn.execute(
        "SELECT date, score, valid, actual_kwh, expected_kwh FROM daily WHERE site_id=? AND method=? ORDER BY date",
        (ep.site_id, method),
    ).fetchall()
    norm = site_norm(conn, ep.site_id, method)
    last = ep.end or "9999-12-31"
    win_days = [r["date"] for r in daily if r["valid"] and ep.start <= r["date"] <= last][:window]
    if not win_days:
        return "unknown", {}
    col = {"ml": "ml_kwh", "prior": "prior_kwh", "peer": "peer_kwh"}[method]
    q = f"""SELECT e.ts, e.{col} AS e, t.ac_kwh AS a FROM expected e
            JOIN telemetry t ON t.site_id = e.site_id AND t.ts = e.ts
            WHERE e.site_id = ? AND substr(e.ts,1,10) IN ({",".join("?" * len(win_days))})
              AND e.ml_kwh >= 0.02 * ? AND e.{col} IS NOT NULL"""
    rows = conn.execute(q, (ep.site_id, *win_days, ac_kw)).fetchall()
    if not rows:
        return "unknown", {}
    e = np.array([r["e"] for r in rows]) * norm
    a = np.array([r["a"] for r in rows])
    hod = np.array([int(r["ts"][11:13]) for r in rows])
    ev: dict = {"window_days": len(win_days), "ratio": round(float(a.sum() / max(e.sum(), 1e-9)), 3)}
    zero_days = [r["date"] for r in daily if r["date"] in set(win_days) and r["score"] is not None
                 and r["score"] < OUTAGE_DAY_SCORE]
    if ev["ratio"] < 0.15 or zero_days:
        ev["near_zero_days"] = zero_days
        return "outage", ev

    ev["peak_kw_vs_ac"] = round(float(a.max()) / ac_kw, 3)
    # derate: when the model expects a lot, output is flat on a ceiling below
    # the inverter rating (it stops following irradiance); when it expects
    # little, output is normal. Soiling or a lost string scale output instead.
    ceiling = float(np.quantile(a, 0.98))
    hi = e > 1.1 * ceiling
    lo = e < 0.7 * ceiling
    if ceiling < 0.92 * ac_kw and hi.sum() >= 3 and lo.sum() >= 3:
        lo_ratio = a[lo].sum() / max(e[lo].sum(), 1e-9)
        cv_a = float(a[hi].std() / max(a[hi].mean(), 1e-9))
        cv_e = float(e[hi].std() / max(e[hi].mean(), 1e-9))
        flatness = cv_a / max(cv_e, 1e-9)
        ev.update(ceiling_kw_vs_ac=round(ceiling / ac_kw, 3), low_power_ratio=round(float(lo_ratio), 3),
                  flatness=round(flatness, 3))
        if lo_ratio >= 0.85 and flatness <= 0.4:
            return "derate", ev

    loss = np.maximum(e - a, 0.0)
    hours = sorted(set(hod.tolist()))
    loss_h = np.array([loss[hod == h].sum() for h in hours])
    ratio_h = np.array([a[hod == h].sum() / max(e[hod == h].sum(), 1e-9) for h in hours])
    if loss_h.sum() > 0 and len(hours) >= 6:
        worst = np.argsort(-loss_h)[:3]
        share = float(loss_h[worst].sum() / loss_h.sum())
        rest = np.delete(ratio_h, worst)
        ev.update(worst3_loss_share=round(share, 3), worst_hours=[hours[i] for i in sorted(worst)],
                  other_hours_ratio=round(float(np.median(rest)), 3))
        if share >= 0.6 and np.median(rest) >= 0.9:
            return "shading", ev

    start = dt.date.fromisoformat(ep.start)
    xs, ys = [], []
    for r in daily:
        off = (dt.date.fromisoformat(r["date"]) - start).days
        if -40 <= off and r["date"] <= win_days[-1] and r["valid"] and r["score"] is not None:
            xs.append(off)
            ys.append(r["score"])
    shape = step_vs_ramp(xs, ys)
    ev.update(shape)
    if shape["ramp_sse"] is not None and shape["ramp_sse"] < shape["step_sse"] and shape["ramp_slope"] <= -0.002:
        return "soiling", ev
    return "string_failure", ev


def run_alerts(conn, method: str, params: Params, start_date: str, diagnose_causes: bool = True) -> list[Episode]:
    rows = conn.execute(
        "SELECT site_id, date, score, valid FROM daily WHERE method=? ORDER BY site_id, date", (method,)
    ).fetchall()
    by_site: dict[str, list] = {}
    for r in rows:
        by_site.setdefault(r["site_id"], []).append(r)
    episodes = []
    for sid, rs in by_site.items():
        eps = detect(sid, [r["date"] for r in rs], [r["score"] for r in rs], [bool(r["valid"]) for r in rs],
                     params, start_date)
        for ep in eps:
            if diagnose_causes:
                ep.cause, ep.evidence = diagnose(conn, ep, method)
        episodes.extend(eps)
    return episodes


def site_norm(conn, site_id: str, method: str) -> float:
    """The commissioning-median ratio a site's scores were divided by."""
    vals = [r[0] for r in conn.execute(
        "SELECT actual_kwh / expected_kwh / score FROM daily WHERE site_id=? AND method=? AND valid=1 "
        "AND score > 0 AND expected_kwh > 0 AND actual_kwh > 0", (site_id, method))]
    return float(np.median(vals)) if vals else 1.0


def save_alerts(conn, method: str, episodes: list[Episode]) -> None:
    norms: dict[str, float] = {}
    with conn:
        conn.execute("DELETE FROM alerts WHERE method=?", (method,))
        for ep in episodes:
            if ep.site_id not in norms:
                norms[ep.site_id] = site_norm(conn, ep.site_id, method)
            lost = conn.execute(
                "SELECT SUM(MAX(expected_kwh * ? - actual_kwh, 0)) FROM daily "
                "WHERE site_id=? AND method=? AND valid=1 AND date BETWEEN ? AND ?",
                (norms[ep.site_id], ep.site_id, method, ep.start, ep.end or "9999-12-31"),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO alerts(site_id, method, start_date, end_date, status, cause, min_score, lost_kwh, evidence) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (ep.site_id, method, ep.start, ep.end, "open" if ep.end is None else "closed", ep.cause,
                 round(ep.min_score, 3), None if lost is None else round(lost, 1), json.dumps(ep.evidence)),
            )
