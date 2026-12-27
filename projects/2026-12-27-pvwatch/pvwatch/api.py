"""FastAPI service over a pvwatch SQLite database."""
from __future__ import annotations

import threading
from contextlib import closing

from fastapi import Body, FastAPI, HTTPException, Query

from . import pipeline, store


def create_app(db_path: str) -> FastAPI:
    app = FastAPI(title="pvwatch", version="1.0.0")
    lock = threading.Lock()  # one writer at a time; SQLite connections are per request

    def conn():
        return closing(store.connect(db_path))

    @app.get("/health")
    def health():
        with conn() as c:
            n = c.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0]
            return {"status": "ok", "telemetry_rows": n, "train_end": store.get_meta(c, "train_end")}

    @app.get("/sites")
    def sites():
        with conn() as c:
            return pipeline.site_summary(c)

    @app.get("/sites/{site_id}/daily")
    def daily(site_id: str, method: str = Query("ml", pattern="^(ml|prior|peer)$"),
              start: str = "0000-00-00", end: str = "9999-12-31"):
        with conn() as c:
            if not c.execute("SELECT 1 FROM sites WHERE site_id=?", (site_id,)).fetchone():
                raise HTTPException(404, f"unknown site {site_id}")
            rows = c.execute(
                "SELECT date, actual_kwh, expected_kwh, coverage, score, valid FROM daily "
                "WHERE site_id=? AND method=? AND date BETWEEN ? AND ? ORDER BY date",
                (site_id, method, start, end),
            ).fetchall()
            return [dict(r) | {"valid": bool(r["valid"])} for r in rows]

    @app.get("/alerts")
    def alerts(method: str = Query("ml", pattern="^(ml|prior|peer)$"),
               status: str | None = Query(None, pattern="^(open|closed)$")):
        with conn() as c:
            return pipeline.alerts(c, method, status)

    @app.post("/telemetry")
    def telemetry(csv_text: str = Body(..., media_type="text/csv")):
        if not csv_text.strip().startswith("site_id,ts,ac_kwh"):
            raise HTTPException(422, "expected CSV with header site_id,ts,ac_kwh")
        with lock, conn() as c:
            return store.ingest_telemetry(c, csv_text if "\n" in csv_text else csv_text + "\n", source="api")

    @app.post("/rescore")
    def rescore(train_end: str | None = None):
        with lock, conn() as c:
            try:
                return pipeline.score(c, train_end)
            except ValueError as e:
                raise HTTPException(409, str(e)) from e

    return app
