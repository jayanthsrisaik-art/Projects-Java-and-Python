"""Deterministic synthetic probe log with known ground-truth incidents.

Scenario (UTC, window 2026-03-31T18:00 -> 2026-04-01T10:00, 60 s probes from
three regions per service):

checkout
  * 19:10-19:25  all regions fail              -> incident
  * 20:00-21:00  eu-west flaky (50% failures)  -> no incident (quorum)
  * ~21:30       one failed probe per region   -> blip, debounced away
  * 22:00-23:00  us-east agent silent          -> still up (2 of 3 report)
  * 23:50-00:20  all regions fail              -> incident crossing day + month
  * 02:00-02:30  maintenance; failures inside  -> excluded from SLA
  * 03:00-03:20  us-east and eu-west silent    -> unknown
search
  * 06:00-06:40  us-east and eu-west fail      -> incident (2 of 3)
  * 07:00-08:00  ap-south alone fails          -> no incident

Dirty data: duplicated rows, one conflicting duplicate, rows written with a
+05:30 offset, out-of-order rows and a handful of malformed rows.
"""

from __future__ import annotations

import csv
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .timeparse import fmt_ts, parse_ts

START = "2026-03-31T18:00:00Z"
END = "2026-04-01T10:00:00Z"
REGIONS = ("us-east", "eu-west", "ap-south")
OFFSETS = {"us-east": 5, "eu-west": 25, "ap-south": 45}
IST = timezone(timedelta(hours=5, minutes=30))


def _t(hhmm: str, day: int) -> int:
    return parse_ts(f"2026-{'03-31' if day == 0 else '04-01'}T{hhmm}:00Z")


# (service, regions, start, end, kind, param)
EVENTS = [
    ("checkout", REGIONS, _t("19:10", 0), _t("19:25", 0), "fail", 1.0),
    ("checkout", ("eu-west",), _t("20:00", 0), _t("21:00", 0), "fail", 0.5),
    ("checkout", REGIONS, _t("21:30", 0), _t("21:31", 0), "fail", 1.0),
    ("checkout", ("us-east",), _t("22:00", 0), _t("23:00", 0), "dark", 1.0),
    ("checkout", REGIONS, _t("23:50", 0), _t("00:20", 1), "fail", 1.0),
    ("checkout", REGIONS, _t("02:05", 1), _t("02:20", 1), "fail", 1.0),
    ("checkout", ("us-east", "eu-west"), _t("03:00", 1), _t("03:20", 1), "dark", 1.0),
    ("search", ("us-east", "eu-west"), _t("06:00", 1), _t("06:40", 1), "fail", 1.0),
    ("search", ("ap-south",), _t("07:00", 1), _t("08:00", 1), "fail", 1.0),
]
MAINTENANCE = [("checkout", "2026-04-01T02:00:00Z", "2026-04-01T02:30:00Z")]
TRUTH_INCIDENTS = [
    ("checkout", "2026-03-31T19:10:00Z", "2026-03-31T19:25:00Z"),
    ("checkout", "2026-03-31T23:50:00Z", "2026-04-01T00:20:00Z"),
    ("search", "2026-04-01T06:00:00Z", "2026-04-01T06:40:00Z"),
]
TRUTH_UNKNOWN = [("checkout", "2026-04-01T03:00:00Z", "2026-04-01T03:20:00Z")]


def generate_rows(seed: int = 7) -> list[list[str]]:
    rng = random.Random(seed)
    start, end = parse_ts(START), parse_ts(END)
    rows: list[list[str]] = []
    for service in ("checkout", "search"):
        for region in REGIONS:
            t = start + OFFSETS[region]
            while t < end:
                ts = t + rng.randint(-3, 3)
                ok, dark = True, False
                for svc, regs, s, e, kind, p in EVENTS:
                    if svc == service and region in regs and s <= ts < e:
                        if kind == "dark":
                            dark = True
                        elif rng.random() < p:
                            ok = False
                if not dark:
                    latency = rng.gauss(80, 15) if ok else rng.choice([0.0, 5000.0])
                    if region == "ap-south" and rng.random() < 0.3:
                        stamp = datetime.fromtimestamp(ts, IST).isoformat()
                    else:
                        stamp = fmt_ts(ts)
                    rows.append([stamp, service, region, "1" if ok else "0", f"{max(latency, 1.0):.1f}"])
                t += 60
    # duplicates (exact copies) and one conflicting duplicate inside up time
    for row in rng.sample(rows, k=len(rows) // 100):
        rows.append(list(row))
    victim = next(r for r in rows if r[1] == "search" and r[2] == "us-east" and r[3] == "1"
                  and parse_ts(r[0]) > _t("09:00", 1))
    rows.append([victim[0], victim[1], victim[2], "0", "5000.0"])
    # mild disorder: swap ~2% of rows with a nearby neighbour
    for _ in range(len(rows) // 50):
        i = rng.randrange(len(rows) - 5)
        j = i + rng.randint(1, 5)
        rows[i], rows[j] = rows[j], rows[i]
    rows.extend([
        ["2026-03-31 20:00:00", "checkout", "us-east", "1", "80.0"],      # naive timestamp
        ["not-a-time", "checkout", "eu-west", "1", "80.0"],
        ["2026-03-31T20:00:05Z", "checkout", "mars-1", "1", "80.0"],      # unknown region
        ["2026-03-31T20:00:05Z", "payments", "us-east", "1", "80.0"],     # unknown service
        ["2026-03-31T20:00:05Z", "search", "us-east", "maybe", "80.0"],   # bad status
    ])
    return rows


def config_dict() -> dict:
    return {
        "window": {"start": START, "end": END},
        "stale_after_s": 150,
        "min_down_s": 90,
        "incident_merge_s": 300,
        "unknown_policy": "exclude",
        "services": {
            "checkout": {"regions": list(REGIONS), "quorum": 2, "target": 0.999},
            "search": {"regions": list(REGIONS), "quorum": 2, "target": 0.995},
        },
    }


def write_sample(out_dir: str | Path, seed: int = 7) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / "probes.csv", out / "maintenance.csv", out / "config.json", out / "truth.json"]
    with open(paths[0], "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["ts", "service", "region", "ok", "latency_ms"])
        w.writerows(generate_rows(seed))
    with open(paths[1], "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["service", "start", "end"])
        w.writerows(MAINTENANCE)
    paths[2].write_text(json.dumps(config_dict(), indent=2) + "\n", encoding="utf-8")
    truth = {
        "incidents": [{"service": s, "start": a, "end": b} for s, a, b in TRUTH_INCIDENTS],
        "unknown": [{"service": s, "start": a, "end": b} for s, a, b in TRUTH_UNKNOWN],
        "maintenance": [{"service": s, "start": a, "end": b} for s, a, b in MAINTENANCE],
    }
    paths[3].write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
    return paths
