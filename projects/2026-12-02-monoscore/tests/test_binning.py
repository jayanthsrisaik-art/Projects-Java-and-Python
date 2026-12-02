import numpy as np
import pytest

from monoscore.binning import MonotoneBinner


def noisy(direction, n=5000, seed=0, missing=0.0):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=n)
    # weak monotone signal + a deliberate non-monotone wiggle the binner must smooth away
    logit = -2 + 0.6 * direction * x + 0.8 * np.sin(4 * x)
    y = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(int)
    x[rng.random(n) < missing] = np.nan
    return x, y


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("seed", range(5))
def test_woe_is_strictly_monotone_in_declared_direction(direction, seed):
    x, y = noisy(direction, seed=seed)
    b = MonotoneBinner("x", direction).fit(x, y)
    assert b.is_monotone()
    w = np.asarray(b.woe)
    assert np.all(np.diff(w) < 0) if direction == 1 else np.all(np.diff(w) > 0)
    # and the transform is monotone on a dense sweep
    sweep = b.transform(np.linspace(-5, 5, 400))
    assert np.all(-direction * np.diff(sweep) >= 0)


def test_monotone_even_against_the_data():
    # the data say risk falls with x, the contract says it rises: result collapses, never flips
    x, y = noisy(-1, seed=1)
    b = MonotoneBinner("x", +1).fit(x, y)
    assert b.is_monotone()
    assert len(b.woe) <= 2


def test_min_bin_size_and_counts_add_up():
    x, y = noisy(1, n=4000, missing=0.0)
    b = MonotoneBinner("x", 1, max_bins=20, min_bin_frac=0.08).fit(x, y)
    assert min(b.counts) >= 0.08 * 4000
    assert sum(b.counts) == 4000 and sum(b.bads) == y.sum()


def test_missing_gets_own_bin_when_common_else_riskiest():
    x, y = noisy(1, n=4000, missing=0.10)
    b = MonotoneBinner("x", 1).fit(x, y)
    assert b.missing_policy == "own_bin" and b.missing_count == np.isnan(x).sum()
    x2, y2 = noisy(1, n=4000, missing=0.01)
    b2 = MonotoneBinner("x", 1).fit(x2, y2)
    assert b2.missing_policy == "riskiest_bin" and b2.missing_woe == min(b2.woe)
    assert b2.transform([np.nan])[0] == min(b2.woe)


def test_out_of_range_values_use_edge_bins_and_roundtrip():
    x, y = noisy(1)
    b = MonotoneBinner("x", 1).fit(x, y)
    assert b.transform([-1e9])[0] == b.woe[0]
    assert b.transform([1e9])[0] == b.woe[-1]
    b2 = MonotoneBinner.from_dict(b.to_dict())
    probe = np.array([-3, -0.5, 0, 0.7, 2, np.nan])
    assert np.array_equal(b.transform(probe), b2.transform(probe))


def test_bin_boundaries_are_right_closed():
    x = np.repeat(np.arange(10.0), 100)
    y = (x >= 5).astype(int)
    b = MonotoneBinner("x", 1, min_bin_frac=0.0).fit(x, y)
    for c in b.cuts:
        assert b.bin_index([c])[0] == b.bin_index([c - 1e-9])[0]


def test_rejects_bad_direction_and_all_missing():
    with pytest.raises(ValueError):
        MonotoneBinner("x", 0).fit([1.0, 2.0], [0, 1])
    with pytest.raises(ValueError, match="no non-missing"):
        MonotoneBinner("x", 1).fit([np.nan, np.nan], [0, 1])
