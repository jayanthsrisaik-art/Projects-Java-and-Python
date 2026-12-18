"""Independent check of the maximin optimum with an LP (needs scipy; skipped otherwise)."""
import random

import pytest

from rentfair import bench, core

scipy_opt = pytest.importorskip("scipy.optimize")


def lp_maximin(V, R, nonneg):
    n = len(V)
    ro = core.max_welfare_assignment(V)
    A, b = [], []
    for i in range(n):
        for k in range(n):
            if k != ro[i]:
                row = [0] * (n + 1)
                row[ro[i]] += 1
                row[k] -= 1
                A.append(row)
                b.append(V[i][ro[i]] - V[i][k])
        row = [0] * (n + 1)
        row[ro[i]] = 1
        row[n] = 1
        A.append(row)
        b.append(V[i][ro[i]])
    bounds = [(0 if nonneg else None, None)] * n + [(None, None)]
    r = scipy_opt.linprog([0] * n + [-1], A_ub=A, b_ub=b, A_eq=[[1] * n + [0]], b_eq=[R], bounds=bounds, method="highs")
    return None if r.status == 2 else -r.fun


@pytest.mark.parametrize("nonneg", [False, True])
def test_lp_agrees(nonneg):
    rng = random.Random(3)
    for _ in range(300):
        n = rng.randint(3, 6)
        V, R = bench.synthetic_household(rng, n)
        ro = core.max_welfare_assignment(V)
        u = core.ef_utilities(V, ro, R, nonnegative=nonneg)
        lp = lp_maximin(V, R, nonneg)
        if u is None:
            assert lp is None
        else:
            assert lp == pytest.approx(float(min(u)), abs=1e-3)
