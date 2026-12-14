-- Comparison windows for three comp-sales conventions, derived only from dim_date.
-- Each row says: compare [cur_start, cur_end] with [prev_start, prev_end].
DROP TABLE IF EXISTS comp_window;
CREATE TABLE comp_window AS
WITH
-- 1. Gregorian month vs the same month last year.
cal AS (
    SELECT cal_year, cal_month, MIN(date) AS s, MAX(date) AS e, COUNT(*) AS n
    FROM dim_date GROUP BY cal_year, cal_month
),
-- 2./3. Fiscal periods (whole, including any 53rd week).
fp AS (
    SELECT fiscal_year, fiscal_period, MIN(date) AS s, MAX(date) AS e, COUNT(*) AS n,
           MAX(fiscal_period_start) AS full_s, MAX(fiscal_period_end) AS full_e
    FROM dim_date GROUP BY fiscal_year, fiscal_period
),
-- Fiscal periods without the 53rd week; the remaining days are contiguous.
fp52 AS (
    SELECT fiscal_year, fiscal_period, MIN(date) AS s, MAX(date) AS e, COUNT(*) AS n,
           COUNT(comp_date_364) AS n_comp,
           MIN(comp_date_364) AS ps, MAX(comp_date_364) AS pe,
           MAX(fiscal_period_start) AS full_s,
           MAX(CASE WHEN fiscal_period = 12 AND fiscal_year_weeks = 53
                    THEN date(fiscal_period_end, '-7 days') ELSE fiscal_period_end END) AS full_e
    FROM dim_date WHERE is_53rd_week = 0
    GROUP BY fiscal_year, fiscal_period
),
fy AS (
    SELECT fiscal_year, MIN(date) AS s, MAX(date) AS e, COUNT(*) AS n,
           MAX(fiscal_year_weeks) * 7 AS full_n,
           SUM(is_53rd_week = 0) AS n52, COUNT(comp_date_364) AS n_comp,
           MIN(CASE WHEN is_53rd_week = 0 THEN date END) AS s52,
           MAX(CASE WHEN is_53rd_week = 0 THEN date END) AS e52,
           MIN(comp_date_364) AS ps, MAX(comp_date_364) AS pe
    FROM dim_date GROUP BY fiscal_year
)
SELECT 'calendar_month' AS method,
       printf('%04d-%02d', c.cal_year, c.cal_month) AS label,
       c.cal_year AS year, c.cal_month AS period,
       c.s AS cur_start, c.e AS cur_end, p.s AS prev_start, p.e AS prev_end
FROM cal c JOIN cal p ON p.cal_year = c.cal_year - 1 AND p.cal_month = c.cal_month
WHERE c.n = CAST(strftime('%d', date(c.s, 'start of month', '+1 month', '-1 day')) AS INTEGER)
  AND p.n = CAST(strftime('%d', date(p.s, 'start of month', '+1 month', '-1 day')) AS INTEGER)
UNION ALL
SELECT 'fiscal_unrestated', printf('FY%04d-P%02d', c.fiscal_year, c.fiscal_period),
       c.fiscal_year, c.fiscal_period, c.s, c.e, p.s, p.e
FROM fp c JOIN fp p ON p.fiscal_year = c.fiscal_year - 1 AND p.fiscal_period = c.fiscal_period
WHERE c.s = c.full_s AND c.e = c.full_e AND p.s = p.full_s AND p.e = p.full_e
UNION ALL
SELECT 'fiscal_restated', printf('FY%04d-P%02d', c.fiscal_year, c.fiscal_period),
       c.fiscal_year, c.fiscal_period, c.s, c.e, c.ps, c.pe
FROM fp52 c
WHERE c.s = c.full_s AND c.e = c.full_e
  AND c.n_comp = c.n
  AND c.n = julianday(c.pe) - julianday(c.ps) + 1
  AND EXISTS (SELECT 1 FROM dim_date x WHERE x.date = c.ps)
  AND EXISTS (SELECT 1 FROM dim_date x WHERE x.date = c.pe)
UNION ALL
SELECT 'fiscal_year_unrestated', printf('FY%04d', c.fiscal_year), c.fiscal_year, 0,
       c.s, c.e, p.s, p.e
FROM fy c JOIN fy p ON p.fiscal_year = c.fiscal_year - 1
WHERE c.n = c.full_n AND p.n = p.full_n
UNION ALL
SELECT 'fiscal_year_restated', printf('FY%04d', c.fiscal_year), c.fiscal_year, 0,
       c.s52, c.e52, c.ps, c.pe
FROM fy c
WHERE c.n = c.full_n AND c.n_comp = c.n52 AND c.n52 = 364
  AND EXISTS (SELECT 1 FROM dim_date x WHERE x.date = c.ps)
  AND EXISTS (SELECT 1 FROM dim_date x WHERE x.date = c.pe);
