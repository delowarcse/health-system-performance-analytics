-- =====================================================================================
-- 02 Ingest: monthly Parquet extracts -> HSPA.RAW, append-only with load metadata.
-- Mirrors src/hspa/runner/loader.py (the local DuckDB equivalent).
-- Files land as  @HSPA.RAW.LANDING/<YYYY-MM>/<table>.parquet
-- =====================================================================================
USE ROLE HSPA_LOADER;
USE WAREHOUSE HSPA_LOAD_WH;
USE SCHEMA HSPA.RAW;

CREATE FILE FORMAT IF NOT EXISTS PARQUET_FF TYPE = PARQUET USE_LOGICAL_TYPE = TRUE;

-- Internal stage for the demo; in production an external stage on the extract bucket with a
-- storage integration (no keys in SQL):
--   CREATE STAGE LANDING URL = 's3://.../hspa/' STORAGE_INTEGRATION = HSPA_S3_INT FILE_FORMAT = PARQUET_FF;
CREATE STAGE IF NOT EXISTS LANDING FILE_FORMAT = PARQUET_FF DIRECTORY = (ENABLE = TRUE)
  COMMENT = 'Monthly source extracts, one folder per batch';

CREATE TABLE IF NOT EXISTS ED_VISITS (
    visit_id                 VARCHAR      NOT NULL,
    facility_code            VARCHAR      NOT NULL,
    patient_id               VARCHAR      NOT NULL,
    arrival_ts               TIMESTAMP_NTZ,
    triage_ts                TIMESTAMP_NTZ,
    ctas_level               NUMBER(1, 0),
    arrival_mode             VARCHAR,
    chief_complaint_group    VARCHAR,
    physician_assessment_ts  TIMESTAMP_NTZ,
    decision_to_admit_ts     TIMESTAMP_NTZ,
    departure_ts             TIMESTAMP_NTZ,
    disposition              VARCHAR,
    record_version           NUMBER(3, 0),
    extracted_at             TIMESTAMP_NTZ,
    _batch                   VARCHAR(7)   NOT NULL,
    _source_file             VARCHAR      NOT NULL,
    _loaded_at               TIMESTAMP_LTZ DEFAULT CURRENT_TIMESTAMP()
) CLUSTER BY (_batch) COMMENT = 'ED information system extract, one row per delivered record version';

CREATE TABLE IF NOT EXISTS ADMISSIONS (
    admission_id             VARCHAR      NOT NULL,
    facility_code            VARCHAR      NOT NULL,
    patient_id               VARCHAR      NOT NULL,
    admit_ts                 TIMESTAMP_NTZ,
    discharge_ts             TIMESTAMP_NTZ,
    admit_source             VARCHAR,
    ed_visit_id              VARCHAR,
    diagnosis_group          VARCHAR,
    discharge_disposition    VARCHAR,
    record_version           NUMBER(3, 0),
    extracted_at             TIMESTAMP_NTZ,
    _batch                   VARCHAR(7)   NOT NULL,
    _source_file             VARCHAR      NOT NULL,
    _loaded_at               TIMESTAMP_LTZ DEFAULT CURRENT_TIMESTAMP()
) CLUSTER BY (_batch);

CREATE TABLE IF NOT EXISTS FACILITIES (
    facility_code            VARCHAR      NOT NULL,
    facility_name            VARCHAR,
    zone                     VARCHAR,
    city                     VARCHAR,
    facility_type            VARCHAR,
    inpatient_beds           NUMBER(5, 0),
    ed_triage_model          VARCHAR,
    updated_at               VARCHAR,
    extracted_at             TIMESTAMP_NTZ,
    _batch                   VARCHAR(7)   NOT NULL,
    _source_file             VARCHAR      NOT NULL,
    _loaded_at               TIMESTAMP_LTZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE TABLE IF NOT EXISTS PATIENTS (
    patient_id               VARCHAR      NOT NULL,
    home_zone                VARCHAR,
    birth_year               NUMBER(4, 0),
    sex                      VARCHAR(1),
    chronic_conditions       NUMBER(2, 0),
    extracted_at             TIMESTAMP_NTZ,
    _batch                   VARCHAR(7)   NOT NULL,
    _source_file             VARCHAR      NOT NULL,
    _loaded_at               TIMESTAMP_LTZ DEFAULT CURRENT_TIMESTAMP()
);

-- ------------------------------------------------------------------ load one batch
-- COPY tracks loaded files for 64 days, so re-running is a no-op (idempotent like meta.load_log).
-- MATCH_BY_COLUMN_NAME tolerates column re-ordering in the extract; the batch is parsed from the path.
SET batch = '2026-11';

COPY INTO ED_VISITS
FROM (
    SELECT $1:visit_id, $1:facility_code, $1:patient_id, $1:arrival_ts, $1:triage_ts, $1:ctas_level,
           $1:arrival_mode, $1:chief_complaint_group, $1:physician_assessment_ts, $1:decision_to_admit_ts,
           $1:departure_ts, $1:disposition, $1:record_version, $1:extracted_at,
           SPLIT_PART(METADATA$FILENAME, '/', 1), METADATA$FILENAME, CURRENT_TIMESTAMP()
    FROM @LANDING
)
PATTERN = '.*ed_visits[.]parquet' ON_ERROR = ABORT_STATEMENT;

COPY INTO ADMISSIONS
FROM (
    SELECT $1:admission_id, $1:facility_code, $1:patient_id, $1:admit_ts, $1:discharge_ts, $1:admit_source,
           $1:ed_visit_id, $1:diagnosis_group, $1:discharge_disposition, $1:record_version, $1:extracted_at,
           SPLIT_PART(METADATA$FILENAME, '/', 1), METADATA$FILENAME, CURRENT_TIMESTAMP()
    FROM @LANDING
)
PATTERN = '.*admissions[.]parquet' ON_ERROR = ABORT_STATEMENT;

COPY INTO FACILITIES
FROM (
    SELECT $1:facility_code, $1:facility_name, $1:zone, $1:city, $1:facility_type, $1:inpatient_beds,
           $1:ed_triage_model, $1:updated_at, $1:extracted_at,
           SPLIT_PART(METADATA$FILENAME, '/', 1), METADATA$FILENAME, CURRENT_TIMESTAMP()
    FROM @LANDING
)
PATTERN = '.*facilities[.]parquet' ON_ERROR = ABORT_STATEMENT;

COPY INTO PATIENTS
FROM (
    SELECT $1:patient_id, $1:home_zone, $1:birth_year, $1:sex, $1:chronic_conditions, $1:extracted_at,
           SPLIT_PART(METADATA$FILENAME, '/', 1), METADATA$FILENAME, CURRENT_TIMESTAMP()
    FROM @LANDING
)
PATTERN = '.*patients[.]parquet' ON_ERROR = ABORT_STATEMENT;

-- Load audit: what arrived, from which file, and how many rows (compare to the extract manifest).
SELECT _batch, COUNT(*) AS rows_loaded, COUNT(DISTINCT _source_file) AS files, MAX(_loaded_at) AS loaded_at
FROM ED_VISITS GROUP BY _batch ORDER BY _batch DESC LIMIT 3;

-- Change capture for orchestration: tasks run only when new rows exist.
CREATE STREAM IF NOT EXISTS ED_VISITS_STREAM ON TABLE ED_VISITS APPEND_ONLY = TRUE;
