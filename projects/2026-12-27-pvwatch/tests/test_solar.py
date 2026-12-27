import numpy as np
import pytest

from pvwatch import solar


def test_equinox_noon_elevation_and_azimuth():
    # day 80 ~ March equinox; 11:00 hour-start -> 11:30 mid-hour, close to noon
    elev, az = solar.sun_position(80, 11.5, 35.0)
    assert elev == pytest.approx(90 - 35, abs=1.5)
    assert az == pytest.approx(180, abs=2)


def test_morning_sun_is_east_and_afternoon_west():
    _, az_am = solar.sun_position(172, 8, 40.0)
    _, az_pm = solar.sun_position(172, 15, 40.0)
    assert az_am < 180 < az_pm


def test_clear_sky_zero_at_night_and_positive_by_day():
    assert solar.clear_sky_ghi(np.array([-10.0]))[0] == 0.0
    assert 800 < solar.clear_sky_ghi(np.array([60.0]))[0] < 1000


def test_flat_panel_poa_equals_ghi():
    ghi = np.array([200.0, 500.0, 800.0])
    elev = np.array([20.0, 40.0, 60.0])
    out = solar.poa(ghi, elev, np.full(3, 180.0), np.full(3, 172), 0.0, 180.0)
    assert np.allclose(out, ghi, rtol=0.02)


def test_south_panel_beats_north_panel_at_noon():
    args = (np.array([700.0]), np.array([50.0]), np.array([180.0]), np.array([172]), 30.0)
    assert solar.poa(*args, 180.0)[0] > solar.poa(*args, 0.0)[0]


def test_ac_power_clips_at_inverter_rating():
    p = solar.ac_power(np.array([1000.0, 1100.0]), np.array([10.0, 10.0]), dc_kw=10.0, ac_kw=7.0)
    assert np.all(p <= 7.0) and p[0] == pytest.approx(7.0)
    assert solar.ac_power(np.array([1000.0]), np.array([10.0]), 10.0, 7.0, ac_limit_factor=0.5)[0] == pytest.approx(3.5)


def test_hot_cells_produce_less():
    cold = solar.ac_power(np.array([600.0]), np.array([0.0]), 10.0, 10.0)[0]
    hot = solar.ac_power(np.array([600.0]), np.array([40.0]), 10.0, 10.0)[0]
    assert hot < cold
