{{ config(materialized='incremental', unique_key='visit_id') }}

-- One row per ED visit: the latest version received.
-- Incremental: each run reads only batches newer than the table, and the MERGE on visit_id
-- replaces incomplete records (still in the department at month end) with their completed version.

SELECT
    visit_id,
    facility_code,
    patient_id,
    CAST(arrival_ts AS TIMESTAMP_NTZ)              AS arrival_ts,
    CAST(triage_ts AS TIMESTAMP_NTZ)               AS triage_ts,
    CAST(physician_assessment_ts AS TIMESTAMP_NTZ) AS physician_assessment_ts,
    CAST(decision_to_admit_ts AS TIMESTAMP_NTZ)    AS decision_to_admit_ts,
    CAST(departure_ts AS TIMESTAMP_NTZ)            AS departure_ts,
    CAST(ctas_level AS INTEGER)                    AS ctas_level,
    arrival_mode,
    chief_complaint_group,
    disposition,
    record_version,
    CAST(extracted_at AS TIMESTAMP_NTZ)            AS extracted_at,
    _batch
FROM {{ source('raw', 'ed_visits') }}
{% if is_incremental() %}
WHERE _batch > (SELECT MAX(_batch) FROM {{ this }})
{% endif %}
QUALIFY ROW_NUMBER() OVER (PARTITION BY visit_id ORDER BY record_version DESC, extracted_at DESC) = 1
