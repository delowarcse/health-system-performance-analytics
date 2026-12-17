"""Integration tests against the built warehouse and published artefacts (skip if not built)."""
import json

import pytest

from hspa import config as C


def test_all_data_tests_passed(wh):
    results = json.loads((C.TARGET / "test_results.json").read_text())
    bad = [r["test_id"] for r in results if r["status"] in ("fail", "error")]
    assert len(results) >= 60 and not bad


def test_hourly_census_sweep_line_matches_interval_join(wh):
    """The sweep-line model must equal the obvious (slow) definition on a sample of facility-days."""
    brute = wh.execute("""
        WITH h AS (
            SELECT facility_code, hour_ts, patients_in_ed, boarders FROM marts.fct_ed_hourly_census
            WHERE facility_code IN ('F02', 'F10') AND hour_ts BETWEEN '2025-07-01' AND '2025-07-03 23:00'
               OR facility_code = 'F04' AND hour_ts BETWEEN '2026-01-14' AND '2026-01-15 23:00'
        )
        SELECT h.facility_code, h.hour_ts, h.patients_in_ed, h.boarders,
               COUNT(v.visit_id) AS brute_pat,
               COUNT(CASE WHEN v.decision_to_admit_ts <= h.hour_ts THEN 1 END) AS brute_board
        FROM h LEFT JOIN intermediate.int_ed_visits_enriched v
          ON v.facility_code = h.facility_code AND v.arrival_ts <= h.hour_ts
         AND (v.departure_ts > h.hour_ts OR v.departure_ts IS NULL)
        GROUP BY ALL
    """).fetchall()
    assert len(brute) == 3 * 24 * 2 + 2 * 24
    mism = [r for r in brute if r[2] != r[4] or r[3] != r[5]]
    assert not mism, mism[:5]


def test_scd2_attributes_facts_to_the_right_version(wh):
    rows = wh.execute("""
        SELECT facility_code, ed_triage_model, inpatient_beds, CAST(valid_from AS DATE)
        FROM marts.dim_facility WHERE facility_code IN ('F02', 'F05') ORDER BY 1, 4""").fetchall()
    assert [r[1] for r in rows if r[0] == "F02"] == ["Standard", "Physician-in-triage"]
    assert [r[2] for r in rows if r[0] == "F05"] == [115, 145]
    # every fact row joins to exactly the version valid at arrival
    bad = wh.execute("""
        SELECT COUNT(*) FROM marts.fct_ed_visits f JOIN marts.dim_facility d USING (facility_sk)
        WHERE f.arrival_ts < d.valid_from OR (d.valid_to IS NOT NULL AND f.arrival_ts >= d.valid_to)""").fetchone()[0]
    assert bad == 0


def test_incremental_staging_equals_latest_version_in_raw(wh):
    diff = wh.execute("""
        WITH latest AS (
            SELECT visit_id, departure_ts, ctas_level FROM raw.ed_visits
            QUALIFY ROW_NUMBER() OVER (PARTITION BY visit_id ORDER BY record_version DESC, extracted_at DESC) = 1
        )
        SELECT COUNT(*) FROM latest l FULL JOIN staging.stg_ed_visits s USING (visit_id)
        WHERE s.visit_id IS NULL OR l.visit_id IS NULL
           OR l.ctas_level <> s.ctas_level OR l.departure_ts IS DISTINCT FROM s.departure_ts""").fetchone()[0]
    assert diff == 0


def test_planted_effects_are_recovered(wh):
    """The simulation plants three effects; the marts must show each of them."""
    pia = dict(wh.execute("""
        SELECT arrival_ts >= '2025-04-01' AS after, QUANTILE_CONT(wait_to_physician_min, 0.9)
        FROM marts.fct_ed_visits WHERE facility_code = 'F02' AND NOT is_open GROUP BY 1""").fetchall())
    assert pia[True] < 0.8 * pia[False]                                    # physician-in-triage
    readmit = dict(wh.execute("""
        SELECT facility_code, AVG(CASE WHEN is_readmitted_30d THEN 1 ELSE 0 END)
        FROM marts.fct_admissions WHERE is_index_stay GROUP BY 1""").fetchall())
    assert readmit["F10"] == max(readmit.values())                         # high-readmission facility
    surge = wh.execute("""
        SELECT AVG(CASE WHEN visit_date BETWEEN '2025-12-15' AND '2026-02-10' THEN visits END)
             / AVG(CASE WHEN visit_date BETWEEN '2025-10-01' AND '2025-11-15' THEN visits END)
        FROM marts.agg_ed_daily""").fetchone()[0]
    assert surge > 1.1                                                     # respiratory surge


def test_rollup_levels_are_consistent(wh):
    gap = wh.execute("""
        SELECT MAX(ABS(p.visits - z.visits)) FROM
          (SELECT month_start, visits FROM marts.agg_ed_monthly_rollup WHERE geo_level = 'Province') p
        JOIN (SELECT month_start, SUM(visits) AS visits FROM marts.agg_ed_monthly_rollup WHERE geo_level = 'Zone' GROUP BY 1) z
        USING (month_start)""").fetchone()[0]
    assert gap == 0


def test_dashboard_json_contract():
    path = C.SITE / "data" / "dashboard.json"
    if not path.exists():
        pytest.skip("not published")
    d = json.loads(path.read_text())
    assert {"meta", "kpis", "daily", "monthly", "forecast", "spc", "heatmap", "ctas", "census", "ed_census",
            "readmission", "pipeline"} <= set(d)
    geos = {"Alberta", *d["meta"]["zones"], *(f["facility_code"] for f in d["meta"]["facilities"])}
    assert set(d["kpis"]) == geos and set(d["heatmap"]) == geos and set(d["daily"]["series"]) == geos
    for g in geos:
        assert set(d["kpis"][g]) == {"3m", "6m", "12m", "24m"}
        assert len(d["daily"]["series"][g]) == len(d["daily"]["dates"])
    f10 = next(f for f in d["readmission"]["facility"] if f["facility_code"] == "F10")
    assert f10["signal"].startswith("Higher")
    assert len(d["spc"]["F02"]["pia_p90"]["phases"]) == 2


def test_hyper_extract_reads_back():
    from tableauhyperapi import Connection, HyperProcess, Telemetry

    path = C.TABLEAU_OUT / "ed_performance_summary.hyper"
    if not path.exists():
        pytest.skip("no extract")
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hp, \
            Connection(hp.endpoint, str(path)) as c:
        tables = {t.name.unescaped for t in c.catalog.get_table_names("Extract")}
        assert {"monthly_rollup", "ed_daily", "readmission_oe", "spc_weekly"} <= tables
        assert c.execute_scalar_query('SELECT COUNT(*) FROM "Extract"."facility"') >= 12
