-- Warehouse tables. Dates are ISO-8601 TEXT so BETWEEN and ORDER BY work.
CREATE TABLE IF NOT EXISTS dim_date (
    date                TEXT PRIMARY KEY,
    cal_year            INTEGER NOT NULL,
    cal_quarter         INTEGER NOT NULL,
    cal_month           INTEGER NOT NULL,
    cal_day             INTEGER NOT NULL,
    weekday_name        TEXT    NOT NULL,
    iso_year            INTEGER NOT NULL,
    iso_week            INTEGER NOT NULL,
    fiscal_year         INTEGER NOT NULL,
    fiscal_quarter      INTEGER NOT NULL CHECK (fiscal_quarter BETWEEN 1 AND 4),
    fiscal_period       INTEGER NOT NULL CHECK (fiscal_period BETWEEN 1 AND 12),
    fiscal_period_name  TEXT    NOT NULL,
    fiscal_week         INTEGER NOT NULL CHECK (fiscal_week BETWEEN 1 AND 53),
    week_of_period      INTEGER NOT NULL,
    day_of_fiscal_year  INTEGER NOT NULL,
    fiscal_day_of_week  INTEGER NOT NULL CHECK (fiscal_day_of_week BETWEEN 1 AND 7),
    fiscal_year_weeks   INTEGER NOT NULL CHECK (fiscal_year_weeks IN (52, 53)),
    is_53rd_week        INTEGER NOT NULL CHECK (is_53rd_week IN (0, 1)),
    fiscal_week_start   TEXT    NOT NULL,
    fiscal_period_start TEXT    NOT NULL,
    fiscal_period_end   TEXT    NOT NULL,
    comp_date_364       TEXT,
    comp_date_week      TEXT,
    retail_event        TEXT
);
CREATE INDEX IF NOT EXISTS ix_dim_date_fiscal ON dim_date (fiscal_year, fiscal_period);

CREATE TABLE IF NOT EXISTS dim_store (
    store_id   TEXT PRIMARY KEY,
    open_date  TEXT NOT NULL,
    close_date TEXT,           -- first day closed; NULL = still open
    CHECK (close_date IS NULL OR close_date > open_date)
);

CREATE TABLE IF NOT EXISTS fact_sales (
    store_id TEXT NOT NULL REFERENCES dim_store (store_id),
    date     TEXT NOT NULL,
    sales    REAL NOT NULL CHECK (sales >= 0),
    PRIMARY KEY (store_id, date)
);

CREATE TABLE IF NOT EXISTS load_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
