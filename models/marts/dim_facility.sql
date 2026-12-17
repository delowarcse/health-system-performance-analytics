{{ config(materialized='table') }}

-- Type 2 facility dimension. The first version is opened at the beginning of time and the
-- current version closed at the end of time, so a point-in-time join never misses.

SELECT
    scd_id                                                                    AS facility_sk,
    facility_code,
    facility_name,
    zone,
    city,
    facility_type,
    inpatient_beds,
    ed_triage_model,
    CASE WHEN ROW_NUMBER() OVER (PARTITION BY facility_code ORDER BY valid_from) = 1
         THEN CAST('1900-01-01' AS TIMESTAMP_NTZ) ELSE valid_from END          AS valid_from,
    COALESCE(valid_to, CAST('9999-12-31' AS TIMESTAMP_NTZ))                    AS valid_to,
    is_current,
    ROW_NUMBER() OVER (PARTITION BY facility_code ORDER BY valid_from)         AS version
FROM {{ ref('snap_facilities') }}
