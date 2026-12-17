"""Compile the model DAG into ordered Snowflake deployment scripts.

target/deploy/snowflake/
    00_full_refresh.sql        first deployment: every model created from scratch, in DAG order
    10_staging.sql             monthly run: incremental MERGEs into staging
    20_snapshots.sql           monthly run: SCD2 close-and-insert
    30_intermediate_marts.sql  monthly run: rebuild intermediate + marts
    40_tests.sql               Snowflake Scripting block; raises if any error-severity test fails

The monthly scripts are the exact statements the runner executed against DuckDB on the last
build (target/compiled/snowflake), so what is tested locally is what runs in Snowflake.
Every statement is parsed with sqlglot's Snowflake dialect before it is written.

`hspa deploy --execute` runs the scripts with snowflake-connector-python when SNOWFLAKE_ACCOUNT,
SNOWFLAKE_USER and SNOWFLAKE_PRIVATE_KEY_FILE are set (key-pair auth; no passwords).
"""
from __future__ import annotations

import os
from pathlib import Path

import sqlglot

from . import config as C
from .runner import Materializer, Project
from .runner.testing import _spec, compile_test

OUT = C.TARGET / "deploy" / "snowflake"
LAYERS = {"10_staging.sql": {"staging"}, "20_snapshots.sql": {"snapshots"},
          "30_intermediate_marts.sql": {"intermediate", "marts"}}


class _Capture(Materializer):
    """Materializer that records the statements instead of executing them."""

    def __init__(self, project: Project):  # noqa: D107 - no connection, no target dirs
        self.p, self.con, self.statements = project, None, []

    def _exec(self, model, statements, skip=0):
        self.statements += statements


def _full_refresh(project: Project) -> list[str]:
    cap = _Capture(project)
    schemas = sorted({m.schema for m in project.models.values()})
    cap.statements += [f"CREATE SCHEMA IF NOT EXISTS {s}" for s in schemas]
    for name in project.order():
        m = project.models[name]
        cap.statements.append(f"-- {name} ({m.materialized})")
        if m.materialized == "view":
            cap._exec(m, [f"CREATE OR REPLACE VIEW {m.relation} AS\n{project.render(m)}"])
        elif m.materialized == "table":
            cap._exec(m, [f"CREATE OR REPLACE TABLE {m.relation} AS\n{project.render(m)}"])
        elif m.materialized == "incremental":
            cap._incremental(m, full_refresh=True)
        elif m.materialized == "snapshot":
            cap._snapshot(m, full_refresh=True)
    return cap.statements


def _tests_block(project: Project) -> tuple[str, int]:
    lines = ["EXECUTE IMMEDIATE $$", "DECLARE", "  n INTEGER;", "  failures INTEGER DEFAULT 0;",
             "  warnings INTEGER DEFAULT 0;", "  failed VARCHAR DEFAULT '';",
             "  data_tests_failed EXCEPTION (-20001, 'Data tests failed: see REFRESH_LOG / task history');", "BEGIN"]
    count = 0
    for mname, m in project.models.items():
        specs = [(None, t) for t in m.tests] + [(c, t) for c, col in m.columns.items() for t in col.get("tests", [])]
        for column, t in specs:
            name, args = _spec(t)
            args = dict(args or {})
            sev = args.pop("severity", "error")
            sql = compile_test(project, mname, column, name, args)
            tid = f"{name}_{mname}" + (f"_{column}" if column else "")
            bump = ("failures := failures + 1; failed := failed || '" + tid + " ';") if sev == "error" else "warnings := warnings + 1;"
            lines += [f"  -- {tid} [{sev}]", f"  n := ({sql});", f"  IF (n > 0) THEN {bump} END IF;"]
            count += 1
    lines += ["  IF (failures > 0) THEN RAISE data_tests_failed; END IF;",
              f"  RETURN 'passed ' || ({count} - failures - warnings) || ' of {count} tests, ' || warnings || ' warnings';",
              "END;", "$$;"]
    return "\n".join(lines) + "\n", count


def _validate(statements: list[str]) -> None:
    for s in statements:
        body = "\n".join(line for line in s.splitlines() if not line.strip().startswith("--")).strip()
        if body:
            sqlglot.parse_one(body, read="snowflake")   # raises ParseError on invalid SQL


def compile_deploy(out: Path = OUT) -> dict:
    project = Project()
    out.mkdir(parents=True, exist_ok=True)
    full = _full_refresh(project)
    _validate(full)
    (out / "00_full_refresh.sql").write_text(";\n\n".join(full) + ";\n")
    summary = {"00_full_refresh.sql": sum(not s.startswith("--") for s in full)}
    compiled = C.TARGET / "compiled" / "snowflake"
    for fname, schemas in LAYERS.items():
        parts = []
        for name in project.order():
            m = project.models[name]
            if m.schema in schemas and (compiled / f"{name}.sql").exists():
                sql = (compiled / f"{name}.sql").read_text()
                _validate([s for s in sql.split(";\n") if s.strip()])
                parts.append(f"-- {name} ({m.materialized})\n{sql}")
        (out / fname).write_text("\n".join(parts))
        summary[fname] = len(parts)
    tests, n = _tests_block(project)
    (out / "40_tests.sql").write_text(tests)
    summary["40_tests.sql"] = n
    return summary


def execute(out: Path = OUT, files=("00_full_refresh.sql", "40_tests.sql")) -> None:
    need = ["SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_PRIVATE_KEY_FILE"]
    missing = [k for k in need if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"dry run only: set {', '.join(missing)} to execute against Snowflake")
    import snowflake.connector  # optional dependency: pip install snowflake-connector-python

    with snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"], user=os.environ["SNOWFLAKE_USER"],
        authenticator="SNOWFLAKE_JWT", private_key_file=os.environ["SNOWFLAKE_PRIVATE_KEY_FILE"],
        role=os.environ.get("SNOWFLAKE_ROLE", "HSPA_TRANSFORMER"),
        warehouse=os.environ.get("SNOWFLAKE_WAREHOUSE", "HSPA_TRANSFORM_WH"), database="HSPA",
    ) as conn:
        for f in files:
            for cur in conn.execute_string((out / f).read_text()):
                print(f"{f}: {cur.sfqid} {cur.rowcount}")
