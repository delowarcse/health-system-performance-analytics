"""Run the Python analytics on the marts and publish results.

* analytics.* tables back into the warehouse (so Tableau / SQL users see the same numbers)
* site/data/dashboard.json for the web dashboard
"""
from __future__ import annotations

import json
import math
from datetime import UTC, datetime

import duckdb
import numpy as np
import pandas as pd

from . import config as C
from .analytics import forecast, readmission, spc

PERIODS = {"3m": 3, "6m": 6, "12m": 12, "24m": 24}
KPI_SQL = """
SELECT
    {geo}                                                                                   AS geo_key,
    COUNT(*)                                                                                AS visits,
    COUNT(*) / NULLIF(DATEDIFF('day', CAST(? AS DATE), CAST(? AS DATE)), 0)                 AS visits_per_day,
    100 * AVG(IFF(is_admitted, 1, 0))                                                       AS admit_pct,
    100 * AVG(IFF(is_lwbs, 1, 0))                                                           AS lwbs_pct,
    100 * AVG(CASE WHEN disposition = 'DISCHARGED' THEN IFF(is_return_72h, 1, 0) END)       AS return_72h_pct,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY CASE WHEN disposition = 'DISCHARGED' THEN ed_los_min END) / 60.0 AS los_dis_p90,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY CASE WHEN is_admitted THEN ed_los_min END) / 60.0              AS los_adm_p90,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY wait_to_physician_min) / 60.0              AS pia_p90,
    PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY boarding_min) / 60.0                       AS boarding_p90
FROM marts.fct_ed_visits
WHERE NOT is_open AND arrival_ts >= CAST(? AS DATE) AND arrival_ts < CAST(? AS DATE)
GROUP BY {group}
"""
READMIT_SQL = """
SELECT {geo} AS geo_key, COUNT(*) AS index_stays, 100 * AVG(IFF(is_readmitted_30d, 1, 0)) AS readmit_pct
FROM marts.fct_admissions
WHERE is_index_stay AND discharge_ts >= CAST(? AS DATE) AND discharge_ts < CAST(? AS DATE)
GROUP BY {group}
"""
GEO = [("'Alberta'", "1"), ("zone", "zone"), ("facility_code", "facility_code")]


def _q(con, sql: str, params=()) -> pd.DataFrame:
    from .runner.project import Project
    return con.execute(Project.transpile(sql)[0], list(params)).df()


def _clean(obj):
    """JSON-safe: NaN/inf -> None, numpy -> python, timestamps -> ISO dates, round floats."""
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.strftime("%Y-%m-%d")
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        return None if not math.isfinite(obj) else round(float(obj), 4)
    if isinstance(obj, np.bool_):
        return bool(obj)
    return obj


def _records(df: pd.DataFrame) -> list:
    return _clean(df.to_dict(orient="records"))


def kpis(con) -> dict:
    end = pd.Timestamp(C.END) + pd.Timedelta(days=1)
    out: dict = {}
    for pname, months in PERIODS.items():
        cur_start = end - pd.DateOffset(months=months)
        prev_start = cur_start - pd.DateOffset(months=months)
        for label, (a, b) in (("current", (cur_start, end)), ("previous", (prev_start, cur_start))):
            if a < pd.Timestamp(C.START):
                continue
            frames = []
            for geo, group in GEO:
                k = _q(con, KPI_SQL.format(geo=geo, group=group), (a.date(), b.date(), a.date(), b.date()))
                r = _q(con, READMIT_SQL.format(geo=geo, group=group), (a.date(), b.date()))
                frames.append(k.merge(r, on="geo_key", how="left"))
            df = pd.concat(frames)
            for row in _records(df):
                out.setdefault(row.pop("geo_key"), {}).setdefault(pname, {})[label] = row
    return out


def run(db_path=C.WAREHOUSE) -> dict:
    con = duckdb.connect(str(db_path))
    fac = con.execute("SELECT * FROM marts.dim_facility WHERE is_current ORDER BY facility_code").df()
    changes = con.execute("SELECT facility_code, valid_from, inpatient_beds, ed_triage_model FROM marts.dim_facility "
                          "WHERE version > 1 ORDER BY valid_from").df()

    # ---------------- daily volume by geography
    daily = con.execute("""
        SELECT visit_date, facility_code, zone, visits FROM marts.agg_ed_daily ORDER BY visit_date""").df()
    dates = pd.date_range(C.START, C.END, freq="D")
    piv_f = daily.pivot_table(index="visit_date", columns="facility_code", values="visits", aggfunc="sum").reindex(dates).fillna(0)
    piv_z = daily.pivot_table(index="visit_date", columns="zone", values="visits", aggfunc="sum").reindex(dates).fillna(0)
    series = {"Alberta": piv_f.sum(axis=1)} | {z: piv_z[z] for z in piv_z} | {f: piv_f[f] for f in piv_f}

    # ---------------- forecasts (province + zones)
    fcs, backtests = {}, []
    for key in ["Alberta"] + C.ZONES:
        y = series[key].astype(float)
        y.index = pd.DatetimeIndex(y.index)
        res = forecast.forecast(y, horizon=90)
        fcs[key] = {"best_model": res["best_model"], "backtest": _records(res["backtest"]),
                    "forecast": _records(res["forecast"])}
        backtests.append(res["backtest"].assign(geo_key=key))
    backtest_df = pd.concat(backtests, ignore_index=True)

    # ---------------- SPC: weekly p90 wait to physician and boarding, per facility and province
    wk = con.execute("""
        SELECT facility_code, DATE_TRUNC('week', arrival_ts) AS week,
               QUANTILE_CONT(wait_to_physician_min, 0.9) / 60 AS pia_p90,
               QUANTILE_CONT(boarding_min, 0.9) / 60 AS boarding_p90,
               QUANTILE_CONT(CASE WHEN disposition = 'DISCHARGED' THEN ed_los_min END, 0.9) / 60 AS los_dis_p90
        FROM marts.fct_ed_visits WHERE NOT is_open GROUP BY ALL ORDER BY 1, 2""").df()
    first_full = pd.Timestamp(C.START) + pd.Timedelta(days=(7 - pd.Timestamp(C.START).dayofweek) % 7)
    last_full = pd.Timestamp(C.END) - pd.Timedelta(days=pd.Timestamp(C.END).dayofweek + 1)
    wk = wk[(wk.week >= first_full) & (wk.week <= last_full - pd.Timedelta(days=6))]
    spc_out, spc_rows = {}, []
    for code in fac.facility_code:
        brk = changes[changes.facility_code == code].valid_from.tolist()
        spc_out[code] = {}
        for metric in ("pia_p90", "boarding_p90", "los_dis_p90"):
            s = wk[wk.facility_code == code].set_index("week")[metric]
            df, phases = spc.phased_xmr(s, breaks=brk)
            spc_out[code][metric] = {
                "phases": [{"start": s.index[p.start], "end": s.index[p.end - 1], "centre": p.centre,
                            "ucl": p.centre + 3 * p.sigma, "lcl": max(p.centre - 3 * p.sigma, 0)} for p in phases],
                "points": [[r.period, r.value, r.centre, r.ucl, r.lcl,
                            "outside" if r.sig_outside else "shift" if r.sig_shift else
                            "trend" if r.sig_trend else "two_of_three" if r.sig_two_of_three else ""]
                           for r in df.itertuples()],
            }
            spc_rows.append(df.assign(facility_code=code, metric=metric))
    spc_df = pd.concat(spc_rows, ignore_index=True)

    # ---------------- readmission risk adjustment
    stays = con.execute("SELECT * FROM marts.fct_admissions WHERE is_index_stay").df()
    ra = readmission.risk_adjust(stays)

    # ---------------- arrival heatmap (day of week x hour), CTAS profile, monthly rollup, census
    heat = con.execute("""
        SELECT facility_code, zone, ISODOW(arrival_ts) AS dow, HOUR(arrival_ts) AS hour, COUNT(*) AS visits
        FROM marts.fct_ed_visits GROUP BY ALL""").df()
    n_weeks = len(dates) / 7

    def heat_for(df):
        m = np.zeros((7, 24))
        for r in df.groupby(["dow", "hour"]).visits.sum().items():
            (d, h), v = r
            m[d - 1, h] = v / n_weeks
        return np.round(m, 2).tolist()
    heatmap = {"Alberta": heat_for(heat)} | {z: heat_for(heat[heat.zone == z]) for z in C.ZONES} | \
              {f: heat_for(heat[heat.facility_code == f]) for f in fac.facility_code}

    ctas = con.execute("""
        SELECT facility_code, zone, ctas_level, COUNT(*) AS visits,
               QUANTILE_CONT(ed_los_min, 0.5) / 60 AS los_p50, QUANTILE_CONT(ed_los_min, 0.9) / 60 AS los_p90,
               QUANTILE_CONT(wait_to_physician_min, 0.9) / 60 AS pia_p90, 100 * AVG(IFF(is_admitted, 1, 0)) AS admit_pct
        FROM marts.fct_ed_visits WHERE NOT is_open GROUP BY GROUPING SETS ((facility_code, zone, ctas_level), (zone, ctas_level), (ctas_level))
    """.replace("IFF(is_admitted, 1, 0)", "CASE WHEN is_admitted THEN 1 ELSE 0 END")).df()
    ctas["geo_key"] = ctas.facility_code.fillna(ctas.zone).fillna("Alberta")
    monthly = con.execute("SELECT * FROM marts.agg_ed_monthly_rollup ORDER BY month_start, geo_level, geo_key").df()
    census = con.execute("""
        SELECT facility_code, zone, DATE_TRUNC('month', calendar_date) AS month, AVG(occupancy_pct) AS occupancy_pct,
               MAX(inpatient_beds) AS beds FROM marts.agg_inpatient_daily_census
        WHERE calendar_date >= CAST(? AS DATE) + INTERVAL 1 MONTH  -- first month is census warm-up
        GROUP BY ALL ORDER BY 3, 1""", [C.START]).df()
    ed_census = con.execute("""
        SELECT facility_code, hour_of_day, AVG(patients_in_ed) AS patients, AVG(boarders) AS boarders
        FROM marts.fct_ed_hourly_census GROUP BY ALL ORDER BY 1, 2""").df()

    # ---------------- write analytics back to the warehouse
    con.execute("CREATE SCHEMA IF NOT EXISTS analytics")
    for name, df in {"readmission_facility": ra["facility"], "readmission_model_performance": ra["performance"],
                     "readmission_odds_ratios": ra["odds_ratios"], "forecast_backtest": backtest_df,
                     "spc_weekly": spc_df}.items():
        con.register("df_", df)
        con.execute(f"CREATE OR REPLACE TABLE analytics.{name} AS SELECT * FROM df_")
        con.unregister("df_")

    tests = json.loads((C.TARGET / "test_results.json").read_text())
    manifest = json.loads((C.TARGET / "manifest.json").read_text())
    run_res = json.loads((C.TARGET / "run_results.json").read_text())
    payload = {
        "meta": {
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "start": C.START, "end": C.END, "targets": C.TARGETS,
            "facilities": _records(fac[["facility_code", "facility_name", "zone", "city", "facility_type",
                                        "inpatient_beds", "ed_triage_model"]]),
            "zones": C.ZONES,
            "changes": _records(changes),
        },
        "kpis": kpis(con),
        "daily": {"dates": [d.strftime("%Y-%m-%d") for d in dates],
                  "series": {k: [int(v) for v in s.values] for k, s in series.items()}},
        "monthly": _records(monthly[["month_start", "geo_level", "geo_key", "visits", "admit_pct", "lwbs_pct",
                                     "return_72h_pct", "los_discharged_p90_h", "los_admitted_p90_h", "pia_p90_h",
                                     "boarding_p90_h"]]),
        "forecast": fcs,
        "spc": spc_out,
        "heatmap": heatmap,
        "ctas": {k: _records(g.sort_values("ctas_level")[["ctas_level", "visits", "los_p50", "los_p90", "pia_p90", "admit_pct"]])
                 for k, g in ctas.groupby("geo_key")},
        "census": _records(census),
        "ed_census": {k: _records(g[["hour_of_day", "patients", "boarders"]]) for k, g in ed_census.groupby("facility_code")},
        "readmission": {
            "best_model": ra["best_model"], "performance": _records(ra["performance"]),
            "facility": _records(ra["facility"]), "funnel": _records(ra["funnel"]),
            "calibration": _records(ra["calibration"]), "odds_ratios": _records(ra["odds_ratios"].head(12)),
        },
        "pipeline": {
            "models": len(manifest["models"]),
            "tests": {s: sum(t["status"] == s for t in tests) for s in ("pass", "warn", "fail", "error")},
            "build_seconds": run_res["summary"]["seconds"], "batches": run_res["summary"]["batches"],
            "rows": {m["model"]: m["rows"] for m in run_res["models"]},
            "layers": {k: sum(1 for m in manifest["models"].values() if m["relation"].startswith(k + "."))
                       for k in ("staging", "snapshots", "intermediate", "marts")},
        },
    }
    con.close()
    out = C.SITE / "data" / "dashboard.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(_clean(payload), separators=(",", ":")))
    return {"dashboard_json": str(out), "bytes": out.stat().st_size, "readmission_auc": float(ra["performance"].auc.iloc[0]),
            "forecast_best": fcs["Alberta"]["best_model"]}
