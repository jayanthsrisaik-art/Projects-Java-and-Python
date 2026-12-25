"""Command line: plan from a JSON house file, seed a database, run the benchmark, serve."""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from .core import DONE, PLANNERS, Away, Chore, House, Member, Record, ledger, project


def load_house_file(path: str) -> tuple[House, list[Record], dict]:
    spec = json.loads(Path(path).read_text())
    def opt_date(v):
        return date.fromisoformat(v) if v else None

    members = [Member(i + 1, m["name"], float(m.get("share", 1.0)), opt_date(m.get("joined")), opt_date(m.get("left")))
               for i, m in enumerate(spec["members"])]
    ids = {m.name: m.id for m in members}

    def mid(name: str) -> int:
        if name not in ids:
            raise SystemExit(f"unknown member {name!r} in {path}")
        return ids[name]

    chores = [Chore(i + 1, c["name"], int(c["minutes"]), int(c["every_days"]), date.fromisoformat(c["start"]),
                    frozenset(mid(n) for n in c.get("excluded", [])))
              for i, c in enumerate(spec["chores"])]
    cids = {c.name: c.id for c in chores}
    aways = [Away(mid(a["member"]), date.fromisoformat(a["start"]), date.fromisoformat(a["end"]))
             for a in spec.get("aways", [])]
    house = House(members, chores, aways)
    records = []
    for h in spec.get("history", []):
        status = h.get("status", DONE)
        records.append(Record(cids[h["chore"]], date.fromisoformat(h["day"]), status,
                              None, mid(h["done_by"]) if status == DONE else None))
    pins = {(cids[p["chore"]], date.fromisoformat(p["day"])): mid(p["member"]) for p in spec.get("pins", [])}
    return house, records, pins


def format_plan(house: House, records, plan) -> str:
    names = {m.id: m.name for m in house.members}
    lines = ["day         chore                 min  assignee"]
    for a in plan:
        who = names.get(a.assignee, "-") + (" (pinned)" if a.pinned else "") + (f" [{a.note}]" if a.note else "")
        lines.append(f"{a.day.isoformat()}  {house.chore(a.chore_id).name:<20} {a.minutes:>4}  {who}")
    now, proj = ledger(house, records), project(house, records, plan)
    lines += ["", "member  share   balance now   projected after plan"]
    for m in house.members:
        lines.append(f"{m.name:<7} {m.share:>5.2f}  {now.balance[m.id]:>12.1f}  {proj.balance[m.id]:>22.1f}")
    return "\n".join(lines) + "\n"


def seed_db(house: House, records: list[Record], pins: dict, db_path: str) -> None:
    from .store import Store

    store = Store(db_path)
    with store.tx() as db:
        if db.execute("SELECT 1 FROM members").fetchone():
            raise SystemExit(f"{db_path} already has data")
        for m in house.members:
            db.execute("INSERT INTO members VALUES (?, ?, ?, ?, ?)", (m.id, m.name, m.share,
                       m.joined and m.joined.isoformat(), m.left and m.left.isoformat()))
        for c in house.chores:
            db.execute("INSERT INTO chores VALUES (?, ?, ?, ?, ?)",
                       (c.id, c.name, c.minutes, c.every_days, c.start.isoformat()))
            db.executemany("INSERT INTO chore_exclusions VALUES (?, ?)", [(c.id, x) for x in c.excluded])
        for a in house.aways:
            db.execute("INSERT INTO aways (member_id, start, end) VALUES (?, ?, ?)",
                       (a.member_id, a.start.isoformat(), a.end.isoformat()))
        for r in records:
            db.execute("INSERT INTO records VALUES (?, ?, ?, ?, ?)",
                       (r.chore_id, r.day.isoformat(), r.status, r.assignee, r.done_by))
        for (cid, day), who in pins.items():
            db.execute("INSERT INTO pins VALUES (?, ?, ?)", (cid, day.isoformat(), who))


def parse_seeds(text: str) -> list[int]:
    if "-" in text:
        a, b = text.split("-")
        return list(range(int(a), int(b) + 1))
    return [int(x) for x in text.split(",")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="chorewheel")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print a plan for a JSON house file")
    p.add_argument("house")
    p.add_argument("--today", type=date.fromisoformat, required=True)
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--planner", choices=sorted(PLANNERS), default="balanced")
    s = sub.add_parser("seed", help="load a JSON house file into a new SQLite database")
    s.add_argument("house")
    s.add_argument("--db", required=True)
    b = sub.add_parser("bench", help="simulate planners and print a markdown report")
    b.add_argument("--seeds", default="1-5")
    b.add_argument("--weeks", type=int, default=26)
    b.add_argument("--out")
    v = sub.add_parser("serve", help="run the API and web UI")
    v.add_argument("--db", default="chorewheel.db")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.add_argument("--today", type=date.fromisoformat, help="pin the clock (demos and e2e tests)")
    args = ap.parse_args(argv)

    if args.cmd == "plan":
        house, records, pins = load_house_file(args.house)
        plan = PLANNERS[args.planner](house, records, args.today, args.days, pins=pins)
        print(format_plan(house, records, plan), end="")
    elif args.cmd == "seed":
        house, records, pins = load_house_file(args.house)
        seed_db(house, records, pins, args.db)
        print(f"seeded {args.db}: {len(house.members)} members, {len(house.chores)} chores, {len(records)} records")
    elif args.cmd == "bench":
        from .bench import report

        text = report(parse_seeds(args.seeds), args.weeks)
        if args.out:
            Path(args.out).write_text(text)
        print(text, end="")
    elif args.cmd == "serve":
        import uvicorn

        from .api import create_app

        clock = (lambda: args.today) if args.today else date.today
        uvicorn.run(create_app(args.db, clock=clock), host=args.host, port=args.port)
    return 0
