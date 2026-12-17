{{ config(materialized='table') }}

-- Fact: one row per ED visit. The facility key is resolved point-in-time against the SCD2
-- dimension (the facility's attributes on the day of arrival).

SELECT
    v.visit_id,
    f.facility_sk,
    MD5(v.patient_id)                                                AS patient_sk,
    (YEAR(v.arrival_ts) * 10000 + MONTH(v.arrival_ts) * 100 + DAY(v.arrival_ts))               AS date_key,
    v.facility_code,
    f.zone,
    v.arrival_ts,
    HOUR(v.arrival_ts)                                               AS arrival_hour,
    v.ctas_level,
    v.arrival_mode,
    v.chief_complaint_group,
    v.disposition,
    YEAR(v.arrival_ts) - p.birth_year                                AS age_at_visit,
    CASE WHEN YEAR(v.arrival_ts) - p.birth_year < 18 THEN '0-17'
         WHEN YEAR(v.arrival_ts) - p.birth_year < 45 THEN '18-44'
         WHEN YEAR(v.arrival_ts) - p.birth_year < 65 THEN '45-64'
         WHEN YEAR(v.arrival_ts) - p.birth_year < 80 THEN '65-79'
         ELSE '80+' END                                              AS age_band,
    v.wait_to_physician_min,
    v.ed_los_min,
    v.boarding_min,
    v.is_lwbs,
    v.is_admitted,
    v.is_open,
    v.is_return_72h,
    v.is_frequent_user_fy
FROM {{ ref('int_ed_visits_enriched') }} AS v
JOIN {{ ref('dim_facility') }} AS f
  ON f.facility_code = v.facility_code
 AND v.arrival_ts >= f.valid_from
 AND v.arrival_ts <  f.valid_to
LEFT JOIN {{ ref('stg_patients') }} AS p ON p.patient_id = v.patient_id
