# Tableau layer

Two Hyper extracts are produced by `hspa tableau` (`src/hspa/tableau.py`). Data moves
DuckDB → Parquet → Hyper through Hyper's own `external()` reader, and every table's row count
is checked against the warehouse after loading.

| Extract | Committed | Tables | Use |
|---|---|---|---|
| `extracts/ed_performance_summary.hyper` | yes (≈0.7 MB) | `monthly_rollup`, `ed_daily`, `inpatient_census`, `facility`, `readmission_oe`, `spc_weekly`, `forecast_backtest` | Executive dashboard; opens in Tableau Desktop or Tableau Public with no setup |
| `extracts/ed_star.hyper` | no (≈55 MB, rebuilt locally) | `fct_ed_visits`, `fct_admissions`, `dim_facility`, `dim_patient`, `dim_date` | Visit-level analysis with relationships (logical layer) |

In production the same workbook points at the Snowflake `HSPA.REPORTING` secure views
(`snowflake/03_governance.sql`), using the `SVC_HSPA_TABLEAU` key-pair user on `HSPA_BI_WH`.
Row-access and masking policies then apply in Snowflake, so a Calgary-only analyst sees only
Calgary rows in Tableau without any user filter in the workbook.

## Data model (ed_star.hyper)

Relationships (not joins), so each fact keeps its own level of detail:

```
fct_ed_visits.facility_sk  ── dim_facility.facility_sk     (SCD2 version valid at arrival)
fct_ed_visits.patient_sk   ── dim_patient.patient_sk
fct_ed_visits.date_key     ── dim_date.date_key
fct_admissions.facility_sk ── dim_facility.facility_sk
fct_admissions.ed_visit_id ── fct_ed_visits.visit_id
```

## Calculated fields

Percentiles are computed in the extract, not averaged: an average of facility p90s is not the
provincial p90. LOD expressions keep the denominators right when the view is filtered.

```
// ED stay p90, discharged patients (hours)
PERCENTILE(IF [Disposition] = 'DISCHARGED' THEN [Ed Los Min] END, 0.9) / 60

// LWBS rate: share of all visits, robust to filters on disposition
SUM(IIF([Is Lwbs], 1, 0)) / SUM({ FIXED [Facility Code], [Date Key] : COUNT([Visit Id]) })

// Facility share of the zone's visits (unaffected by a facility filter)
COUNT([Visit Id]) / SUM({ FIXED [Zone] : COUNT([Visit Id]) })

// Frequent users: patients with 4+ ED visits in the fiscal year
{ FIXED [Patient Sk], [Fiscal Year] : COUNTD([Visit Id]) } >= 4

// Target status (KPI tiles; shape + colour + label, never colour alone)
IF [ED stay p90 discharged] <= [Target LOS Discharged] THEN 'Meets target'
ELSEIF [ED stay p90 discharged] <= [Target LOS Discharged] * 1.1 THEN 'Within 10%'
ELSE 'Misses target' END

// Change vs prior period (table calculation, along Month)
(ZN(SUM([Visits])) - LOOKUP(ZN(SUM([Visits])), -12)) / ABS(LOOKUP(ZN(SUM([Visits])), -12))

// 7-day moving average (table calculation, along Visit Date)
WINDOW_AVG(SUM([Visits]), -6, 0)

// Risk-adjusted readmission rate (from readmission_oe)
[Oe Ratio] * { FIXED : SUM([Observed]) / SUM([Index Stays]) } * 100

// SPC special-cause flag for colour/shape on the control chart
IF [Sig Outside] THEN 'Beyond 3σ' ELSEIF [Sig Shift] THEN 'Shift (7 points)'
ELSEIF [Sig Trend] THEN 'Trend' ELSEIF [Sig Two Of Three] THEN '2 of 3 beyond 2σ'
ELSE 'Common cause' END
```

Parameters: `Target LOS Discharged` (8 h), `Target PIA` (3 h), `Target LWBS` (5 %),
`Period` (3/6/12/24 months), `Geography Level` (Province / Zone / Facility, which drives a
`CASE` on `geo_level` in `monthly_rollup`).

## Dashboard design (mirrors the web dashboard in `site/`)

1. **Filter row** at the top: Period parameter first, then Geography. One row, applied to all sheets.
2. **KPI tiles**: value, change vs prior period, target status (shape + label), sparkline.
3. **ED visits per day**: daily line, 7-day average, forecast band from `forecast_backtest`'s winning model.
4. **Arrivals heatmap**: weekday × hour, single-hue sequential palette.
5. **Control chart**: `spc_weekly` with centre line and limits as reference lines per phase.
   Phases break at the SCD2 change dates in `facility`.
6. **Funnel plot**: `readmission_oe`, O/E against expected count, with 95 % and 99.8 % limits.
7. **Scorecard**: facility table with target status icons; selecting a row filters the dashboard (dashboard action).

Colours: one categorical palette in fixed order; status colours (good / warning / critical) used only
for target status, always with an icon and a label. No dual axes.
