"""Publish warehouse marts as Tableau Hyper extracts.

Two extracts:

* ``ed_performance_summary.hyper`` - small, aggregated (monthly rollup, daily facility KPIs,
  inpatient census, risk-adjusted readmission, SPC). Committed to the repo so a reviewer can
  open it in Tableau Desktop / Public straight away.
* ``ed_star.hyper`` - the full visit-level star schema (fact + conformed dimensions) for
  ad-hoc analysis. Generated locally, gitignored.

Data moves DuckDB -> Parquet -> Hyper via Hyper's native ``external()`` reader, so no rows pass
through Python. Each table is read back and row-counted against the warehouse.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import duckdb
from tableauhyperapi import Connection, CreateMode, HyperProcess, Telemetry, escape_string_literal

from . import config as C

SUMMARY = {
    "monthly_rollup": "SELECT * FROM marts.agg_ed_monthly_rollup",
    "ed_daily": "SELECT * FROM marts.agg_ed_daily",
    "inpatient_census": "SELECT * FROM marts.agg_inpatient_daily_census",
    "facility": "SELECT * FROM marts.dim_facility",
    "readmission_oe": "SELECT * FROM analytics.readmission_facility",
    "spc_weekly": "SELECT * FROM analytics.spc_weekly",
    "forecast_backtest": "SELECT * FROM analytics.forecast_backtest",
}
STAR = {
    "fct_ed_visits": "SELECT * FROM marts.fct_ed_visits",
    "fct_admissions": "SELECT * FROM marts.fct_admissions",
    "dim_facility": "SELECT * FROM marts.dim_facility",
    "dim_patient": "SELECT * FROM marts.dim_patient",
    "dim_date": "SELECT * FROM marts.dim_date",
}


def _write(con: duckdb.DuckDBPyConnection, tables: dict[str, str], target: Path, tmp: Path) -> dict[str, int]:
    target.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU,
                      parameters={"log_config": "", "log_dir": str(tmp)}) as hyper, \
            Connection(hyper.endpoint, str(target), CreateMode.CREATE_AND_REPLACE) as hc:
        hc.catalog.create_schema_if_not_exists("Extract")
        for name, sql in tables.items():
            pq = tmp / f"{name}.parquet"
            con.execute(f"COPY ({sql}) TO '{pq}' (FORMAT parquet)")
            hc.execute_command(
                f'CREATE TABLE "Extract"."{name}" AS SELECT * FROM external({escape_string_literal(str(pq))})')
            got = hc.execute_scalar_query(f'SELECT COUNT(*) FROM "Extract"."{name}"')
            want = con.execute(f"SELECT COUNT(*) FROM ({sql})").fetchone()[0]
            if got != want:
                raise RuntimeError(f"{target.name}:{name} row count {got} != warehouse {want}")
            counts[name] = int(got)
    return counts


def export(full: bool = True, db_path=C.WAREHOUSE) -> dict:
    out = C.TABLEAU_OUT
    con = duckdb.connect(str(db_path), read_only=True)
    res = {}
    with tempfile.TemporaryDirectory() as td:
        res["ed_performance_summary.hyper"] = _write(con, SUMMARY, out / "ed_performance_summary.hyper", Path(td))
        if full:
            res["ed_star.hyper"] = _write(con, STAR, out / "ed_star.hyper", Path(td))
    con.close()
    return res
