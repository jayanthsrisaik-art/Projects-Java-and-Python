import numpy as np

from monoscore.data import generate, time_split, true_penalties
from monoscore.models import GBM, RawLogit, ScorecardModel


def test_time_split_is_strictly_ordered():
    train, test = time_split(generate(3000, seed=1))
    assert train["application_month"].max() < test["application_month"].min()
    assert len(train) + len(test) == 3000


def test_models_ignore_post_origination_and_target_columns():
    train, test = time_split(generate(4000, seed=2))
    y = train["default_12m"].to_numpy()
    scrambled = train.copy()
    rng = np.random.default_rng(0)
    scrambled["collections_calls_90d"] = rng.permutation(scrambled["collections_calls_90d"].to_numpy())
    scrambled["default_12m"] = 0  # target column in the frame must not be read as a feature
    probe = test.drop(columns=["collections_calls_90d", "default_12m"])
    for cls in (RawLogit, ScorecardModel, lambda: GBM(0, monotone=True)):
        a = cls().fit(train, y).predict_pd(probe)
        b = cls().fit(scrambled, y).predict_pd(probe)
        assert np.allclose(a, b)


def test_generator_is_reproducible_and_true_penalties_nonnegative():
    a, b = generate(500, seed=9), generate(500, seed=9)
    assert a.equals(b)
    assert not a.equals(generate(500, seed=10))
    assert (true_penalties(a).to_numpy() >= 0).all()
