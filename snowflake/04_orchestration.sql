-- =====================================================================================
-- 04 Orchestration: a serverless task graph that runs the monthly refresh only when new
-- data has landed. The SQL it executes is the runner's compiled Snowflake output
-- (`hspa deploy` writes target/deploy/snowflake/*.sql), uploaded to a stage, so the code
-- that runs in Snowflake is exactly the code tested locally.
-- =====================================================================================
USE ROLE HSPA_TRANSFORMER;
USE SCHEMA HSPA.REPORTING;

CREATE STAGE IF NOT EXISTS HSPA.REPORTING.DEPLOY COMMENT = 'Compiled model SQL from CI';
-- PUT file://target/deploy/snowflake/*.sql @HSPA.REPORTING.DEPLOY AUTO_COMPRESS = FALSE OVERWRITE = TRUE;

CREATE TABLE IF NOT EXISTS HSPA.REPORTING.BATCH_ARRIVALS (batch VARCHAR, ed_rows NUMBER, detected_at TIMESTAMP_LTZ);

-- Root: wakes hourly but only runs when the RAW stream has rows (no credits burned otherwise).
CREATE OR REPLACE TASK T00_REFRESH_ROOT
  WAREHOUSE = HSPA_TRANSFORM_WH
  SCHEDULE = 'USING CRON 0 * * * * America/Edmonton'
  WHEN SYSTEM$STREAM_HAS_DATA('HSPA.RAW.ED_VISITS_STREAM')
AS
  -- DML on the stream advances its offset, so the next run waits for the next batch
  INSERT INTO HSPA.REPORTING.BATCH_ARRIVALS
  SELECT _batch, COUNT(*), CURRENT_TIMESTAMP() FROM HSPA.RAW.ED_VISITS_STREAM GROUP BY _batch;

CREATE OR REPLACE TASK T10_STAGING
  WAREHOUSE = HSPA_TRANSFORM_WH AFTER T00_REFRESH_ROOT
AS EXECUTE IMMEDIATE FROM @HSPA.REPORTING.DEPLOY/10_staging.sql;

CREATE OR REPLACE TASK T20_SNAPSHOTS
  WAREHOUSE = HSPA_TRANSFORM_WH AFTER T10_STAGING
AS EXECUTE IMMEDIATE FROM @HSPA.REPORTING.DEPLOY/20_snapshots.sql;

CREATE OR REPLACE TASK T30_MARTS
  WAREHOUSE = HSPA_TRANSFORM_WH AFTER T20_SNAPSHOTS
AS EXECUTE IMMEDIATE FROM @HSPA.REPORTING.DEPLOY/30_intermediate_marts.sql;

CREATE OR REPLACE TASK T40_TESTS
  WAREHOUSE = HSPA_TRANSFORM_WH AFTER T30_MARTS
AS EXECUTE IMMEDIATE FROM @HSPA.REPORTING.DEPLOY/40_tests.sql;   -- raises if any error-severity test fails

-- Finaliser: always runs, records the outcome of the graph for the run log / alerting.
CREATE TABLE IF NOT EXISTS HSPA.REPORTING.REFRESH_LOG (graph_run_id VARCHAR, finished_at TIMESTAMP_LTZ, state VARCHAR);
CREATE OR REPLACE TASK T99_FINALIZE
  WAREHOUSE = HSPA_TRANSFORM_WH FINALIZE = T00_REFRESH_ROOT
AS
  INSERT INTO HSPA.REPORTING.REFRESH_LOG
  SELECT SYSTEM$TASK_RUNTIME_INFO('CURRENT_TASK_GRAPH_RUN_GROUP_ID'), CURRENT_TIMESTAMP(),
         (SELECT IFF(COUNT_IF(state = 'FAILED') > 0, 'FAILED', 'SUCCEEDED')
            FROM TABLE(INFORMATION_SCHEMA.CURRENT_TASK_GRAPHS()));

ALTER TASK T99_FINALIZE RESUME;
ALTER TASK T40_TESTS RESUME;
ALTER TASK T30_MARTS RESUME;
ALTER TASK T20_SNAPSHOTS RESUME;
ALTER TASK T10_STAGING RESUME;
ALTER TASK T00_REFRESH_ROOT RESUME;

-- Monitoring: last 10 graph runs with durations.
SELECT name, state, scheduled_time, completed_time,
       DATEDIFF('second', query_start_time, completed_time) AS seconds, error_message
FROM TABLE(INFORMATION_SCHEMA.TASK_HISTORY(RESULT_LIMIT => 50))
WHERE name LIKE 'T%'
ORDER BY scheduled_time DESC
LIMIT 10;
