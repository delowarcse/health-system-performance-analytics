{{ config(materialized='table') }}

-- Calendar dimension generated with a recursive CTE (portable across Snowflake and DuckDB).

WITH RECURSIVE spine (d) AS (
    SELECT CAST('{{ var("start_date") }}' AS DATE)
    UNION ALL
    SELECT DATEADD('day', 1, d) FROM spine WHERE d < CAST('{{ var("end_date") }}' AS DATE)
)
SELECT
    (YEAR(d) * 10000 + MONTH(d) * 100 + DAY(d))                    AS date_key,
    d                                                          AS calendar_date,
    YEAR(d)                                                    AS calendar_year,
    QUARTER(d)                                                 AS calendar_quarter,
    MONTH(d)                                                   AS month_number,
    DATE_TRUNC('month', d)                                     AS month_start,
    LEFT(MONTHNAME(d), 3) || ' ' || YEAR(d)                                     AS month_label,
    WEEKISO(d)                                                 AS iso_week,
    DATE_TRUNC('week', d)                                      AS week_start,
    DAYOFWEEKISO(d)                                            AS iso_day_of_week,
    DAYNAME(d)                                                 AS day_name,
    DAYOFWEEKISO(d) >= 6                                       AS is_weekend,
    YEAR(DATEADD('month', -3, d))                              AS fiscal_year_start,
    'FY' || YEAR(DATEADD('month', -3, d)) || '/' || RIGHT(CAST(YEAR(DATEADD('month', -3, d)) + 1 AS VARCHAR), 2) AS fiscal_year,
    QUARTER(DATEADD('month', -3, d))                           AS fiscal_quarter,
    CASE WHEN MONTH(d) IN (12, 1, 2) THEN 'Winter' WHEN MONTH(d) IN (3, 4, 5) THEN 'Spring'
         WHEN MONTH(d) IN (6, 7, 8) THEN 'Summer' ELSE 'Fall' END AS season
FROM spine
