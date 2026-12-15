"""HTTP API for the lock service and the fenced store (FastAPI).

Times on the wire are relative durations in milliseconds, never absolute
timestamps, so client and server clocks never need to agree.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .locks import Lease, LockService
from .store import FencedStore, StaleTokenError


class AcquireBody(BaseModel):
    owner: str = Field(min_length=1, max_length=200)
    ttl_ms: int = Field(gt=0, le=600_000)


class RenewBody(AcquireBody):
    token: int = Field(ge=1)


class ReleaseBody(BaseModel):
    owner: str = Field(min_length=1, max_length=200)
    token: int = Field(ge=1)


class WriteBody(BaseModel):
    value: Any
    token: Optional[int] = Field(default=None, ge=1)
    writer: Optional[str] = None
    expected_version: Optional[int] = Field(default=None, ge=0)


def _lease_json(lease: Lease, now: float) -> dict:
    return {"name": lease.name, "owner": lease.owner, "token": lease.token,
            "ttl_ms": round(lease.ttl * 1000), "expires_in_ms": round((lease.expires_at - now) * 1000)}


def _stale(e: StaleTokenError) -> JSONResponse:
    return JSONResponse(status_code=409, content={
        "error": "stale_token", "key": e.key, "token": e.token, "max_token": e.max_token})


def create_app(lock_db: str = ":memory:", store_db: str = ":memory:",
               clock: Callable[[], float] = time.monotonic) -> FastAPI:
    locks = LockService(lock_db, clock=clock)
    store = FencedStore(store_db)
    app = FastAPI(title="fencelock", version="0.1.0")
    app.state.locks = locks
    app.state.store = store

    @app.post("/locks/{name}/acquire")
    def acquire(name: str, body: AcquireBody):
        res = locks.acquire(name, body.owner, body.ttl_ms / 1000)
        if isinstance(res, Lease):
            return _lease_json(res, locks.now())
        retry_ms = max(1, round(res.retry_after * 1000))
        return JSONResponse(status_code=409,
                            headers={"Retry-After": str(max(1, -(-retry_ms // 1000)))},
                            content={"error": "held", "holder": res.holder, "retry_after_ms": retry_ms})

    @app.post("/locks/{name}/renew")
    def renew(name: str, body: RenewBody):
        res = locks.renew(name, body.owner, body.token, body.ttl_ms / 1000)
        if res is None:
            raise HTTPException(status_code=409, detail="lease is not current; acquire again")
        return _lease_json(res, locks.now())

    @app.post("/locks/{name}/release")
    def release(name: str, body: ReleaseBody):
        return {"released": locks.release(name, body.owner, body.token)}

    @app.get("/locks/{name}")
    def status(name: str):
        s = locks.status(name)
        now = locks.now()
        return {"name": name, "held": s.held, "owner": s.owner, "last_token": s.token,
                "expires_in_ms": round((s.expires_at - now) * 1000) if s.held else None}

    @app.get("/kv/{key}")
    def read(key: str, token: Optional[int] = Query(default=None, ge=1), reader: Optional[str] = None):
        try:
            r = store.read(key, token=token, reader=reader)
        except StaleTokenError as e:
            return _stale(e)
        return {"key": key, "value": r.value, "version": r.version, "max_token": r.max_token}

    @app.put("/kv/{key}")
    def write(key: str, body: WriteBody):
        try:
            r = store.write(key, body.value, token=body.token, writer=body.writer,
                            expected_version=body.expected_version)
        except StaleTokenError as e:
            return _stale(e)
        except ValueError as e:
            return JSONResponse(status_code=412, content={"error": "version_mismatch", "detail": str(e)})
        return {"key": key, "version": r.version, "max_token": r.max_token}

    @app.get("/kv/{key}/audit")
    def audit(key: str):
        return store.audit_log(key)

    return app
