{{ config(materialized='table') }}

SELECT
    a.admission_id,
    f.facility_sk,
    MD5(a.patient_id)                                       AS patient_sk,
    (YEAR(a.admit_ts) * 10000 + MONTH(a.admit_ts) * 100 + DAY(a.admit_ts))        AS admit_date_key,
    a.facility_code,
    f.zone,
    a.admit_ts,
    a.discharge_ts,
    a.admit_source,
    a.ed_visit_id,
    a.diagnosis_group,
    a.discharge_disposition,
    a.age_at_admit,
    a.sex,
    a.chronic_conditions,
    a.prior_admissions,
    a.los_days,
    a.discharged_fri_to_sun,
    a.is_index_stay,
    a.is_index_stay AND a.is_readmitted_30d                 AS is_readmitted_30d,
    a.is_readmission
FROM {{ ref('int_admissions_enriched') }} AS a
JOIN {{ ref('dim_facility') }} AS f
  ON f.facility_code = a.facility_code
 AND a.admit_ts >= f.valid_from
 AND a.admit_ts <  f.valid_to
