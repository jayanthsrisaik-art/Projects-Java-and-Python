import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from payoutrec.generate import BANK_FIELDS, ORDER_FIELDS, PAYOUT_FIELDS, TXN_FIELDS, _write_csv  # noqa: E402
from payoutrec.load import load  # noqa: E402

CFG = {"as_of": "2026-09-30", "processor_pattern": r"\bSTRIPE\b",
       "max_posting_lag_bdays": 3, "fallback_window_minutes": 15}


def charge(txn_id, ref, cust, amount, created, payout=""):
    fee = round(amount * 0.029) + 30
    return {"txn_id": txn_id, "type": "charge", "reference": ref, "customer_email": cust,
            "amount_cents": amount, "fee_cents": fee, "net_cents": amount - fee,
            "created_at": created, "available_on": created[:10], "payout_id": payout}


@pytest.fixture
def build(tmp_path):
    """Write the four CSVs from row dicts, load them, return the connection."""
    def _build(orders=(), txns=(), payouts=(), bank=(), cfg=None):
        d = tmp_path / "data"
        d.mkdir(exist_ok=True)
        _write_csv(d / "orders.csv", ORDER_FIELDS, list(orders))
        _write_csv(d / "processor_txns.csv", TXN_FIELDS, list(txns))
        _write_csv(d / "payouts.csv", PAYOUT_FIELDS, list(payouts))
        _write_csv(d / "bank_statement.csv", BANK_FIELDS, list(bank))
        (d / "config.json").write_text(json.dumps(cfg or CFG))
        conn = sqlite3.connect(":memory:")
        load(d, conn)
        return conn
    return _build
