{{ config(materialized='table') }}

-- Monthly KPIs at three levels in one pass with GROUPING SETS: facility, zone and province.
-- Percentiles are computed from visit-level data at every level (never averaged across levels).

SELECT
    DATE_TRUNC('month', arrival_ts)                                                       AS month_start,
    CASE WHEN GROUPING(zone) = 1 THEN 'Province'
         WHEN GROUPING(facility_code) = 1 THEN 'Zone' ELSE 'Facility' END                AS geo_level,
    COALESCE(facility_code, zone, 'Alberta')                                              AS geo_key,
    COALESCE(zone, 'Alberta')                                                             AS zone,
    COUNT(*)                                                                              AS visits,
    ROUND(100 * AVG(IFF(is_admitted, 1, 0)), 2)                                           AS admit_pct,
    ROUND(100 * AVG(IFF(is_lwbs, 1, 0)), 2)                                               AS lwbs_pct,
    ROUND(100 * AVG(CASE WHEN disposition = 'DISCHARGED' THEN IFF(is_return_72h, 1, 0) END), 2) AS return_72h_pct,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY CASE WHEN disposition = 'DISCHARGED' THEN ed_los_min END) / 60.0 AS los_discharged_p90_h,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY CASE WHEN is_admitted THEN ed_los_min END) / 60.0              AS los_admitted_p90_h,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY wait_to_physician_min) / 60.0             AS pia_p90_h,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY boarding_min) / 60.0                      AS boarding_p90_h
FROM {{ ref('fct_ed_visits') }}
WHERE NOT is_open
GROUP BY DATE_TRUNC('month', arrival_ts), GROUPING SETS ((zone, facility_code), (zone), ())
