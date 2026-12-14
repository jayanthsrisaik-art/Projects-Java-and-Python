-- Comp (like-for-like) sales per comparison window.
-- A store counts for a window only if it was open for the whole prior window and
-- is still open at the end of the current one (:all_stores = 1 disables this).
-- Windows that are not fully covered by loaded sales are skipped.
WITH
w AS (
    SELECT * FROM comp_window
    WHERE method = :method
      AND prev_start >= (SELECT MIN(date) FROM fact_sales)
      AND cur_end    <= (SELECT MAX(date) FROM fact_sales)
),
elig AS (
    SELECT w.method, w.label, s.store_id, w.cur_start, w.cur_end, w.prev_start, w.prev_end
    FROM w JOIN dim_store s
      ON :all_stores = 1
      OR (s.open_date <= w.prev_start AND (s.close_date IS NULL OR s.close_date > w.cur_end))
),
cur AS (
    SELECT e.label, SUM(f.sales) AS sales, COUNT(*) AS rows_
    FROM elig e JOIN fact_sales f
      ON f.store_id = e.store_id AND f.date BETWEEN e.cur_start AND e.cur_end
    GROUP BY e.label
),
prev AS (
    SELECT e.label, SUM(f.sales) AS sales, COUNT(*) AS rows_
    FROM elig e JOIN fact_sales f
      ON f.store_id = e.store_id AND f.date BETWEEN e.prev_start AND e.prev_end
    GROUP BY e.label
),
nstores AS (
    SELECT label, COUNT(*) AS n FROM elig GROUP BY label
)
SELECT w.method, w.label, w.year, w.period,
       w.cur_start, w.cur_end, w.prev_start, w.prev_end,
       CAST(julianday(w.cur_end) - julianday(w.cur_start) + 1 AS INTEGER)   AS cur_days,
       CAST(julianday(w.prev_end) - julianday(w.prev_start) + 1 AS INTEGER) AS prev_days,
       COALESCE(n.n, 0) AS stores,
       ROUND(c.sales, 2) AS cur_sales, ROUND(p.sales, 2) AS prev_sales,
       c.rows_ AS cur_rows, p.rows_ AS prev_rows,
       CASE WHEN p.sales > 0 THEN c.sales / p.sales - 1.0 END AS growth
FROM w
LEFT JOIN nstores n ON n.label = w.label
LEFT JOIN cur c     ON c.label = w.label
LEFT JOIN prev p    ON p.label = w.label
ORDER BY w.cur_start;
