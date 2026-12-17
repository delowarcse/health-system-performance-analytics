{{ config(materialized='table') }}

-- Daily ED performance by facility, with 7- and 28-day rolling averages for trend lines.

WITH d AS (
    SELECT
        facility_code,
        zone,
        CAST(arrival_ts AS DATE)                                                     AS visit_date,
        COUNT(*)                                                                     AS visits,
        COUNT_IF(is_admitted)                                                        AS admitted,
        COUNT_IF(is_lwbs)                                                            AS lwbs,
        COUNT_IF(arrival_mode = 'Ambulance')                                         AS ambulance_arrivals,
        MEDIAN(CASE WHEN disposition = 'DISCHARGED' THEN ed_los_min END) / 60.0      AS los_discharged_p50_h,
        PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY CASE WHEN disposition = 'DISCHARGED' THEN ed_los_min END) / 60.0 AS los_discharged_p90_h,
        PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY CASE WHEN is_admitted THEN ed_los_min END) / 60.0              AS los_admitted_p90_h,
        PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY wait_to_physician_min) / 60.0    AS pia_p90_h
    FROM {{ ref('fct_ed_visits') }}
    GROUP BY ALL
)
SELECT
    d.*,
    AVG(visits) OVER (PARTITION BY facility_code ORDER BY visit_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)  AS visits_7d_avg,
    AVG(visits) OVER (PARTITION BY facility_code ORDER BY visit_date ROWS BETWEEN 27 PRECEDING AND CURRENT ROW) AS visits_28d_avg
FROM d
