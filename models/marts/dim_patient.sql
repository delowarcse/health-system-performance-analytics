{{ config(materialized='table') }}

SELECT
    MD5(patient_id)                                   AS patient_sk,
    patient_id,
    birth_year,
    sex,
    home_zone,
    chronic_conditions,
    CASE WHEN chronic_conditions = 0 THEN 'None'
         WHEN chronic_conditions <= 2 THEN '1-2'
         ELSE '3+' END                                AS chronic_band
FROM {{ ref('stg_patients') }}
