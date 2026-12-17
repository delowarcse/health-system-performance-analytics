{{ config(materialized='table') }}

-- Inpatient stays with 30-day readmission logic.
-- Index stay: discharged alive, not transferred out, with a full 30-day follow-up window
-- inside the data. Readmission: the next *unplanned* (non-elective) admission of the same
-- patient, to any facility, within 30 days of discharge.

WITH a AS (
    SELECT
        s.*,
        p.birth_year,
        p.sex,
        p.chronic_conditions,
        YEAR(s.admit_ts) - p.birth_year AS age_at_admit,
        MIN(CASE WHEN s.admit_source <> 'Elective' THEN s.admit_ts END) OVER (
            PARTITION BY s.patient_id ORDER BY s.admit_ts, s.admission_id
            ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING)                       AS next_unplanned_admit_ts,
        LAG(s.discharge_ts) OVER (PARTITION BY s.patient_id ORDER BY s.admit_ts, s.admission_id) AS prev_discharge_ts,
        COUNT(*) OVER (PARTITION BY s.patient_id ORDER BY s.admit_ts, s.admission_id
                       ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)           AS prior_admissions
    FROM {{ ref('stg_admissions') }} AS s
    LEFT JOIN {{ ref('stg_patients') }} AS p USING (patient_id)
)
SELECT
    admission_id,
    facility_code,
    patient_id,
    admit_ts,
    discharge_ts,
    admit_source,
    ed_visit_id,
    diagnosis_group,
    discharge_disposition,
    age_at_admit,
    sex,
    chronic_conditions,
    COALESCE(prior_admissions, 0)                                                 AS prior_admissions,
    DATEDIFF('hour', admit_ts, discharge_ts) / 24.0                               AS los_days,
    DAYOFWEEKISO(discharge_ts) IN (5, 6, 7)                                       AS discharged_fri_to_sun,
    discharge_ts IS NOT NULL
        AND discharge_disposition NOT IN ('Died', 'Transfer')
        AND discharge_ts <= DATEADD('day', -30, CAST('{{ var("end_date") }}' AS TIMESTAMP_NTZ))  AS is_index_stay,
    next_unplanned_admit_ts IS NOT NULL
        AND DATEDIFF('hour', discharge_ts, next_unplanned_admit_ts) BETWEEN 0 AND 30 * 24 AS is_readmitted_30d,
    admit_source <> 'Elective'
        AND prev_discharge_ts IS NOT NULL
        AND DATEDIFF('hour', prev_discharge_ts, admit_ts) BETWEEN 0 AND 30 * 24      AS is_readmission
FROM a
