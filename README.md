# Health System Performance Analytics

**Emergency department and inpatient flow analytics, end to end: a Snowflake SQL warehouse, Python models and Tableau extracts, served as an interactive dashboard.**

[![CI](https://github.com/delowarcse/health-system-performance-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/delowarcse/health-system-performance-analytics/actions/workflows/ci.yml)
[![Live dashboard](https://img.shields.io/badge/dashboard-live-257de0)](https://delowarcse.github.io/health-system-performance-analytics/)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab)
![SQL](https://img.shields.io/badge/SQL-Snowflake%20dialect-29b5e8)
![Tableau](https://img.shields.io/badge/Tableau-Hyper%20extracts-e97627)
![Tests](https://img.shields.io/badge/data%20tests-74%20passing-0aac23)

**[Open the live dashboard →](https://delowarcse.github.io/health-system-performance-analytics/)**

![Dashboard, light theme](docs/figures/dashboard_light.png)

> All data is **simulated**: 12 fictional hospitals across Alberta's five health zones, December 2024 to November 2026
> (728,558 ED visits, 140,787 admissions). Facility names are invented. Three real-world effects are planted in the
> simulation so that the analytics can be checked against a known answer.

---

## What it answers

| Question | Where | Method |
|---|---|---|
| Are EDs meeting length-of-stay, time-to-physician and LWBS targets? | KPI tiles, scorecard | Exact percentiles per geography and period, compared with the prior period |
| Did the new physician-in-triage model at Bowmont actually work? | Control chart | XmR chart, limits re-based at the change date from the SCD2 dimension: p90 wait fell **2 h 20 min → 1 h 29 min (−37%)** |
| How many patients will arrive in the next 90 days? | Visits chart | ETS vs seasonal naive vs Poisson GLM, rolling-origin backtest. ETS wins (MASE 0.85, MAPE 3.4%) |
| Which hospital has more readmissions than its patient mix explains? | Funnel plot | Case-mix logistic model (AUC 0.71, calibrated), O/E ratio with exact Poisson limits. Flags Badlands (O/E 1.40, beyond 99.8%) |
| Where does boarding hurt, and when? | Occupancy, hourly census | Sweep-line hourly census in SQL; 11 of 12 sites run above 85% occupancy |

## Architecture

```mermaid
flowchart LR
  A[Monthly extracts<br/>Parquet, late-arriving versions] --> B[RAW<br/>append-only + load log]
  B --> C[STAGING<br/>incremental MERGE, QUALIFY]
  B --> D[SNAPSHOTS<br/>SCD2 facility history]
  C --> E[INTERMEDIATE<br/>point-in-time joins,<br/>72 h returns, readmissions]
  D --> E
  E --> F[MARTS<br/>star schema, hourly census,<br/>GROUPING SETS rollups]
  F --> G[Python analytics<br/>SPC, forecasting, risk adjustment]
  G --> H[(ANALYTICS)]
  F --> I[Tableau .hyper]
  H --> I
  F --> J[Web dashboard<br/>GitHub Pages]
  H --> J
```

One codebase, two engines. Models are written in **Snowflake SQL**. A small dbt-style runner (`src/hspa/runner`)
compiles them, transpiles each statement to DuckDB with sqlglot so the whole warehouse builds on a laptop in about a minute,
and writes the Snowflake text to `target/` for deployment. The SQL that is tested locally is the SQL that ships.

## Skills shown

### SQL and Snowflake
- **Dimensional model**: `fct_ed_visits`, `fct_admissions` and an hourly census fact, conformed `dim_facility` (SCD2), `dim_patient` and `dim_date` with Alberta fiscal years.
- **Incremental loads**: each monthly batch is replayed in order; staging tables `MERGE` on the business key, and `QUALIFY ROW_NUMBER()` keeps the latest record version. Visits still in the department at month end are completed by the next batch. A test proves replay equals full refresh.
- **SCD Type 2 snapshot** with MD5 change detection. Facts join to the version valid *at arrival time*, so a bed expansion is attributed to the right period.
- **Performance**: the hourly ED census uses a sweep-line (±1 events + running `SUM() OVER`) instead of an interval join: **~30 s → 0.6 s**. A test checks it against the brute-force definition.
- **Analytical SQL**: `PERCENTILE_CONT`, `GROUPING SETS` rollups (facility/zone/province in one pass), recursive date and hour spines, window-function readmission logic (`MIN() OVER (... ROWS BETWEEN 1 FOLLOWING ...)`).
- **74 data tests** declared in YAML (unique, not_null, relationships, accepted_values, ranges, expressions, freshness), with severities.
- **Snowflake platform** (`snowflake/`):
  - role hierarchy with managed-access schemas and future grants
  - workload-isolated warehouses and a resource monitor
  - `COPY INTO` with `METADATA$FILENAME`
  - streams, and a task graph that runs only when new data lands, with a finaliser task
  - `EXECUTE IMMEDIATE FROM @stage`
  - tag-based masking of patient identifiers, a zone row-access policy, secure views with small-cell suppression, and an `ACCESS_HISTORY` audit query
- **`hspa deploy`** compiles the DAG into ordered deployment scripts, parses every statement with sqlglot's Snowflake dialect, and turns the data tests into a Snowflake Scripting block that raises on failure. Optional key-pair execution is available through the connector.

### Python
- **Statistical process control** (`analytics/spc.py`): XmR charts, four run rules, and phases re-based at known process changes.
- **Forecasting** (`analytics/forecast.py`): three models, rolling-origin backtesting, and prediction intervals from out-of-sample residuals.
- **Risk adjustment** (`analytics/readmission.py`):
  - logistic regression vs gradient boosting on cross-validated predictions
  - calibration checks
  - O/E ratios and an exact Poisson funnel
  - a test proves it flags the true outlier and *not* the hospital that simply treats sicker patients
- **Simulation** (`generate.py`), fully vectorised:
  - patient frailty and acuity
  - crowding-dependent waits
  - occupancy-driven boarding
  - readmissions that generate their own ED visits
- **Engineering**: packaged CLI, 21 pytest tests (unit and integration), ruff, and GitHub Actions CI that rebuilds the warehouse and redeploys the dashboard.

### Tableau
- `hspa tableau` writes **Hyper extracts** with the Tableau Hyper API (Parquet → `external()`, with a row-count check against the warehouse):
  - a committed summary extract you can open straight away: [`tableau/extracts/ed_performance_summary.hyper`](tableau/extracts/ed_performance_summary.hyper)
  - a full star-schema extract, generated locally
- [`tableau/README.md`](tableau/README.md) covers the relationship model, LOD and table calculations, parameters, and the dashboard layout. In production the workbook connects to the Snowflake secure views, where masking and row access apply.

### Dashboard UI
No framework and no chart library: hand-written SVG, about 900 lines of JavaScript, a 510 KB data file, and fast first paint.
- One filter row (period first, then geography) drives every chart. The state is kept in the URL, so views can be shared.
- KPI tiles show the value, change vs the prior period, target status, and a sparkline.
- Crosshair tooltips on line charts and per-mark hover on bars, cells and dots. Arrow keys move the crosshair.
- Every chart has a **Chart / Table** toggle. The scorecard sorts, and its rows focus the dashboard.
- Light and dark themes are designed separately, not inverted.
- Accessibility:
  - fixed-order, colour-blind-safe categorical palette and a single-hue sequential ramp
  - status always shown with an icon and a label, never colour alone
  - no dual axes
  - reduced-motion and print styles

![Dashboard, dark theme](docs/figures/dashboard_dark.png)

## Run it

```bash
make setup     # virtualenv + install (Python 3.11+)
make all       # simulate -> build warehouse -> analytics -> Tableau -> Snowflake scripts  (~2 min)
make test      # 21 tests
make serve     # http://localhost:8000
```

Individual steps: `python -m hspa generate | build | publish | tableau | deploy | figures`.

To deploy to Snowflake:
1. Run `snowflake/01_platform.sql` through `04_orchestration.sql` in order.
2. Set `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER` and `SNOWFLAKE_PRIVATE_KEY_FILE`.
3. Run `python -m hspa deploy --execute`.

## Repository layout

```
models/            Snowflake SQL models + schema.yml docs and tests (staging, snapshots, intermediate, marts)
snowflake/         platform DDL: RBAC, ingestion, governance, task graph
src/hspa/
  runner/          dbt-style runner: Jinja, DAG, materializations, data tests, loader
  analytics/       spc.py, forecast.py, readmission.py
  generate.py      source-system simulator          build.py    batch replay + full build
  publish.py       analytics -> warehouse + JSON    tableau.py  Hyper extracts
  deploy.py        Snowflake deployment scripts     cli.py      `hspa` command
site/              dashboard (index.html, styles.css, app.js, data/dashboard.json)
tableau/           extracts and Tableau guide
tests/             unit tests (runner, analytics) + integration tests (warehouse, artefacts)
```

## Design notes

- **Percentiles are never averaged.** Every p90 for a zone, a province or a period is computed from visit-level data (`GROUPING SETS`, or precomputed per filter combination for the dashboard).
- **Control-chart limits are re-based only at explained changes.** Those changes are read from the SCD2 history; automatic change-point re-basing is available but off by default. Winter crowding therefore shows up as special cause, which it is.
- **The simpler readmission model is kept.** Gradient boosting matches logistic regression (AUC 0.707 vs 0.708) and adds nothing. The logistic model gives readable odds ratios and is easier to defend to clinicians.
- **Privacy:**
  - patient identifiers are pseudonymous tokens
  - masking and row-access policies apply in Snowflake
  - Tableau reads secure views with small-cell suppression
