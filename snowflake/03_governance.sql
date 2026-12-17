-- =====================================================================================
-- 03 Governance: classification tags, dynamic masking, zone-level row access, and the
-- secure reporting layer that Tableau connects to. Applied after the first model build.
-- =====================================================================================
USE ROLE SECURITYADMIN;
GRANT CREATE TAG, CREATE MASKING POLICY, CREATE ROW ACCESS POLICY ON SCHEMA HSPA.GOVERNANCE TO ROLE HSPA_TRANSFORMER;
GRANT APPLY MASKING POLICY ON ACCOUNT TO ROLE HSPA_TRANSFORMER;
GRANT APPLY ROW ACCESS POLICY ON ACCOUNT TO ROLE HSPA_TRANSFORMER;
GRANT APPLY TAG ON ACCOUNT TO ROLE HSPA_TRANSFORMER;

USE ROLE HSPA_TRANSFORMER;
USE WAREHOUSE HSPA_TRANSFORM_WH;
USE SCHEMA HSPA.GOVERNANCE;

-- ------------------------------------------------------------------ classification
CREATE TAG IF NOT EXISTS DATA_SENSITIVITY ALLOWED_VALUES 'phi_identifier', 'phi_quasi', 'operational'
  COMMENT = 'Health information sensitivity (HIA): drives masking and audit';

ALTER TABLE HSPA.MARTS.DIM_PATIENT    MODIFY COLUMN patient_id  SET TAG DATA_SENSITIVITY = 'phi_identifier';
ALTER TABLE HSPA.MARTS.DIM_PATIENT    MODIFY COLUMN birth_year  SET TAG DATA_SENSITIVITY = 'phi_quasi';
ALTER TABLE HSPA.MARTS.FCT_ADMISSIONS MODIFY COLUMN patient_id  SET TAG DATA_SENSITIVITY = 'phi_identifier';

-- ------------------------------------------------------------------ masking
-- Analysts get a stable keyed hash (joins still work, re-identification does not);
-- only the privacy-approved role sees the token itself.
CREATE MASKING POLICY IF NOT EXISTS MASK_PATIENT_ID AS (val VARCHAR) RETURNS VARCHAR ->
  CASE
    WHEN IS_ROLE_IN_SESSION('HSPA_PHI_READER') THEN val
    WHEN IS_ROLE_IN_SESSION('HSPA_TRANSFORMER') THEN val
    ELSE SHA2(val || 'hspa-pepper-from-secret', 256)
  END;

-- Birth year generalised to 5-year bands for anyone without PHI access.
CREATE MASKING POLICY IF NOT EXISTS MASK_BIRTH_YEAR AS (val NUMBER) RETURNS NUMBER ->
  CASE WHEN IS_ROLE_IN_SESSION('HSPA_PHI_READER') OR IS_ROLE_IN_SESSION('HSPA_TRANSFORMER') THEN val
       ELSE FLOOR(val / 5) * 5 END;

-- Tag-based: every column tagged phi_identifier is masked automatically, including new ones.
ALTER TAG DATA_SENSITIVITY SET MASKING POLICY MASK_PATIENT_ID;
ALTER TABLE HSPA.MARTS.DIM_PATIENT MODIFY COLUMN birth_year SET MASKING POLICY MASK_BIRTH_YEAR;

-- ------------------------------------------------------------------ row access by zone
CREATE TABLE IF NOT EXISTS ZONE_ENTITLEMENTS (role_name VARCHAR, zone VARCHAR)
  COMMENT = 'Which zones a role may see. A row with zone = ''*'' grants all zones.';
MERGE INTO ZONE_ENTITLEMENTS t USING (
    SELECT 'HSPA_TRANSFORMER' AS role_name, '*' AS zone UNION ALL
    SELECT 'HSPA_REPORTING', '*'                          UNION ALL
    SELECT 'HSPA_ANALYST', '*'
) s ON t.role_name = s.role_name AND t.zone = s.zone
WHEN NOT MATCHED THEN INSERT VALUES (s.role_name, s.zone);
-- e.g. a Calgary-only analyst role:  INSERT INTO ZONE_ENTITLEMENTS VALUES ('HSPA_ANALYST_CALGARY', 'Calgary');

CREATE ROW ACCESS POLICY IF NOT EXISTS ZONE_RAP AS (zone_value VARCHAR) RETURNS BOOLEAN ->
  EXISTS (
    SELECT 1 FROM HSPA.GOVERNANCE.ZONE_ENTITLEMENTS e
    WHERE IS_ROLE_IN_SESSION(e.role_name) AND (e.zone = '*' OR e.zone = zone_value)
  );

ALTER TABLE HSPA.MARTS.FCT_ED_VISITS  ADD ROW ACCESS POLICY ZONE_RAP ON (zone);
ALTER TABLE HSPA.MARTS.FCT_ADMISSIONS ADD ROW ACCESS POLICY ZONE_RAP ON (zone);

-- ------------------------------------------------------------------ reporting layer (Tableau)
-- Secure views hide their definition and block optimiser-based inference. Small-cell
-- suppression: counts under 5 are withheld in anything that leaves the analytics team.
USE SCHEMA HSPA.REPORTING;

CREATE OR REPLACE SECURE VIEW V_ED_MONTHLY AS
SELECT month_start, geo_level, geo_key, zone,
       IFF(visits < 5, NULL, visits) AS visits,
       admit_pct, lwbs_pct, return_72h_pct,
       los_discharged_p90_h, los_admitted_p90_h, pia_p90_h, boarding_p90_h
FROM HSPA.MARTS.AGG_ED_MONTHLY_ROLLUP;

CREATE OR REPLACE SECURE VIEW V_ED_DAILY AS
SELECT d.*, f.facility_name, f.facility_type
FROM HSPA.MARTS.AGG_ED_DAILY d
JOIN HSPA.MARTS.DIM_FACILITY f ON f.facility_code = d.facility_code AND f.is_current;

CREATE OR REPLACE SECURE VIEW V_READMISSION_OE AS
SELECT * FROM HSPA.ANALYTICS.READMISSION_FACILITY;

CREATE OR REPLACE SECURE VIEW V_SPC_WEEKLY AS
SELECT * FROM HSPA.ANALYTICS.SPC_WEEKLY;

-- ------------------------------------------------------------------ audit
-- Who read patient-level data in the last 7 days (ACCESS_HISTORY, Enterprise edition).
SELECT ah.query_start_time, ah.user_name, obj.value:"objectName"::STRING AS object_name
FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY ah,
     LATERAL FLATTEN(ah.base_objects_accessed) obj
WHERE obj.value:"objectName"::STRING ILIKE 'HSPA.MARTS.DIM_PATIENT'
  AND ah.query_start_time >= DATEADD(day, -7, CURRENT_TIMESTAMP())
ORDER BY ah.query_start_time DESC;
