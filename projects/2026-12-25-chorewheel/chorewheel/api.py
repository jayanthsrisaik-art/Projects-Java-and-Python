"""FastAPI service and static web UI."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .core import DONE, SKIPPED, eligible, ledger, plan_balanced, project
from .store import Store

WEB = Path(__file__).resolve().parent.parent / "web"
OVERDUE_DAYS = 7


class MemberIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    share: float = Field(default=1.0, gt=0, le=1)


class MemberPatch(BaseModel):
    share: Optional[float] = Field(default=None, gt=0, le=1)
    active: Optional[bool] = None


class ChoreIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    minutes: int = Field(gt=0, le=600)
    every_days: int = Field(ge=1, le=365)
    start: Optional[date] = None
    excluded: list[int] = []


class AwayIn(BaseModel):
    member_id: int
    start: date
    end: date


class DoneIn(BaseModel):
    chore_id: int
    day: date
    done_by: Optional[int] = None


class SkipIn(BaseModel):
    chore_id: int
    day: date


class SwapIn(BaseModel):
    chore_id: int
    day: date
    to_member: int


def _err(status: int, msg: str) -> HTTPException:
    return HTTPException(status_code=status, detail=msg)


def create_app(db_path: str, clock: Callable[[], date] = date.today,
               horizon: int = 14, stickiness: float = 15.0) -> FastAPI:
    store = Store(db_path)
    app = FastAPI(title="chorewheel", version="1.0.0")

    def compute(db: sqlite3.Connection, today: date):
        house = store.load_house(db)
        recs = store.records(db)
        previous = store.cached_plan(db)
        plan = plan_balanced(house, recs, today, horizon, pins=store.pins(db),
                             previous=previous, stickiness=stickiness)
        return house, recs, previous, plan

    def planned_assignee(db: sqlite3.Connection, chore_id: int, day: date) -> Optional[int]:
        row = db.execute("SELECT member_id FROM pins WHERE chore_id=? AND day=?",
                         (chore_id, day.isoformat())).fetchone()
        if row:
            return row[0]
        row = db.execute("SELECT assignee FROM plan_cache WHERE chore_id=? AND day=?",
                         (chore_id, day.isoformat())).fetchone()
        return row[0] if row else None

    def check_member(house, member_id: int, need_active: bool = True):
        try:
            m = house.member(member_id)
        except KeyError:
            raise _err(404, f"member {member_id} not found")
        if need_active and not m.active:
            raise _err(409, f"{m.name} is inactive")
        return m

    def check_occurrence(house, chore_id: int, day: date):
        try:
            chore = house.chore(chore_id)
        except KeyError:
            raise _err(404, f"chore {chore_id} not found")
        if not chore.occurs_on(day):
            raise _err(422, f"{chore.name} is not scheduled on {day}")
        return chore

    @app.get("/api/state")
    def state():
        today = clock()
        with store.tx() as db:
            house, recs, previous, plan = compute(db, today)
            store.save_plan(db, today, plan)
            cache = store.cached_plan(db)
            settled = {(r.chore_id, r.day) for r in recs}
            swaps = [dict(r) for r in db.execute(
                "SELECT * FROM swaps WHERE status='pending' AND day >= ? ORDER BY day, id", (today.isoformat(),))]
        names = {m.id: m.name for m in house.members}
        chores = {c.id: c for c in house.chores}
        now, proj = ledger(house, recs), project(house, recs, plan)
        overdue = []
        for k in range(OVERDUE_DAYS, 0, -1):
            day = today - timedelta(days=k)
            for c in house.chores:
                if c.occurs_on(day) and (c.id, day) not in settled:
                    who = cache.get((c.id, day))
                    overdue.append({"chore_id": c.id, "chore": c.name, "day": day.isoformat(),
                                    "minutes": c.minutes, "assignee": who, "assignee_name": names.get(who)})
        return {
            "today": today.isoformat(),
            "stickiness": stickiness,
            "members": [{
                "id": m.id, "name": m.name, "share": m.share, "active": m.active,
                "joined": m.joined and m.joined.isoformat(), "left": m.left and m.left.isoformat(),
                "credit": round(now.credit[m.id], 1),
                "balance": round(now.balance[m.id], 1),
                "projected": round(proj.balance[m.id], 1),
                "away_today": any(a.member_id == m.id and a.covers(today) for a in house.aways),
            } for m in house.members],
            "chores": [{"id": c.id, "name": c.name, "minutes": c.minutes, "every_days": c.every_days,
                        "start": c.start.isoformat(), "excluded": sorted(c.excluded)} for c in house.chores],
            "aways": [dict(r) for r in _aways(store)],
            "plan": [{
                "chore_id": a.chore_id, "chore": chores[a.chore_id].name, "day": a.day.isoformat(),
                "minutes": a.minutes, "assignee": a.assignee, "assignee_name": names.get(a.assignee),
                "pinned": a.pinned, "note": a.note,
                "changed": (a.chore_id, a.day) in previous and previous[(a.chore_id, a.day)] != a.assignee,
                "eligible": eligible(house, chores[a.chore_id], a.day),
            } for a in plan],
            "done_today": [{"chore_id": r.chore_id, "chore": chores[r.chore_id].name, "status": r.status,
                            "done_by": r.done_by, "done_by_name": names.get(r.done_by)}
                           for r in recs if r.day == today],
            "overdue": overdue,
            "swaps": swaps,
        }

    @app.post("/api/members", status_code=201)
    def add_member(body: MemberIn):
        with store.tx() as db:
            try:
                cur = db.execute("INSERT INTO members (name, share, joined) VALUES (?, ?, ?)",
                                 (body.name.strip(), body.share, clock().isoformat()))
            except sqlite3.IntegrityError:
                raise _err(409, f"member {body.name!r} already exists")
        return {"id": cur.lastrowid}

    @app.patch("/api/members/{member_id}")
    def patch_member(member_id: int, body: MemberPatch):
        with store.tx() as db:
            check_member(store.load_house(db), member_id, need_active=False)
            if body.share is not None:
                db.execute("UPDATE members SET share=? WHERE id=?", (body.share, member_id))
            if body.active is not None:
                # leaving keeps history: obligations before today stay, nothing accrues from today on
                db.execute("UPDATE members SET left_on=? WHERE id=?",
                           (None if body.active else clock().isoformat(), member_id))
                if not body.active:  # future pins and pending swaps no longer make sense
                    db.execute("DELETE FROM pins WHERE member_id=? AND day >= ?", (member_id, clock().isoformat()))
                    db.execute("UPDATE swaps SET status='declined' WHERE status='pending' AND "
                               "(from_member=? OR to_member=?)", (member_id, member_id))
        return {"ok": True}

    @app.post("/api/chores", status_code=201)
    def add_chore(body: ChoreIn):
        start = body.start or clock()
        with store.tx() as db:
            house = store.load_house(db)
            for mid in body.excluded:
                check_member(house, mid, need_active=False)
            try:
                cur = db.execute("INSERT INTO chores (name, minutes, every_days, start) VALUES (?, ?, ?, ?)",
                                 (body.name.strip(), body.minutes, body.every_days, start.isoformat()))
            except sqlite3.IntegrityError:
                raise _err(409, f"chore {body.name!r} already exists")
            db.executemany("INSERT INTO chore_exclusions VALUES (?, ?)",
                           [(cur.lastrowid, m) for m in set(body.excluded)])
        return {"id": cur.lastrowid}

    @app.delete("/api/chores/{chore_id}")
    def delete_chore(chore_id: int):
        with store.tx() as db:
            if db.execute("SELECT 1 FROM records WHERE chore_id=?", (chore_id,)).fetchone():
                raise _err(409, "chore has history; it cannot be deleted without rewriting the ledger")
            if not db.execute("DELETE FROM chores WHERE id=?", (chore_id,)).rowcount:
                raise _err(404, f"chore {chore_id} not found")
        return {"ok": True}

    @app.post("/api/aways", status_code=201)
    def add_away(body: AwayIn):
        if body.end < body.start:
            raise _err(422, "end must not be before start")
        with store.tx() as db:
            check_member(store.load_house(db), body.member_id, need_active=False)
            cur = db.execute("INSERT INTO aways (member_id, start, end) VALUES (?, ?, ?)",
                             (body.member_id, body.start.isoformat(), body.end.isoformat()))
            # pins that the trip makes impossible are dropped
            db.execute("DELETE FROM pins WHERE member_id=? AND day BETWEEN ? AND ?",
                       (body.member_id, body.start.isoformat(), body.end.isoformat()))
        return {"id": cur.lastrowid}

    @app.delete("/api/aways/{away_id}")
    def delete_away(away_id: int):
        with store.tx() as db:
            if not db.execute("DELETE FROM aways WHERE id=?", (away_id,)).rowcount:
                raise _err(404, f"away {away_id} not found")
        return {"ok": True}

    @app.post("/api/done")
    def mark_done(body: DoneIn):
        today = clock()
        if body.day > today:
            raise _err(422, "cannot complete a chore in the future")
        with store.tx() as db:
            house = store.load_house(db)
            check_occurrence(house, body.chore_id, body.day)
            assignee = planned_assignee(db, body.chore_id, body.day)
            doer = body.done_by if body.done_by is not None else assignee
            if doer is None:
                raise _err(422, "nobody is assigned; say who did it with done_by")
            check_member(house, doer)
            try:
                db.execute("INSERT INTO records VALUES (?, ?, ?, ?, ?)",
                           (body.chore_id, body.day.isoformat(), DONE, assignee, doer))
            except sqlite3.IntegrityError:
                raise _err(409, "already settled; undo it first")
        return {"ok": True, "done_by": doer}

    @app.post("/api/skip")
    def mark_skipped(body: SkipIn):
        if body.day > clock():
            raise _err(422, "cannot skip a chore in the future")
        with store.tx() as db:
            check_occurrence(store.load_house(db), body.chore_id, body.day)
            try:
                db.execute("INSERT INTO records VALUES (?, ?, ?, ?, NULL)",
                           (body.chore_id, body.day.isoformat(), SKIPPED,
                            planned_assignee(db, body.chore_id, body.day)))
            except sqlite3.IntegrityError:
                raise _err(409, "already settled; undo it first")
        return {"ok": True}

    @app.delete("/api/records/{chore_id}/{day}")
    def undo(chore_id: int, day: date):
        with store.tx() as db:
            if not db.execute("DELETE FROM records WHERE chore_id=? AND day=?",
                              (chore_id, day.isoformat())).rowcount:
                raise _err(404, "nothing to undo")
        return {"ok": True}

    @app.post("/api/swaps", status_code=201)
    def propose_swap(body: SwapIn):
        today = clock()
        if body.day < today:
            raise _err(422, "cannot swap a past chore")
        with store.tx() as db:
            house = store.load_house(db)
            chore = check_occurrence(house, body.chore_id, body.day)
            if db.execute("SELECT 1 FROM records WHERE chore_id=? AND day=?",
                          (body.chore_id, body.day.isoformat())).fetchone():
                raise _err(409, "already settled")
            frm = planned_assignee(db, body.chore_id, body.day)
            if frm is None:
                raise _err(409, "not in the current plan yet; load the plan first")
            if body.to_member == frm:
                raise _err(422, "cannot swap with yourself")
            to = check_member(house, body.to_member)
            if to.id not in eligible(house, chore, body.day):
                raise _err(409, f"{to.name} cannot do {chore.name} on {body.day}")
            cur = db.execute("INSERT INTO swaps (chore_id, day, from_member, to_member) VALUES (?, ?, ?, ?)",
                             (body.chore_id, body.day.isoformat(), frm, body.to_member))
        return {"id": cur.lastrowid, "from_member": frm}

    @app.post("/api/swaps/{swap_id}/accept")
    def accept_swap(swap_id: int):
        with store.tx() as db:
            s = db.execute("SELECT * FROM swaps WHERE id=?", (swap_id,)).fetchone()
            if not s:
                raise _err(404, "swap not found")
            if s["status"] != "pending":
                raise _err(409, f"swap is {s['status']}")
            house = store.load_house(db)
            day = date.fromisoformat(s["day"])
            if day < clock():
                raise _err(409, "swap expired")
            if s["to_member"] not in eligible(house, house.chore(s["chore_id"]), day):
                raise _err(409, "the receiving member can no longer take it")
            if planned_assignee(db, s["chore_id"], day) != s["from_member"]:
                raise _err(409, "the chore was reassigned since the swap was proposed")
            db.execute("INSERT OR REPLACE INTO pins VALUES (?, ?, ?)", (s["chore_id"], s["day"], s["to_member"]))
            db.execute("UPDATE swaps SET status='accepted' WHERE id=?", (swap_id,))
            db.execute("UPDATE swaps SET status='declined' WHERE status='pending' AND chore_id=? AND day=?",
                       (s["chore_id"], s["day"]))
        return {"ok": True}

    @app.post("/api/swaps/{swap_id}/decline")
    def decline_swap(swap_id: int):
        with store.tx() as db:
            if not db.execute("UPDATE swaps SET status='declined' WHERE id=? AND status='pending'",
                              (swap_id,)).rowcount:
                raise _err(404, "no pending swap with that id")
        return {"ok": True}

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    if WEB.exists():
        app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app


def _aways(store: Store):
    db = store.connect()
    try:
        return db.execute("SELECT * FROM aways ORDER BY start, id").fetchall()
    finally:
        db.close()
