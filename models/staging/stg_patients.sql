{{ config(materialized='table') }}

SELECT
    patient_id,
    CAST(birth_year AS INTEGER)         AS birth_year,
    sex,
    home_zone,
    CAST(chronic_conditions AS INTEGER) AS chronic_conditions
FROM {{ source('raw', 'patients') }}
QUALIFY ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY extracted_at DESC) = 1
