"""FastAPI service: upload JUnit reports, get a rerun/investigate verdict per failure.

Run with:  FLAKETRIAGE_DB=ci.db FLAKETRIAGE_MODEL=model.joblib uvicorn flaketriage.api:app
"""

from __future__ import annotations

import os
import threading

from fastapi import FastAPI, HTTPException, Query, Request

from .junit import JUnitError, parse_junit
from .model import TrainedModel
from .service import UnknownRun, triage_run
from .store import IngestConflict, connect, flaky_tests, ingest

MAX_REPORT_BYTES = 20 * 1024 * 1024


def create_app(db_path: str, model_path: str | None) -> FastAPI:
    app = FastAPI(title="flaketriage", version="1.0")
    conn = connect(db_path)
    lock = threading.Lock()  # one sqlite connection shared across worker threads
    tm = TrainedModel.load(model_path) if model_path else None

    def require_model() -> TrainedModel:
        if tm is None:
            raise HTTPException(503, "no model loaded; set FLAKETRIAGE_MODEL")
        return tm

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "model_loaded": tm is not None,
            "model_kind": tm.kind if tm else None,
            "threshold": round(tm.threshold, 6) if tm else None,
        }

    @app.post("/runs")
    async def upload_run(request: Request):
        """Body: one JUnit XML report. Attempt-1 reports are triaged immediately."""
        body = await request.body()
        if len(body) > MAX_REPORT_BYTES:
            raise HTTPException(413, "report too large")
        try:
            run = parse_junit(body)
        except JUnitError as exc:
            raise HTTPException(422, str(exc)) from exc
        with lock:
            try:
                created = ingest(conn, run)
            except IngestConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            resp = {"run_id": run.run_id, "attempt": run.attempt, "created": created,
                    "tests": len(run.results)}
            if run.attempt == 1 and tm is not None:
                resp["triage"] = triage_run(conn, tm, run.run_id)
        return resp

    @app.get("/runs/{run_id}/triage")
    def get_triage(run_id: str):
        model = require_model()
        with lock:
            try:
                return triage_run(conn, model, run_id)
            except UnknownRun as exc:
                raise HTTPException(404, f"unknown run {run_id}") from exc

    @app.get("/repos/{repo}/flaky-tests")
    def get_flaky(repo: str, limit: int = Query(20, ge=1, le=500)):
        with lock:
            return {"repo": repo, "tests": flaky_tests(conn, repo, limit)}

    return app


def _app_from_env() -> FastAPI:
    return create_app(os.environ.get("FLAKETRIAGE_DB", "flaketriage.db"),
                      os.environ.get("FLAKETRIAGE_MODEL") or None)


def __getattr__(name: str):  # lazy, so importing the module has no side effects
    if name == "app":
        return _app_from_env()
    raise AttributeError(name)
