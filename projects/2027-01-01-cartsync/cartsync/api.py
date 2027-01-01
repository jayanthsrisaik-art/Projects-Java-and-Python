"""FastAPI app: list creation, sync endpoint, snapshot, and the web UI."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .protocol import BadRequest
from .store import Store

WEB = Path(__file__).resolve().parent.parent / "web"


class NewList(BaseModel):
    title: str = Field(min_length=1, max_length=100)


def create_app(store: Store | None = None) -> FastAPI:
    store = store or Store(os.environ.get("CARTSYNC_DB", "cartsync.db"))
    app = FastAPI(title="cartsync")
    app.state.store = store

    def require_list(list_id: str) -> dict:
        lst = store.get_list(list_id)
        if lst is None:
            raise HTTPException(404, "list not found")
        return lst

    @app.post("/api/lists", status_code=201)
    def create_list(body: NewList):
        return store.create_list(body.title.strip())

    @app.get("/api/lists/{list_id}")
    def get_list(list_id: str):
        lst = require_list(list_id)
        return {**lst, **store.snapshot(list_id)}

    @app.post("/api/lists/{list_id}/sync")
    def sync(list_id: str, req: dict = Body(...)):
        require_list(list_id)
        try:
            return store.sync(list_id, req)
        except BadRequest as e:
            raise HTTPException(422, str(e))

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    if (WEB / "dist").is_dir():
        app.mount("/dist", StaticFiles(directory=WEB / "dist"), name="dist")

    @app.get("/styles.css")
    def styles():
        return FileResponse(WEB / "styles.css")

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    return app
