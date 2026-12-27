"""End-to-end operations shared by the CLI and the API."""
from __future__ import annotations

import json

from . import detect, model, store

# Thresholds tuned on the validation fleet (seed 101) by `pvwatch bench`;
# tests/test_bench_consistency.py checks they match expected/bench.json.
DEFAULT_PARAMS = {
    "prior": detect.Params(thr=0.89, k=2),
    "peer": detect.Params(thr=0.88, k=3),
    "ml": detect.Params(thr=0.92, k=3),
}


def score(conn, train_end: str | None = None, methods=model.METHODS, params=None) -> dict:
    """Fit + score everything and refresh the alerts table."""
    train_end = train_end or store.get_meta(conn, "train_end")
    if not train_end:
        raise ValueError("train_end is required the first time (no stored value)")
    store.set_meta(conn, "train_end", train_end)
    model.compute_expected(conn, train_end)
    model.compute_daily(conn, train_end)
    params = params or DEFAULT_PARAMS
    summary = {"train_end": train_end, "alerts": {}}
    for m in methods:
        eps = detect.run_alerts(conn, m, params[m], train_end, diagnose_causes=True)
        detect.save_alerts(conn, m, eps)
        summary["alerts"][m] = len(eps)
    return summary


def alerts(conn, method: str = "ml", status: str | None = None) -> list[dict]:
    q = "SELECT * FROM alerts WHERE method=?"
    args: list = [method]
    if status:
        q += " AND status=?"
        args.append(status)
    out = []
    for r in conn.execute(q + " ORDER BY site_id, start_date", args):
        d = dict(r)
        d["evidence"] = json.loads(d["evidence"]) if d["evidence"] else {}
        out.append(d)
    return out


def site_summary(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT s.site_id, s.region, s.dc_kw, s.ac_kw,
                  (SELECT date FROM daily d WHERE d.site_id=s.site_id AND method='ml' AND valid=1
                   ORDER BY date DESC LIMIT 1) AS last_valid_day,
                  (SELECT score FROM daily d WHERE d.site_id=s.site_id AND method='ml' AND valid=1
                   ORDER BY date DESC LIMIT 1) AS last_score,
                  (SELECT MAX(ts) FROM telemetry t WHERE t.site_id=s.site_id) AS last_reading,
                  (SELECT COUNT(*) FROM alerts a WHERE a.site_id=s.site_id AND method='ml' AND status='open') AS open_alerts
           FROM sites s ORDER BY s.site_id"""
    ).fetchall()
    return [dict(r) | {"last_score": None if r["last_score"] is None else round(r["last_score"], 3)} for r in rows]
