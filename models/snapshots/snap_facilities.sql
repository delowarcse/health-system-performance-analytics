{{ config(
    materialized='snapshot',
    unique_key='facility_code',
    updated_at='updated_at',
    check_cols=['facility_name', 'zone', 'facility_type', 'inpatient_beds', 'ed_triage_model']
) }}

-- SCD Type 2 history of facility attributes. Each run compares the tracked columns with the
-- current version; a change closes that version (valid_to) and opens a new one. Facts join to the
-- version that was valid at the time of the event, so a bed expansion or a new triage model is
-- attributed to the right period.

SELECT facility_code, facility_name, zone, city, facility_type, inpatient_beds, ed_triage_model, updated_at
FROM {{ ref('stg_facilities') }}
