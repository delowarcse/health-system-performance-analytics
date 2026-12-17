{{ config(materialized='view') }}

-- Current facility attributes: the most recent snapshot received.
-- History is not kept here; snap_facilities records it as an SCD Type 2 table.

SELECT
    facility_code,
    facility_name,
    zone,
    city,
    facility_type,
    CAST(inpatient_beds AS INTEGER)    AS inpatient_beds,
    ed_triage_model,
    CAST(updated_at AS TIMESTAMP_NTZ)  AS updated_at
FROM {{ source('raw', 'facilities') }}
QUALIFY ROW_NUMBER() OVER (PARTITION BY facility_code ORDER BY extracted_at DESC) = 1
