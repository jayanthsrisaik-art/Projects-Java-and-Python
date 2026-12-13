"""FastAPI service: parse a title, ingest listings, compare a product group, list the review queue."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import store
from .model import RoleModel


class ParseIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    price: float | None = Field(default=None, gt=0)


class ListingIn(BaseModel):
    store: str
    sku: str
    observed_at: str
    title: str
    price: float
    group: str


def create_app(model: RoleModel, db_path: str | Path) -> FastAPI:
    app = FastAPI(title="perunit", version="0.1.0")
    from contextlib import closing

    def db():
        # one short-lived connection per request (FastAPI runs sync handlers on a thread pool)
        return closing(store.connect(db_path))

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "model": model.fingerprint(), "review_threshold": model.threshold}

    @app.post("/parse")
    def parse(body: ParseIn) -> dict:
        p = model.parse(body.title)
        out = p.as_dict(body.price)
        out["needs_review"] = p.quantity is None or p.confidence < model.threshold
        return out

    @app.post("/listings")
    def add_listings(rows: list[ListingIn]) -> dict:
        if len(rows) > 5000:
            raise HTTPException(413, "at most 5000 listings per request")
        raw = [{**r.model_dump(), "price": str(r.price)} for r in rows]
        with db() as c:
            return store.ingest_rows(c, raw, "api", model).as_dict()

    @app.get("/compare/{group}")
    def compare(group: str) -> dict:
        with db() as c:
            res = store.compare(c, group)
        if not res["ranked"] and not res["excluded"]:
            raise HTTPException(404, f"no listings in group {group!r}")
        return res

    @app.get("/review")
    def review(limit: int = 100) -> list[dict]:
        with db() as c:
            return store.review_queue(c, max(1, min(limit, 1000)))

    return app


def app_from_env() -> FastAPI:
    """uvicorn entry point: PERUNIT_MODEL and PERUNIT_DB environment variables."""
    model = RoleModel.load(Path(os.environ.get("PERUNIT_MODEL", "models/role_model.pkl")))
    return create_app(model, os.environ.get("PERUNIT_DB", "perunit.db"))
