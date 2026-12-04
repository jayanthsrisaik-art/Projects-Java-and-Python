"""FastAPI app: JSON API under /api plus the static TypeScript UI."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .store import Store, StoreError

WEB = Path(__file__).resolve().parent.parent / "web"


class CreateBody(BaseModel):
    title: str = Field(max_length=200)
    candidates: list[str] = Field(max_length=50)
    voters: int
    tiebreak_seed: str | None = Field(default=None, max_length=64)


class BallotBody(BaseModel):
    ranking: list[str] = Field(max_length=50)


def _bearer(value: str | None) -> str:
    if value and value.lower().startswith("bearer "):
        return value[7:].strip()
    return ""


def create_app(db_path: str | None = None) -> FastAPI:
    store = Store(db_path or os.environ.get("RUNOFF_DB", "runoff.db"))
    app = FastAPI(title="runoff", version="1.0.0")
    app.state.store = store

    @app.exception_handler(StoreError)
    async def store_error(_: Request, exc: StoreError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.post("/api/elections", status_code=201)
    def create(body: CreateBody) -> dict:
        return store.create(body.title, body.candidates, body.voters, body.tiebreak_seed)

    @app.get("/api/elections/{eid}")
    def info(eid: str) -> dict:
        return store.info(eid)

    @app.post("/api/elections/{eid}/ballots")
    def cast(eid: str, body: BallotBody,
             authorization: str | None = Header(default=None)) -> JSONResponse:
        res = store.cast(eid, _bearer(authorization), body.ranking)
        return JSONResponse({"receipt": res.receipt, "replayed": res.replayed},
                            status_code=200 if res.replayed else 201)

    @app.post("/api/elections/{eid}/close")
    def close(eid: str, x_admin_key: str | None = Header(default=None)) -> dict:
        return store.close(eid, x_admin_key or "")

    @app.get("/api/elections/{eid}/results")
    def results(eid: str) -> dict:
        return store.results(eid)

    @app.get("/api/elections/{eid}/ballots")
    def ballots(eid: str) -> list[dict]:
        return store.ballots(eid)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB / "index.html")

    @app.get("/styles.css", include_in_schema=False)
    def styles() -> FileResponse:
        return FileResponse(WEB / "styles.css")

    dist = WEB / "dist" / "src"
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=dist), name="assets")
    return app

