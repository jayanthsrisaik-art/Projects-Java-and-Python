"""Synthetic rooftop-PV fleet with known faults and messy telemetry.

Produces four CSV files in an output directory:

* ``sites.csv``     - operator metadata (may be wrong: recorded azimuth errors)
* ``weather.csv``   - regional satellite-style irradiance + air temperature
* ``telemetry.csv`` - hourly AC energy per site, with gaps, duplicates,
                      night tare, conflicting re-sends and garbage rows
* ``truth.csv``     - per site-day ground truth: active fault cause and the true
                      fraction of energy lost to it (never used by the detector)

Hidden "truth" the operator does not know: per-site system losses, true
azimuth, a permanent horizon obstruction on some sites, incidence-angle
losses, local irradiance error, and the injected faults.
"""
from __future__ import annotations

import csv
import datetime as dt
import os
from dataclasses import dataclass

import numpy as np

from . import solar

START = dt.date(2025, 1, 1)
CAUSES = ("outage", "string_failure", "soiling", "shading", "derate")


@dataclass
class FleetConfig:
    seed: int = 0
    n_sites: int = 40
    n_regions: int = 4
    days: int = 365
    train_days: int = 120  # no faults are injected before this day
    fault_free_share: float = 0.3
    messy: bool = True


def _region_weather(rng, lat, days):
    """Hourly regional GHI and air temperature (days x 24)."""
    doy = np.arange(days)[:, None] + 1
    hours = np.arange(24)[None, :]
    elev, _ = solar.sun_position(doy, hours, lat)
    clear = solar.clear_sky_ghi(elev)
    z = np.zeros(days)
    for d in range(1, days):
        z[d] = 0.65 * z[d - 1] + rng.normal(0, 1.0)
    c_day = 0.25 + 0.75 / (1.0 + np.exp(-(1.4 * z + 1.3)))
    c = np.clip(c_day[:, None] * (1.0 + rng.normal(0, 0.12, (days, 24))), 0.05, 1.05)
    ghi = clear * c
    t_air = (
        15.0
        + 10.0 * np.sin(2 * np.pi * (doy - 110) / 365.0)
        + 5.0 * np.sin(2 * np.pi * (hours - 9) / 24.0)
        + (c_day[:, None] - 0.6) * 6.0
        + rng.normal(0, 1.0, (days, 24))
    )
    return ghi, t_air, elev, c_day


def _fault_plan(rng, cfg):
    """Return list of (cause, start_day, end_day_inclusive, params)."""
    faults = []
    if rng.random() < cfg.fault_free_share:
        return faults
    n = 1 if rng.random() < 0.6 else 2
    lo = cfg.train_days + 5
    for _ in range(n):
        cause = CAUSES[rng.integers(len(CAUSES))]
        for _try in range(20):
            start = int(rng.integers(lo, cfg.days - 20))
            if cause == "outage":
                length = int(rng.integers(1, 7))
                params = {}
            elif cause == "string_failure":
                length = int(rng.integers(10, 41))
                params = {"strings": int(rng.integers(3, 9))}
            elif cause == "soiling":
                length = int(rng.integers(40, 90))
                params = {"rate": float(rng.uniform(0.002, 0.006))}
            elif cause == "shading":
                length = cfg.days - start
                c = float(rng.uniform(215, 255))
                params = {"az_lo": c - 25, "az_hi": c + 25, "el_max": float(rng.uniform(25, 45)),
                          "beam": float(rng.uniform(0.1, 0.4))}
            else:  # derate
                length = int(rng.integers(10, 41))
                params = {"limit": float(rng.uniform(0.55, 0.85))}
            end = min(start + length - 1, cfg.days - 1)
            if all(end + 10 < s or start > e + 10 for _, s, e, _ in faults):
                faults.append((cause, start, end, params))
                break
    return faults


def generate(out_dir: str, cfg: FleetConfig) -> dict:
    rng = np.random.default_rng(cfg.seed)
    os.makedirs(out_dir, exist_ok=True)
    days = cfg.days
    doy = np.arange(days)[:, None] + 1
    hours = np.broadcast_to(np.arange(24)[None, :], (days, 24))
    dates = [START + dt.timedelta(days=d) for d in range(days)]

    regions = []
    for r in range(cfg.n_regions):
        lat = float(rng.uniform(32.0, 41.0))
        ghi, t_air, elev, _ = _region_weather(rng, lat, days)
        regions.append({"id": f"R{r + 1}", "lat": lat, "ghi": ghi, "t_air": t_air, "elev": elev})

    with open(os.path.join(out_dir, "weather.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["region", "ts", "ghi_wm2", "t_air_c"])
        for reg in regions:
            for d in range(days):
                for h in range(24):
                    if reg["elev"][d, h] > -5:
                        w.writerow([reg["id"], f"{dates[d].isoformat()}T{h:02d}:00",
                                    f"{reg['ghi'][d, h]:.1f}", f"{reg['t_air'][d, h]:.1f}"])

    site_rows, tele_rows, truth_rows = [], [], []
    for s in range(cfg.n_sites):
        reg = regions[s % cfg.n_regions]
        sid = f"S{s + 1:03d}"
        lat = reg["lat"] + float(rng.normal(0, 0.3))
        dc_kw = round(float(rng.uniform(4.0, 12.0)), 2)
        ac_kw = round(dc_kw / float(rng.uniform(1.1, 1.35)), 2)
        tilt = float(rng.uniform(10, 35))
        true_az = float(np.clip(rng.normal(180, 35), 100, 260))
        meta_az = true_az + (float(rng.choice([-1, 1]) * rng.uniform(20, 40)) if rng.random() < 0.25 else 0.0)
        loss = float(rng.uniform(0.80, 0.92))
        horizon = rng.random() < 0.2  # permanent obstruction low in the east
        site_rows.append([sid, reg["id"], f"{lat:.3f}", dc_kw, ac_kw, f"{tilt:.1f}", f"{meta_az:.1f}"])

        elev, az = solar.sun_position(doy, hours, lat)
        # local irradiance differs from the regional (satellite-style) feed:
        # a per-day bias plus hourly scatter
        local = 1.0 + rng.normal(0, 0.03, (days, 1)) + rng.normal(0, 0.08, (days, 24))
        ghi = reg["ghi"] * np.clip(local, 0.6, 1.4)
        beam = np.ones((days, 24))
        if horizon:
            beam = np.where((elev < 18) & (az > 60) & (az < 130), 0.25, 1.0)
        # slow degradation, 0.6 %/year
        degr = (1.0 - 0.006 * np.arange(days) / 365.0)[:, None]

        def run(beam_f, dc_f, ac_f):
            p = solar.poa(ghi, elev, az, doy, tilt, true_az, beam_factor=beam_f, iam=True)
            return solar.ac_power(p, reg["t_air"], dc_kw, ac_kw, loss=loss, dc_factor=dc_f * degr,
                                  ac_limit_factor=ac_f)

        healthy = run(beam, 1.0, 1.0)
        dc_f = np.ones((days, 24))
        ac_f = np.ones((days, 24))
        beam_f = beam.copy()
        zero = np.zeros((days, 24), dtype=bool)
        cause_day = [""] * days
        faults = _fault_plan(rng, cfg)
        for cause, a, b, p in faults:
            for d in range(a, b + 1):
                cause_day[d] = cause
            if cause == "outage":
                zero[a:b + 1] = True
            elif cause == "string_failure":
                dc_f[a:b + 1] *= 1.0 - 1.0 / p["strings"]
            elif cause == "soiling":
                ramp = np.minimum(p["rate"] * (np.arange(a, b + 1) - a + 1), 0.30)
                dc_f[a:b + 1] *= (1.0 - ramp)[:, None]
            elif cause == "shading":
                m = (elev[a:b + 1] < p["el_max"]) & (az[a:b + 1] > p["az_lo"]) & (az[a:b + 1] < p["az_hi"])
                beam_f[a:b + 1] = np.where(m, beam_f[a:b + 1] * p["beam"], beam_f[a:b + 1])
            elif cause == "derate":
                ac_f[a:b + 1] *= p["limit"]
        actual = run(beam_f, dc_f, ac_f)
        actual[zero] = 0.0

        for d in range(days):
            he, ae = healthy[d].sum(), actual[d].sum()
            lost = 0.0 if he <= 0 else max(0.0, 1.0 - ae / he)
            truth_rows.append([sid, dates[d].isoformat(), cause_day[d], f"{lost:.4f}"])

        # telemetry, with comms gaps (rows missing, NOT zeros)
        gap = np.zeros(days, dtype=bool)
        if cfg.messy and rng.random() < 0.3:
            g0 = int(rng.integers(cfg.train_days, days - 5))
            gap[g0:g0 + int(rng.integers(1, 5))] = True
        for d in range(days):
            if gap[d]:
                continue
            for h in range(24):
                if elev[d, h] < -4:
                    continue
                if cfg.messy and rng.random() < 0.02:
                    continue  # dropped reading
                val = actual[d, h]
                if elev[d, h] <= 0:
                    val = -0.01 if cfg.messy else 0.0  # inverter self-consumption at night
                ts = f"{dates[d].isoformat()}T{h:02d}:00"
                tele_rows.append([sid, ts, f"{val:.3f}"])
                if cfg.messy and rng.random() < 0.004:
                    tele_rows.append([sid, ts, f"{val:.3f}"])  # exact duplicate re-send
                if cfg.messy and val > 0.2 and rng.random() < 0.0005:
                    tele_rows.append([sid, ts, f"{val * 1.5:.3f}"])  # conflicting re-send
    if cfg.messy:
        tele_rows.append(["S001", "2025-13-01T10:00", "1.0"])
        tele_rows.append(["S002", f"{dates[min(130, days - 1)].isoformat()}T12:00", "n/a"])
        tele_rows.append(["S003", f"{dates[min(140, days - 1)].isoformat()}T12:00", "999"])
        tele_rows.append(["S999", f"{dates[0].isoformat()}T12:00", "1.0"])

    order = rng.permutation(len(tele_rows)) if cfg.messy else np.arange(len(tele_rows))
    with open(os.path.join(out_dir, "telemetry.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["site_id", "ts", "ac_kwh"])
        for i in order:
            w.writerow(tele_rows[i])
    with open(os.path.join(out_dir, "sites.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["site_id", "region", "lat", "dc_kw", "ac_kw", "tilt_deg", "azimuth_deg"])
        w.writerows(site_rows)
    with open(os.path.join(out_dir, "truth.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["site_id", "date", "cause", "loss"])
        w.writerows(truth_rows)
    return {"sites": len(site_rows), "telemetry_rows": len(tele_rows), "days": days,
            "train_end": dates[cfg.train_days].isoformat() if cfg.train_days < days else None}


def train_end_date(cfg: FleetConfig) -> str:
    return (START + dt.timedelta(days=cfg.train_days)).isoformat()
