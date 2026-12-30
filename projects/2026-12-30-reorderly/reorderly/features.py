"""Candidate generation and features for next-order reorder prediction.

The unit of prediction is (user, upcoming order, candidate item). Candidates
are the items the user has bought before; an item the user has never bought
cannot be predicted by this model (the README reports that ceiling).

Leakage rule: every feature for an upcoming order is computed by
:func:`candidate_features` from the *orders strictly before it* plus the day
the upcoming order is placed (known when the customer opens the basket). The
function never receives later orders, so it cannot read them; a test truncates
histories and checks the features do not change.

Item-level ("global") statistics come from a separate set of histories, the
training users with their target orders removed, see :func:`item_stats`.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

MIN_HISTORY = 3

# Features that need purchase dates (the "cycle" signal). The ablation model
# drops them and keeps only counts and order-index recency.
CYCLE_FEATURES = [
    "u_mean_gap",
    "u_days_since_prior",
    "u_gap_ratio",
    "ui_days_since_last",
    "ui_median_interval",
    "ui_cycle_ratio",
    "ui_interval_cv",
    "g_median_interval",
    "g_cycle_ratio",
]
COUNT_FEATURES = [
    "u_n_orders",
    "u_mean_basket",
    "u_new_item_rate",
    "ui_cnt",
    "ui_rate",
    "ui_orders_since_last",
    "ui_last5_rate",
    "ui_first_age",
    "ui_rate_since_first",
    "g_reorder_prob",
    "g_log_buyers",
]
ALL_FEATURES = COUNT_FEATURES + CYCLE_FEATURES


@dataclass
class Order:
    order_number: int
    day: int
    items: frozenset[int]


@dataclass
class ItemStats:
    reorder_prob: dict[int, float] = field(default_factory=dict)
    median_interval: dict[int, float] = field(default_factory=dict)
    log_buyers: dict[int, float] = field(default_factory=dict)


def load_histories(orders: pd.DataFrame, order_items: pd.DataFrame) -> dict[int, list[Order]]:
    """Group the order tables into per-user lists sorted by order_number."""
    baskets = order_items.groupby("order_id")["item_id"].agg(lambda s: frozenset(int(x) for x in s))
    out: dict[int, list[Order]] = {}
    for row in orders.sort_values(["user_id", "order_number"]).itertuples(index=False):
        items = baskets.get(row.order_id, frozenset())
        out.setdefault(int(row.user_id), []).append(Order(int(row.order_number), int(row.day), items))
    for user, hist in out.items():
        days = [o.day for o in hist]
        if days != sorted(days):
            raise ValueError(f"user {user}: order days are not non-decreasing in order_number")
    return out


def item_stats(histories: dict[int, list[Order]], prior_strength: float = 5.0) -> ItemStats:
    """Item-level reorder probability, median repurchase interval and buyer count.

    ``reorder_prob`` is the share of purchases that the same user follows with
    another purchase later in the given history, shrunk towards the overall
    share. Purchases in a user's last order are not counted (they cannot be
    followed). Pass only orders that are allowed to be seen.
    """
    followed: dict[int, int] = {}
    total: dict[int, int] = {}
    intervals: dict[int, list[int]] = {}
    buyers: dict[int, int] = {}
    for hist in histories.values():
        last_day: dict[int, int] = {}
        seen: set[int] = set()
        for idx, order in enumerate(hist):
            for it in order.items:
                if it in last_day:
                    intervals.setdefault(it, []).append(order.day - last_day[it])
                    followed[it] = followed.get(it, 0) + 1
                if idx < len(hist) - 1:
                    total[it] = total.get(it, 0) + 1
                last_day[it] = order.day
                seen.add(it)
        for it in seen:
            buyers[it] = buyers.get(it, 0) + 1
    # ``followed`` counts repeat purchases, i.e. purchases that followed an
    # earlier one; each corresponds to exactly one earlier purchase that was
    # followed, and none of those can sit in the user's last order.
    all_f = sum(followed.values())
    all_t = sum(total.values())
    base = all_f / all_t if all_t else 0.0
    stats = ItemStats()
    for it, t in total.items():
        stats.reorder_prob[it] = (followed.get(it, 0) + prior_strength * base) / (t + prior_strength)
    for it, vals in intervals.items():
        stats.median_interval[it] = float(np.median(vals))
    for it, b in buyers.items():
        stats.log_buyers[it] = math.log1p(b)
    return stats


def _nan() -> float:
    return float("nan")


def candidate_features(history: list[Order], target_day: int, stats: ItemStats) -> pd.DataFrame:
    """One row per previously bought item, using only ``history`` and ``target_day``."""
    n = len(history)
    if n < 1:
        raise ValueError("need at least one prior order")
    if target_day < history[-1].day:
        raise ValueError("upcoming order cannot be placed before the last prior order")
    days = [o.day for o in history]
    gaps = np.diff(days)
    u_mean_gap = float(np.mean(gaps)) if len(gaps) else _nan()
    u_days_since_prior = float(target_day - days[-1])
    seen: set[int] = set()
    new_counts = []
    for idx, o in enumerate(history):
        new = len(o.items - seen)
        if idx > 0:
            new_counts.append(new)
        seen |= o.items
    u_new_item_rate = float(np.mean(new_counts)) if new_counts else _nan()
    user_part = {
        "u_n_orders": float(n),
        "u_mean_basket": float(np.mean([len(o.items) for o in history])),
        "u_new_item_rate": u_new_item_rate,
        "u_mean_gap": u_mean_gap,
        "u_days_since_prior": u_days_since_prior,
        "u_gap_ratio": u_days_since_prior / u_mean_gap if u_mean_gap and u_mean_gap > 0 else _nan(),
    }

    purchase_idx: dict[int, list[int]] = {}
    for idx, o in enumerate(history):
        for it in o.items:
            purchase_idx.setdefault(it, []).append(idx)

    rows = []
    for it in sorted(purchase_idx):
        idxs = purchase_idx[it]
        cnt = len(idxs)
        pdays = [days[i] for i in idxs]
        ivals = np.diff(pdays)
        med = float(np.median(ivals)) if cnt >= 2 else _nan()
        cv = float(np.std(ivals) / np.mean(ivals)) if cnt >= 3 and np.mean(ivals) > 0 else _nan()
        dsl = float(target_day - pdays[-1])
        g_med = stats.median_interval.get(it, _nan())
        first_age = n - idxs[0]
        last5 = cnt - bisect_left(idxs, max(0, n - 5))
        row = dict(user_part)
        row.update(
            {
                "item_id": it,
                "ui_cnt": float(cnt),
                "ui_rate": cnt / n,
                "ui_orders_since_last": float(n - idxs[-1]),
                "ui_last5_rate": last5 / min(5, n),
                "ui_first_age": float(first_age),
                "ui_rate_since_first": cnt / first_age,
                "ui_days_since_last": dsl,
                "ui_median_interval": med,
                "ui_cycle_ratio": dsl / med if med and med > 0 else _nan(),
                "ui_interval_cv": cv,
                "g_reorder_prob": stats.reorder_prob.get(it, _nan()),
                "g_log_buyers": stats.log_buyers.get(it, 0.0),
                "g_median_interval": g_med,
                "g_cycle_ratio": dsl / g_med if g_med and g_med > 0 else _nan(),
            }
        )
        rows.append(row)
    return pd.DataFrame(rows)


def build_examples(
    histories: dict[int, list[Order]],
    users,
    stats: ItemStats,
    n_targets: int = 1,
) -> tuple[pd.DataFrame, dict[tuple[int, int], frozenset[int]]]:
    """Labelled candidate rows for each user's last ``n_targets`` orders.

    Returns the candidate frame (with ``user_id``, ``order_number``, ``label``)
    and the full true basket of each target order, keyed by
    (user_id, order_number). The true basket includes items the user never
    bought before, so F1 is measured against what the customer really bought.
    """
    frames = []
    truth: dict[tuple[int, int], frozenset[int]] = {}
    for user in users:
        hist = histories[user]
        first = max(MIN_HISTORY, len(hist) - n_targets)
        for j in range(first, len(hist)):
            target = hist[j]
            df = candidate_features(hist[:j], target.day, stats)
            df.insert(0, "order_number", target.order_number)
            df.insert(0, "user_id", user)
            df["label"] = df["item_id"].isin(target.items).astype(int)
            frames.append(df)
            truth[(user, target.order_number)] = target.items
    if not frames:
        raise ValueError("no user has enough history to build examples")
    return pd.concat(frames, ignore_index=True), truth


def strip_targets(histories: dict[int, list[Order]], users, n_targets: int) -> dict[int, list[Order]]:
    """Histories of ``users`` with their last ``n_targets`` orders removed."""
    return {u: histories[u][: max(0, len(histories[u]) - n_targets)] for u in users}
