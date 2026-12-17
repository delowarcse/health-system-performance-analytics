{{ config(materialized='table') }}

-- ED visit intervals and flags, defined once for every downstream product.
--   wait_to_physician: triage -> physician initial assessment (PIA)
--   ed_los:           arrival -> departure
--   boarding:         decision to admit -> departure (access block)
--   return_72h:       a discharged patient comes back to any ED within 72 hours

WITH ordered AS (
    SELECT
        v.*,
        LEAD(arrival_ts) OVER (PARTITION BY patient_id ORDER BY arrival_ts, visit_id) AS next_arrival_ts,
        -- Alberta fiscal year runs April to March
        YEAR(DATEADD('month', -3, arrival_ts))                                  AS fiscal_year_start
    FROM {{ ref('stg_ed_visits') }} AS v
)
SELECT
    visit_id,
    facility_code,
    patient_id,
    arrival_ts,
    triage_ts,
    physician_assessment_ts,
    decision_to_admit_ts,
    departure_ts,
    ctas_level,
    arrival_mode,
    chief_complaint_group,
    disposition,
    fiscal_year_start,
    DATEDIFF('minute', triage_ts, physician_assessment_ts)        AS wait_to_physician_min,
    DATEDIFF('minute', arrival_ts, departure_ts)                  AS ed_los_min,
    DATEDIFF('minute', decision_to_admit_ts, departure_ts)        AS boarding_min,
    disposition = 'LWBS'                                          AS is_lwbs,
    disposition = 'ADMITTED'                                      AS is_admitted,
    disposition = 'IN_DEPARTMENT'                                 AS is_open,
    disposition = 'DISCHARGED'
        AND next_arrival_ts IS NOT NULL
        AND DATEDIFF('minute', departure_ts, next_arrival_ts) BETWEEN 0 AND 72 * 60 AS is_return_72h,
    COUNT(*) OVER (PARTITION BY patient_id, fiscal_year_start) >= 4 AS is_frequent_user_fy
FROM ordered
