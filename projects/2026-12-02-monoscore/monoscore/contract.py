"""Feature contract: which columns a model may use, their risk direction and reason text.

Direction +1 means "a larger value must never lower the predicted default probability",
-1 means the opposite. The contract is the single source of truth for every model in the
benchmark, so constrained and unconstrained models see identical inputs.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Feature:
    name: str
    direction: int  # +1: higher is riskier, -1: higher is safer
    code: str
    reason: str  # adverse-action wording when this feature costs points


FEATURES: tuple[Feature, ...] = (
    Feature("annual_income", -1, "R01", "Income insufficient for amount of credit requested"),
    Feature("dti", +1, "R02", "Debt-to-income ratio too high"),
    Feature("revolving_utilization", +1, "R03", "Proportion of revolving balances to limits too high"),
    Feature("delinquencies_2y", +1, "R04", "Delinquent past or present credit obligations"),
    Feature("credit_history_months", -1, "R05", "Length of credit history insufficient"),
    Feature("inquiries_6m", +1, "R06", "Too many recent credit inquiries"),
    Feature("loan_amount", +1, "R07", "Requested loan amount too high"),
    Feature("employment_years", -1, "R08", "Length of employment insufficient"),
)

FEATURE_NAMES: tuple[str, ...] = tuple(f.name for f in FEATURES)
BY_NAME: dict[str, Feature] = {f.name: f for f in FEATURES}
TARGET = "default_12m"
TIME_COLUMN = "application_month"

# Columns that exist in the raw extract but must never reach a model, with the reason.
FORBIDDEN: dict[str, str] = {
    "collections_calls_90d": "recorded after origination (only known once the loan is live)",
    TARGET: "target",
    "application_id": "identifier",
    TIME_COLUMN: "split key; encodes vintage, not applicant risk",
}


class ContractError(ValueError):
    """Raised when input data violates the feature contract."""


def check_feature_list(names) -> None:
    bad = [n for n in names if n in FORBIDDEN]
    if bad:
        detail = "; ".join(f"{n}: {FORBIDDEN[n]}" for n in bad)
        raise ContractError(f"forbidden columns requested as features: {detail}")
    unknown = [n for n in names if n not in BY_NAME]
    if unknown:
        raise ContractError(f"columns not in the feature contract: {unknown}")


def feature_frame(df: pd.DataFrame, names=FEATURE_NAMES) -> pd.DataFrame:
    """Return a float frame with exactly the contract features, in contract order.

    Empty cells become NaN (models treat them as missing). Non-numeric text, negative values
    and infinities raise ContractError naming the row and column, because scoring garbage
    silently is worse than refusing.
    """
    names = list(names)
    check_feature_list(names)
    missing = [n for n in names if n not in df.columns]
    if missing:
        raise ContractError(f"input is missing required columns: {missing}")
    out = {}
    problems: list[str] = []
    for n in names:
        raw = df[n]
        num = pd.to_numeric(raw, errors="coerce")
        text = raw.astype("string").str.strip()
        bad_text = num.isna() & raw.notna() & (text != "") & text.notna()
        for i in np.flatnonzero(bad_text.to_numpy()):
            problems.append(f"row {i}: {n}={raw.iloc[i]!r} is not numeric")
        vals = num.astype(float)
        for i in np.flatnonzero(~np.isfinite(vals.to_numpy()) & vals.notna().to_numpy()):
            problems.append(f"row {i}: {n} is not finite")
        for i in np.flatnonzero((vals < 0).to_numpy()):
            problems.append(f"row {i}: {n}={vals.iloc[i]} is negative")
        out[n] = vals.to_numpy()
    if problems:
        raise ContractError("invalid input: " + "; ".join(problems[:20]))
    return pd.DataFrame(out, index=df.index)


def monotonic_cst(names=FEATURE_NAMES) -> list[int]:
    return [BY_NAME[n].direction for n in names]
