"""The dbt-style runner on a tiny throwaway project: DAG, compilation, incremental, SCD2, tests."""
import graphlib
import textwrap

import duckdb
import pytest

from hspa.runner import Materializer, Project, run_tests

SOURCES = """
sources:
  - name: raw
    tables:
      - name: events
      - name: things
"""
STG = """
{{ config(materialized='incremental', unique_key='id') }}
SELECT id, val, version, _batch
FROM {{ source('raw', 'events') }}
{% if is_incremental() %}
WHERE _batch > (SELECT MAX(_batch) FROM {{ this }})
{% endif %}
QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY version DESC) = 1
"""
SNAP = """
{{ config(materialized='snapshot', unique_key='code', updated_at='updated_at', check_cols=['label']) }}
SELECT code, label, CAST(updated_at AS TIMESTAMP_NTZ) AS updated_at
FROM {{ source('raw', 'things') }}
QUALIFY ROW_NUMBER() OVER (PARTITION BY code ORDER BY updated_at DESC) = 1
"""
MART = """
{{ config(materialized='table') }}
SELECT COUNT(*) AS n, SUM(IFF(val > 10, 1, 0)) AS big, DATEDIFF('day', CAST('2025-01-01' AS DATE), CAST('2025-03-01' AS DATE)) AS d
FROM {{ ref('stg_events') }}
"""
SCHEMA = """
models:
  - name: stg_events
    columns:
      - name: id
        tests: [unique, not_null]
      - name: val
        tests:
          - range: {min: 0, max: 100}
  - name: agg_events
    tests:
      - expression_is_true: {expression: "big <= n"}
      - row_count_min: {min: 1}
"""


def make_project(tmp_path, extra=None):
    root = tmp_path / "models"
    files = {"sources.yml": SOURCES, "staging/stg_events.sql": STG, "snapshots/snap_things.sql": SNAP,
             "marts/agg_events.sql": MART, "marts/schema.yml": SCHEMA, **(extra or {})}
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text))
    return Project(root)


def raw(con):
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE IF NOT EXISTS raw.events (id INT, val INT, version INT, _batch VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS raw.things (code VARCHAR, label VARCHAR, updated_at VARCHAR)")


BATCHES = [
    ("2025-01", [(1, 5, 1), (2, 50, 1), (3, 7, 1)], [("A", "standard", "2025-01-01")]),
    ("2025-02", [(2, 55, 2), (4, 8, 1)], [("A", "standard", "2025-01-01"), ("B", "x", "2025-02-01")]),
    ("2025-03", [(3, 9, 2), (5, 70, 1)], [("A", "new model", "2025-03-15"), ("B", "x", "2025-02-01")]),
]


def replay(project, con, upto=None):
    mat = Materializer(project, con)
    for batch, ev, th in BATCHES[:upto]:
        con.executemany("INSERT INTO raw.events VALUES (?, ?, ?, ?)", [(*e, batch) for e in ev])
        con.execute("DELETE FROM raw.things")
        con.executemany("INSERT INTO raw.things VALUES (?, ?, ?)", th)
        for name in ("stg_events", "snap_things"):
            r = mat.run(project.models[name])
            assert r.status == "success", r.message
    return mat


def test_discovery_and_order(tmp_path):
    p = make_project(tmp_path)
    assert set(p.models) == {"stg_events", "snap_things", "agg_events"}
    order = p.order()
    assert order.index("stg_events") < order.index("agg_events")
    assert p.order(["+agg_events"]) == ["stg_events", "agg_events"]
    assert p.order(["materialized:snapshot"]) == ["snap_things"]
    assert p.models["agg_events"].refs == {"stg_events"}


def test_cycle_is_rejected(tmp_path):
    p = make_project(tmp_path, {"marts/a.sql": "SELECT * FROM {{ ref('b') }}", "marts/b.sql": "SELECT * FROM {{ ref('a') }}"})
    with pytest.raises(graphlib.CycleError):
        p.order()


def test_undeclared_source_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="not declared"):
        make_project(tmp_path, {"marts/bad.sql": "SELECT * FROM {{ source('raw', 'nope') }}"})


def test_snowflake_functions_transpile_to_duckdb():
    sql = "SELECT IFF(a > 1, 'y', 'n') AS f, DATEADD('hour', 1, ts) AS h FROM t QUALIFY ROW_NUMBER() OVER (ORDER BY a) = 1"
    out = Project.transpile(sql)[0].upper()
    assert "IFF" not in out and "QUALIFY" in out
    con = duckdb.connect()
    con.execute("CREATE TABLE t AS SELECT 2 AS a, TIMESTAMP '2025-01-01 00:00' AS ts")
    assert con.execute(Project.transpile(sql)[0]).fetchall()[0][0] == "y"


def test_incremental_replay_equals_full_refresh(tmp_path, tmp_target):
    p = make_project(tmp_path)
    con = duckdb.connect()
    raw(con)
    mat = replay(p, con)
    incremental = con.execute("SELECT * FROM staging.stg_events ORDER BY id").fetchall()
    assert (tmp_target / "compiled" / "snowflake" / "stg_events.sql").read_text().count("MERGE INTO") == 1
    mat.run(p.models["stg_events"], full_refresh=True)
    full = con.execute("SELECT * FROM staging.stg_events ORDER BY id").fetchall()
    assert [r[:3] for r in incremental] == [r[:3] for r in full]
    assert dict((r[0], r[1]) for r in incremental) == {1: 5, 2: 55, 3: 9, 4: 8, 5: 70}   # late versions won


def test_snapshot_keeps_history(tmp_path, tmp_target):
    p = make_project(tmp_path)
    con = duckdb.connect()
    raw(con)
    replay(p, con)
    rows = con.execute("SELECT code, label, valid_from, valid_to, is_current FROM snapshots.snap_things ORDER BY code, valid_from").fetchall()
    a = [r for r in rows if r[0] == "A"]
    assert [r[1] for r in a] == ["standard", "new model"]
    assert a[0][3] == a[1][2] and not a[0][4] and a[1][4] and a[1][3] is None   # closed exactly when the new one opens
    assert sum(r[0] == "B" for r in rows) == 1                                   # unchanged key: one version


def test_data_tests_pass_and_fail(tmp_path, tmp_target):
    p = make_project(tmp_path)
    con = duckdb.connect()
    raw(con)
    replay(p, con)
    Materializer(p, con).run(p.models["agg_events"])
    res = {r.test_id: r for r in run_tests(p, con)}
    assert all(r.status == "pass" for r in res.values()), {k: v.status for k, v in res.items()}
    con.execute("INSERT INTO staging.stg_events VALUES (1, 500, 9, 'x')")      # duplicate id, out of range
    res = {r.test_id: r for r in run_tests(p, con)}
    assert res["unique_stg_events_id"].status == "fail"
    assert res["range_stg_events_val"].failures == 1
