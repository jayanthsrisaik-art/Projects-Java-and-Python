"""FastAPI app: JSON API under /api plus the static TypeScript UI."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import core
from .store import Conflict, NotFound, Principal, Store

WEB = Path(__file__).resolve().parent.parent / "web"


class CreateHousehold(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    rent_cents: int = Field(gt=0, le=10**10)
    currency: str = Field(default="USD", min_length=1, max_length=8)
    rooms: list[str] = Field(min_length=2, max_length=core.MAX_ROOMS)
    members: list[str] = Field(min_length=2, max_length=core.MAX_ROOMS)


class Bids(BaseModel):
    bids_cents: list[int]


def create_app(db_path: str | None = None) -> FastAPI:
    store = Store(db_path or os.environ.get("RENTFAIR_DB", "rentfair.db"))
    app = FastAPI(title="rentfair", version="1.0.0")
    app.state.store = store

    def principal(hid: str, authorization: str | None = Header(default=None)) -> Principal:
        token = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
        who = store.authenticate(hid, token)
        if who is None:
            # Same answer for unknown household and bad token: no probing.
            raise HTTPException(404, "household not found or link invalid")
        return who

    def admin(who: Principal = Depends(principal)) -> Principal:
        if who.role != "admin":
            raise HTTPException(403, "organizer link required")
        return who

    def member(who: Principal = Depends(principal)) -> Principal:
        if who.role != "member":
            raise HTTPException(403, "housemate link required")
        return who

    @app.post("/api/households", status_code=201)
    def create(body: CreateHousehold):
        rooms = [r.strip() for r in body.rooms]
        members = [m.strip() for m in body.members]
        if any(not x for x in rooms + members):
            raise HTTPException(422, "names cannot be blank")
        try:
            hid, admin_token, tokens = store.create(body.name.strip(), body.rent_cents, body.currency, rooms, members)
        except core.BidError as e:
            raise HTTPException(422, str(e))
        return {
            "id": hid,
            "admin_token": admin_token,
            "members": [{"name": m, "token": t} for m, t in zip(members, tokens)],
        }

    @app.get("/api/households/{hid}")
    def get(hid: str, who: Principal = Depends(principal)):
        try:
            return store.view(hid, who)
        except NotFound:
            raise HTTPException(404, "household not found or link invalid")

    @app.put("/api/households/{hid}/bids")
    def put_bids(hid: str, body: Bids, who: Principal = Depends(member)):
        try:
            store.submit_bids(hid, who.member, body.bids_cents)
        except core.BidError as e:
            raise HTTPException(422, str(e))
        except Conflict as e:
            raise HTTPException(409, str(e))
        return store.view(hid, who)

    @app.post("/api/households/{hid}/solve")
    def solve(hid: str, who: Principal = Depends(admin)):
        try:
            store.solve(hid)
        except Conflict as e:
            raise HTTPException(409, str(e))
        return store.view(hid, who)

    @app.post("/api/households/{hid}/reopen")
    def reopen(hid: str, who: Principal = Depends(admin)):
        try:
            store.reopen(hid)
        except Conflict as e:
            raise HTTPException(409, str(e))
        return store.view(hid, who)

    @app.get("/healthz")
    def health():
        return {"ok": True}

    if (WEB / "dist").is_dir():
        app.mount("/dist", StaticFiles(directory=WEB / "dist"), name="dist")

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", headers={"Referrer-Policy": "no-referrer"})

    @app.get("/styles.css")
    def styles():
        return FileResponse(WEB / "styles.css")

    return app
