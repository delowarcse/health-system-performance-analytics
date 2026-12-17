{{ config(materialized='table') }}

-- Midnight inpatient census and occupancy against the beds in effect that day (SCD2 as-of join).

WITH census AS (
    SELECT
        d.date_key,
        d.calendar_date,
        f.facility_code,
        f.zone,
        f.inpatient_beds,
        COUNT(a.admission_id) AS census
    FROM {{ ref('dim_date') }} AS d
    JOIN {{ ref('dim_facility') }} AS f
      ON CAST(d.calendar_date AS TIMESTAMP_NTZ) >= f.valid_from
     AND CAST(d.calendar_date AS TIMESTAMP_NTZ) <  f.valid_to
    LEFT JOIN {{ ref('fct_admissions') }} AS a
      ON a.facility_code = f.facility_code
     AND a.admit_ts < CAST(d.calendar_date AS TIMESTAMP_NTZ)
     AND COALESCE(a.discharge_ts, CAST('9999-12-31' AS TIMESTAMP_NTZ)) >= CAST(d.calendar_date AS TIMESTAMP_NTZ)
    GROUP BY d.date_key, d.calendar_date, f.facility_code, f.zone, f.inpatient_beds
)
SELECT *, ROUND(100.0 * census / inpatient_beds, 1) AS occupancy_pct
FROM census
