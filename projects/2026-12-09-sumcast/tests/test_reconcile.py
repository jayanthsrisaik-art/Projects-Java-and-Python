import numpy as np
import pytest

from sumcast.reconcile import (
    METHODS,
    Reconciler,
    coherence_gap,
    historical_proportions,
    shrink_covariance,
)

rng = np.random.default_rng(0)


def _residuals(hier, n=400, corr=0.0):
    common = rng.normal(size=(n, 1))
    e = np.sqrt(corr) * common + np.sqrt(1 - corr) * rng.normal(size=(n, hier.n_bottom))
    e = e * rng.uniform(1, 5, hier.n_bottom)
    # aggregate residuals carry their own extra noise, as real base models do
    return hier.aggregate(e) + rng.normal(scale=0.5, size=(n, hier.n_nodes))


def _fitted(hier, method):
    hist = rng.uniform(5, 50, size=(100, hier.n_bottom))
    return Reconciler(hier, method).fit(_residuals(hier), hist)


@pytest.mark.parametrize("method", [m for m in METHODS if m != "base"])
def test_every_method_returns_coherent_forecasts(hier, method):
    base = rng.uniform(0, 100, size=(14, hier.n_nodes))  # deliberately incoherent
    assert coherence_gap(base, hier) > 0.01
    out = _fitted(hier, method).apply(base)
    assert out.shape == base.shape
    assert coherence_gap(out, hier) < 1e-10


@pytest.mark.parametrize("method", ["ols", "wls_struct", "wls_var", "mint_shrink", "mint_sample"])
def test_projections_leave_coherent_forecasts_unchanged(hier, method):
    coherent = hier.aggregate(rng.uniform(0, 50, size=(7, hier.n_bottom)))
    np.testing.assert_allclose(_fitted(hier, method).apply(coherent), coherent, rtol=1e-9)


def test_bottom_up_keeps_store_forecasts(hier):
    base = rng.uniform(0, 100, size=(3, hier.n_nodes))
    out = _fitted(hier, "bottom_up").apply(base)
    np.testing.assert_allclose(out[:, -hier.n_bottom :], base[:, -hier.n_bottom :])


def test_top_down_keeps_total_and_uses_average_shares(hier):
    hist = np.array([[1.0, 1, 1, 1, 6], [3.0, 1, 1, 1, 4]])  # shares (.1,.1,.1,.1,.6),(.3,.1,.1,.1,.4)
    p = historical_proportions(hist)
    np.testing.assert_allclose(p, [0.2, 0.1, 0.1, 0.1, 0.5])
    base = rng.uniform(0, 100, size=(4, hier.n_nodes))
    out = Reconciler(hier, "top_down").fit(bottom_history=hist).apply(base)
    np.testing.assert_allclose(out[:, 0], base[:, 0])
    np.testing.assert_allclose(out[:, -5:], base[:, :1] * p)


def test_ols_is_mint_with_identity_covariance(hier):
    """MinT with W = I must be the OLS projection."""
    base = rng.uniform(0, 100, size=(5, hier.n_nodes))
    s = hier.summing_matrix()
    expected = base @ (s @ np.linalg.inv(s.T @ s) @ s.T).T
    np.testing.assert_allclose(_fitted(hier, "ols").apply(base), expected)


def test_mint_trusts_low_variance_series(hier):
    """If the total's base forecast is nearly error-free, MinT should almost keep it."""
    n = 500
    e = hier.aggregate(rng.normal(scale=10, size=(n, hier.n_bottom)))
    e[:, 0] = rng.normal(scale=0.01, size=n)  # total forecast errors tiny and independent
    base = hier.aggregate(rng.uniform(10, 20, size=(1, hier.n_bottom)))
    base[0, 0] += 30.0  # total disagrees with the stores by 30
    out = Reconciler(hier, "mint_shrink").fit(e).apply(base)
    assert abs(out[0, 0] - base[0, 0]) < 0.5
    out_bu = Reconciler(hier, "bottom_up").fit().apply(base)
    assert abs(out_bu[0, 0] - base[0, 0]) == pytest.approx(30.0)


def test_shrinkage_intensity_tracks_correlation(hier):
    indep = rng.normal(size=(2000, 6))
    w, lam_indep = shrink_covariance(indep)
    assert lam_indep > 0.5
    z = rng.normal(size=(2000, 1))
    corr = z + 0.3 * rng.normal(size=(2000, 6))
    _, lam_corr = shrink_covariance(corr)
    assert lam_corr < 0.05
    assert np.all(np.linalg.eigvalsh(w) > 0)


def test_mint_sample_rejects_singular_covariance(hier):
    e = hier.aggregate(rng.normal(size=(200, hier.n_bottom)))  # exactly coherent errors
    with pytest.raises(np.linalg.LinAlgError, match="singular"):
        Reconciler(hier, "mint_sample").fit(e)
    # shrinkage still works on the same residuals
    Reconciler(hier, "mint_shrink").fit(e)


def test_nonnegative_option_clips_stores_and_stays_coherent(hier):
    base = np.zeros((1, hier.n_nodes))
    base[0, 1] = -200.0  # region a forecast far below zero drags its stores negative
    rec = _fitted(hier, "ols")
    raw = rec.apply(base)
    assert raw.min() < 0
    out = rec.apply(base, nonnegative=True)
    assert out.min() >= 0
    assert coherence_gap(out, hier) < 1e-10


def test_unknown_method_and_missing_inputs(hier):
    with pytest.raises(ValueError, match="unknown method"):
        Reconciler(hier, "magic")
    with pytest.raises(ValueError, match="residuals"):
        Reconciler(hier, "mint_shrink").fit()
    with pytest.raises(ValueError, match="bottom-level history"):
        Reconciler(hier, "top_down").fit()
