{{ config(materialized='incremental', unique_key='admission_id') }}

-- One row per inpatient admission: the latest version received.
-- Discharge fields are NULL until the discharge month's batch completes the record.

SELECT
    admission_id,
    facility_code,
    patient_id,
    CAST(admit_ts AS TIMESTAMP_NTZ)     AS admit_ts,
    CAST(discharge_ts AS TIMESTAMP_NTZ) AS discharge_ts,
    admit_source,
    ed_visit_id,
    diagnosis_group,
    discharge_disposition,
    record_version,
    CAST(extracted_at AS TIMESTAMP_NTZ) AS extracted_at,
    _batch
FROM {{ source('raw', 'admissions') }}
{% if is_incremental() %}
WHERE _batch > (SELECT MAX(_batch) FROM {{ this }})
{% endif %}
QUALIFY ROW_NUMBER() OVER (PARTITION BY admission_id ORDER BY record_version DESC, extracted_at DESC) = 1
