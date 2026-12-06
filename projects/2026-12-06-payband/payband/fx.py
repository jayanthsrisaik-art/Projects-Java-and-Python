"""Fixed reference tables used everywhere: FX rates, annualisation factors, country hints.

The FX table is a frozen snapshot so that every run is reproducible. It is NOT live market
data; swap it for a dated rate table if you use this on real postings.
"""

USD_PER_UNIT = {
    "USD": 1.0,
    "GBP": 1.27,
    "EUR": 1.08,
    "CAD": 0.73,
    "AUD": 0.66,
    "INR": 0.012,
}

# Paid units per year for a full-time role.
PERIODS_PER_YEAR = {
    "hour": 2080.0,  # 40 h x 52 weeks
    "day": 260.0,  # 5 days x 52 weeks
    "week": 52.0,
    "month": 12.0,
    "year": 1.0,
}

# Currency a bare "$" means in each country.
DOLLAR_BY_COUNTRY = {"US": "USD", "CA": "CAD", "AU": "AUD"}

# Local currency by country, used only when a salary has no currency marker at all.
CURRENCY_BY_COUNTRY = {
    "US": "USD",
    "CA": "CAD",
    "AU": "AUD",
    "GB": "GBP",
    "DE": "EUR",
    "FR": "EUR",
    "NL": "EUR",
    "IN": "INR",
}

# Anything outside this band (annual USD) is flagged as implausible.
PLAUSIBLE_ANNUAL_USD = (8_000.0, 1_500_000.0)
# Markets where full-time pay legitimately sits below the default floor.
MIN_ANNUAL_USD_BY_CURRENCY = {"INR": 2_500.0}


def min_annual_usd(currency: str) -> float:
    return MIN_ANNUAL_USD_BY_CURRENCY.get(currency, PLAUSIBLE_ANNUAL_USD[0])


def annual_usd(amount: float, currency: str, period: str) -> float:
    return amount * PERIODS_PER_YEAR[period] * USD_PER_UNIT[currency]
