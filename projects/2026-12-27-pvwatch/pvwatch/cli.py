"""Command line interface: ``python -m pvwatch <command>``."""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import evaluate, pipeline, sim, store


def _print(obj, fmt: str = "json") -> None:
    if fmt == "json":
        print(json.dumps(obj, indent=2, sort_keys=True))
    else:
        for a in obj:
            ev = a.get("evidence", {})
            end = a["end_date"] or "open"
            print(f"{a['site_id']}  {a['start_date']} -> {end:<10}  {a['cause'] or '-':<15} "
                  f"min_score={a['min_score']:.3f}  lost~{a['lost_kwh']} kWh  ratio={ev.get('ratio')}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pvwatch", description="Rooftop PV underperformance monitoring")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("simulate", help="generate a synthetic fleet")
    s.add_argument("--out", required=True)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--sites", type=int, default=40)
    s.add_argument("--regions", type=int, default=4)
    s.add_argument("--days", type=int, default=365)
    s.add_argument("--train-days", type=int, default=120)

    i = sub.add_parser("ingest", help="load sites / weather / telemetry CSVs into SQLite")
    i.add_argument("--db", required=True)
    i.add_argument("--sites")
    i.add_argument("--weather")
    i.add_argument("--telemetry")

    sc = sub.add_parser("score", help="fit expected-energy models, score days, refresh alerts")
    sc.add_argument("--db", required=True)
    sc.add_argument("--train-end", help="first day after the commissioning window (YYYY-MM-DD)")

    al = sub.add_parser("alerts", help="list alerts")
    al.add_argument("--db", required=True)
    al.add_argument("--method", default="ml", choices=["ml", "prior", "peer"])
    al.add_argument("--status", choices=["open", "closed"])
    al.add_argument("--format", default="text", choices=["text", "json"])

    st = sub.add_parser("sites", help="per-site health summary")
    st.add_argument("--db", required=True)

    b = sub.add_parser("bench", help="tune on a validation fleet, evaluate on held-out fleets")
    b.add_argument("--work", required=True, help="scratch directory for generated fleets")
    b.add_argument("--out", default="expected")
    b.add_argument("--sites", type=int, default=40)

    sv = sub.add_parser("serve", help="run the HTTP API")
    sv.add_argument("--db", required=True)
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)

    a = ap.parse_args(argv)
    if a.cmd == "simulate":
        cfg = sim.FleetConfig(seed=a.seed, n_sites=a.sites, n_regions=a.regions, days=a.days, train_days=a.train_days)
        _print(sim.generate(a.out, cfg))
    elif a.cmd == "ingest":
        conn = store.connect(a.db)
        out = {}
        if a.sites:
            out["sites"] = store.ingest_sites(conn, a.sites)
        if a.weather:
            out["weather"] = store.ingest_weather(conn, a.weather)
        if a.telemetry:
            out["telemetry"] = store.ingest_telemetry(conn, a.telemetry)
        _print(out)
    elif a.cmd == "score":
        conn = store.connect(a.db)
        try:
            _print(pipeline.score(conn, a.train_end))
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
    elif a.cmd == "alerts":
        conn = store.connect(a.db)
        _print(pipeline.alerts(conn, a.method, a.status), a.format)
    elif a.cmd == "sites":
        _print(pipeline.site_summary(store.connect(a.db)))
    elif a.cmd == "bench":
        res = evaluate.benchmark(a.work, n_sites=a.sites)
        evaluate.write_reports(res, a.out)
        print(evaluate.to_markdown(res))
    elif a.cmd == "serve":
        import uvicorn

        from .api import create_app

        if not os.path.exists(a.db):
            print(f"error: {a.db} does not exist", file=sys.stderr)
            return 2
        uvicorn.run(create_app(a.db), host=a.host, port=a.port)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
