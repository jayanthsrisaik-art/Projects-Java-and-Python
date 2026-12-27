"""Small, vectorised solar geometry and PV performance model.

Everything works on numpy arrays and uses local *solar* time (timestamps are
hour-starting, evaluated at mid-hour). The model is deliberately simple
(Haurwitz clear sky, Erbs decomposition, isotropic transposition, linear
temperature derate, hard inverter clipping) - good enough to show what a
physics prior gets right and where a learned correction helps.
"""
from __future__ import annotations

import numpy as np

DEG = np.pi / 180.0
TEMP_COEFF = -0.004  # per degC, typical crystalline silicon
INVERTER_EFF = 0.96
DEFAULT_LOSS = 0.86  # wiring, mismatch, soiling allowance... (PVWatts-like)
ALBEDO = 0.2


def sun_position(day_of_year, hour, lat_deg):
    """Return (elevation_deg, azimuth_deg_from_north) at mid-hour solar time."""
    n = np.asarray(day_of_year, dtype=float)
    t = np.asarray(hour, dtype=float) + 0.5
    phi = np.asarray(lat_deg, dtype=float) * DEG
    decl = 23.45 * DEG * np.sin(2 * np.pi * (284 + n) / 365.0)
    omega = 15.0 * DEG * (t - 12.0)
    cosz = np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.cos(omega)
    cosz = np.clip(cosz, -1.0, 1.0)
    elev = 90.0 - np.arccos(cosz) / DEG
    az_south = np.arctan2(np.sin(omega), np.cos(omega) * np.sin(phi) - np.tan(decl) * np.cos(phi))
    az = (az_south / DEG + 180.0) % 360.0
    return elev, az


def extraterrestrial(day_of_year):
    n = np.asarray(day_of_year, dtype=float)
    return 1367.0 * (1.0 + 0.033 * np.cos(2 * np.pi * n / 365.0))


def clear_sky_ghi(elev_deg):
    """Haurwitz clear-sky global horizontal irradiance (W/m2)."""
    cosz = np.sin(np.clip(np.asarray(elev_deg, dtype=float), 0.0, 90.0) * DEG)
    out = np.zeros_like(cosz)
    up = cosz > 0.01
    out[up] = 1098.0 * cosz[up] * np.exp(-0.057 / cosz[up])
    return out


def clearness_index(ghi, elev_deg, day_of_year):
    cosz = np.sin(np.clip(np.asarray(elev_deg, dtype=float), 0.0, 90.0) * DEG)
    denom = extraterrestrial(day_of_year) * cosz
    kt = np.where(denom > 10.0, np.asarray(ghi, dtype=float) / np.maximum(denom, 1e-9), 0.0)
    return np.clip(kt, 0.0, 1.2)


def erbs(ghi, elev_deg, day_of_year):
    """Split GHI into (dni, dhi) with the Erbs diffuse-fraction correlation."""
    ghi = np.asarray(ghi, dtype=float)
    kt = clearness_index(ghi, elev_deg, day_of_year)
    df = np.where(
        kt <= 0.22,
        1.0 - 0.09 * kt,
        np.where(kt <= 0.80, 0.9511 - 0.1604 * kt + 4.388 * kt**2 - 16.638 * kt**3 + 12.336 * kt**4, 0.165),
    )
    dhi = df * ghi
    cosz = np.sin(np.clip(np.asarray(elev_deg, dtype=float), 0.0, 90.0) * DEG)
    low = np.asarray(elev_deg) < 5.0
    dni = np.where(low, 0.0, (ghi - dhi) / np.maximum(cosz, 0.087))
    dhi = np.where(low, ghi, dhi)
    return dni, dhi


def cos_aoi(elev_deg, az_deg, tilt_deg, panel_az_deg):
    zen = (90.0 - np.asarray(elev_deg, dtype=float)) * DEG
    tilt = np.asarray(tilt_deg, dtype=float) * DEG
    return np.cos(zen) * np.cos(tilt) + np.sin(zen) * np.sin(tilt) * np.cos(
        (np.asarray(az_deg, dtype=float) - np.asarray(panel_az_deg, dtype=float)) * DEG
    )


def poa(ghi, elev_deg, az_deg, day_of_year, tilt_deg, panel_az_deg, beam_factor=1.0, iam=False):
    """Plane-of-array irradiance (isotropic sky). ``beam_factor`` scales the
    direct component (used to simulate shading); ``iam`` applies an ASHRAE
    incidence-angle modifier (the simulator's "truth" has it, the prior does not)."""
    dni, dhi = erbs(ghi, elev_deg, day_of_year)
    c = np.clip(cos_aoi(elev_deg, az_deg, tilt_deg, panel_az_deg), 0.0, 1.0)
    beam = dni * c * beam_factor
    if iam:
        mod = np.where(c > 0.05, 1.0 - 0.05 * (1.0 / np.maximum(c, 0.05) - 1.0), 0.0)
        beam = beam * np.clip(mod, 0.0, 1.0)
    tilt = np.asarray(tilt_deg, dtype=float) * DEG
    sky = dhi * (1.0 + np.cos(tilt)) / 2.0
    ground = np.asarray(ghi, dtype=float) * ALBEDO * (1.0 - np.cos(tilt)) / 2.0
    return np.maximum(beam + sky + ground, 0.0)


def cell_temp(t_air, poa_wm2):
    return np.asarray(t_air, dtype=float) + np.asarray(poa_wm2, dtype=float) / 800.0 * 25.0


def ac_power(poa_wm2, t_air, dc_kw, ac_kw, loss=DEFAULT_LOSS, dc_factor=1.0, ac_limit_factor=1.0):
    """AC power (kW) = clipped(DC * inverter efficiency)."""
    tc = cell_temp(t_air, poa_wm2)
    dc = np.asarray(dc_kw) * np.asarray(poa_wm2) / 1000.0 * (1.0 + TEMP_COEFF * (tc - 25.0)) * loss * dc_factor
    return np.clip(dc * INVERTER_EFF, 0.0, np.asarray(ac_kw) * ac_limit_factor)
