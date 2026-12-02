import numpy as np
import pandas as pd
import pytest

from monoscore.contract import FEATURE_NAMES, ContractError, check_feature_list, feature_frame


def row(**kw):
    base = dict(annual_income="50000", dti="20", revolving_utilization="0.4", delinquencies_2y="0",
                credit_history_months="100", inquiries_6m="1", loan_amount="10000", employment_years="3")
    base.update(kw)
    return pd.DataFrame([base])


def test_forbidden_columns_are_rejected_with_reason():
    with pytest.raises(ContractError, match="after origination"):
        check_feature_list(["dti", "collections_calls_90d"])
    with pytest.raises(ContractError, match="target"):
        check_feature_list(["default_12m"])


def test_unknown_and_missing_columns():
    with pytest.raises(ContractError, match="not in the feature contract"):
        check_feature_list(["zip_code"])
    with pytest.raises(ContractError, match="missing required columns"):
        feature_frame(row().drop(columns=["dti"]))


def test_blank_becomes_nan_and_order_is_contract_order():
    X = feature_frame(row(credit_history_months="", dti=" "))
    assert list(X.columns) == list(FEATURE_NAMES)
    assert np.isnan(X.loc[0, "credit_history_months"]) and np.isnan(X.loc[0, "dti"])


@pytest.mark.parametrize("field,value,msg", [
    ("dti", "twenty", "not numeric"),
    ("annual_income", "-5", "negative"),
    ("loan_amount", "inf", "not finite"),
])
def test_bad_values_name_row_and_column(field, value, msg):
    df = pd.concat([row(), row(**{field: value})], ignore_index=True)
    with pytest.raises(ContractError, match=rf"row 1: {field}.*{msg}"):
        feature_frame(df)
