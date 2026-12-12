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

# The UI loads only same-origin scripts and styles, and tokens live in the URL fragment,
# so a strict policy costs nothing and limits the damage of any injected markup.
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


class CreateExchange(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    budget: str = Field(default="", max_length=40)
    mode: str = "any"


class JoinBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    household: str = Field(default="", max_length=60)


class ExclusionBody(BaseModel):
    giver_id: int
    receiver_id: int
    both_ways: bool = False


class HouseholdBody(BaseModel):
    household: str = Field(default="", max_length=60)


class ModeBody(BaseModel):
    mode: str


class WishlistBody(BaseModel):
    wishlist: str = Field(default="", max_length=2000)


def create_app(store: Store | None = None, serve_web: bool = True) -> FastAPI:
    store = store or Store(os.environ.get("GIFTDRAW_DB", "giftdraw.db"))
    app = FastAPI(title="giftdraw", version="1.0.0")
    app.state.store = store

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")  # never cache recipient pages
        return response

    @app.exception_handler(StoreError)
    async def store_error(_: Request, exc: StoreError) -> JSONResponse:
        return JSONResponse(status_code=exc.status,
                            content={"error": exc.code, "message": exc.message, "detail": exc.detail})

    Org = Header(default=None, alias="X-Organizer-Token")
    Tok = Header(default=None, alias="X-Participant-Token")

    @app.get("/api/health")
    def health() -> dict:
        from . import __version__

        return {**store.health(), "version": __version__}

    @app.post("/api/exchanges", status_code=201)
    def create(body: CreateExchange) -> dict:
        return store.create_exchange(body.name, body.budget, body.mode)

    @app.get("/api/exchanges/{exchange_id}/admin")
    def admin(exchange_id: str, x_organizer_token: str | None = Org) -> dict:
        return store.admin_view(exchange_id, x_organizer_token)

    @app.put("/api/exchanges/{exchange_id}/mode")
    def mode(exchange_id: str, body: ModeBody, x_organizer_token: str | None = Org) -> dict:
        return store.set_mode(exchange_id, x_organizer_token, body.mode)

    @app.put("/api/exchanges/{exchange_id}/participants/{pid}/household")
    def household(exchange_id: str, pid: int, body: HouseholdBody, x_organizer_token: str | None = Org) -> dict:
        return store.set_household(exchange_id, x_organizer_token, pid, body.household)

    @app.post("/api/exchanges/{exchange_id}/exclusions", status_code=201)
    def add_exclusion(exchange_id: str, body: ExclusionBody, x_organizer_token: str | None = Org) -> dict:
        return store.add_exclusion(exchange_id, x_organizer_token, body.giver_id, body.receiver_id, body.both_ways)

    @app.delete("/api/exchanges/{exchange_id}/exclusions/{giver_id}/{receiver_id}")
    def remove_exclusion(exchange_id: str, giver_id: int, receiver_id: int,
                         x_organizer_token: str | None = Org) -> dict:
        return store.remove_exclusion(exchange_id, x_organizer_token, giver_id, receiver_id)

    @app.post("/api/exchanges/{exchange_id}/draw")
    def draw(exchange_id: str, x_organizer_token: str | None = Org) -> dict:
        return store.draw(exchange_id, x_organizer_token)

    @app.post("/api/exchanges/{exchange_id}/participants/{pid}/withdraw")
    def withdraw(exchange_id: str, pid: int, x_organizer_token: str | None = Org) -> dict:
        return store.withdraw(exchange_id, x_organizer_token, pid)

    @app.get("/api/join/{join_code}")
    def join_info(join_code: str) -> dict:
        return store.join_info(join_code)

    @app.post("/api/join/{join_code}", status_code=201)
    def join(join_code: str, body: JoinBody) -> dict:
        return store.join(join_code, body.name, body.household)

    @app.get("/api/me")
    def me(x_participant_token: str | None = Tok) -> dict:
        return store.me(x_participant_token)

    @app.put("/api/me/wishlist")
    def wishlist(body: WishlistBody, x_participant_token: str | None = Tok) -> dict:
        return store.set_wishlist(x_participant_token, body.wishlist)

    @app.delete("/api/me")
    def leave(x_participant_token: str | None = Tok) -> dict:
        return store.leave(x_participant_token)

    if serve_web:
        if (WEB / "dist").is_dir():
            app.mount("/dist", StaticFiles(directory=WEB / "dist"), name="dist")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(WEB / "index.html")

        @app.get("/styles.css", include_in_schema=False)
        def styles() -> FileResponse:
            return FileResponse(WEB / "styles.css", media_type="text/css")

    return app


def main() -> None:  # pragma: no cover - manual entry point
    import uvicorn

    uvicorn.run(create_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":  # pragma: no cover
    main()
