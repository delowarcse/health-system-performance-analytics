"""Materializations: view, table, incremental (MERGE on a unique key) and snapshot (SCD Type 2).

Every statement is generated in Snowflake SQL, saved to target/compiled/snowflake/, then
transpiled with sqlglot and executed on DuckDB.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import duckdb

from .. import config as C
from .project import Model, Project


@dataclass
class RunResult:
    model: str
    materialized: str
    status: str
    rows: int
    seconds: float
    message: str = ""


def _exists(con: duckdb.DuckDBPyConnection, relation: str) -> bool:
    schema, name = relation.split(".")
    q = "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = ? AND table_name = ?"
    return con.execute(q, [schema, name]).fetchone()[0] > 0


def _columns(con, relation: str) -> list[str]:
    return [r[0] for r in con.execute(f"DESCRIBE {relation}").fetchall()]


class Materializer:
    def __init__(self, project: Project, con: duckdb.DuckDBPyConnection):
        self.p, self.con = project, con
        (C.TARGET / "compiled" / "snowflake").mkdir(parents=True, exist_ok=True)
        (C.TARGET / "compiled" / "duckdb").mkdir(parents=True, exist_ok=True)

    def _exec(self, model: Model, statements: list[str], skip: int = 0) -> None:
        """Save Snowflake SQL, transpile each statement to DuckDB, execute in order.

        `skip` statements at the start are recorded in the compiled output but not executed
        here (the caller already ran them, e.g. to inspect a staging table's columns)."""
        sf = ";\n\n".join(statements) + ";\n"
        (C.TARGET / "compiled" / "snowflake" / f"{model.name}.sql").write_text(sf)
        duck = [self.p.transpile(stmt) for stmt in statements]
        (C.TARGET / "compiled" / "duckdb" / f"{model.name}.sql").write_text(
            ";\n\n".join(s for group in duck for s in group) + ";\n")
        for group in duck[skip:]:
            for s in group:
                self.con.execute(s)

    def run(self, model: Model, full_refresh: bool = False) -> RunResult:
        t0 = time.perf_counter()
        self.con.execute(f"CREATE SCHEMA IF NOT EXISTS {model.schema}")
        kind = model.materialized
        try:
            if kind == "view":
                self._exec(model, [f"CREATE OR REPLACE VIEW {model.relation} AS\n{self.p.render(model)}"])
            elif kind == "table":
                self._exec(model, [f"CREATE OR REPLACE TABLE {model.relation} AS\n{self.p.render(model)}"])
            elif kind == "incremental":
                self._incremental(model, full_refresh)
            elif kind == "snapshot":
                self._snapshot(model, full_refresh)
            else:
                raise ValueError(f"unknown materialization {kind}")
            rows = self.con.execute(f"SELECT COUNT(*) FROM {model.relation}").fetchone()[0]
            return RunResult(model.name, kind, "success", rows, time.perf_counter() - t0)
        except Exception as e:  # noqa: BLE001 - reported per model, run continues for unrelated models
            return RunResult(model.name, kind, "error", 0, time.perf_counter() - t0, str(e).splitlines()[0])

    # ------------------------------------------------------------------ incremental
    def _incremental(self, model: Model, full_refresh: bool) -> None:
        key = model.config["unique_key"]
        if full_refresh or not _exists(self.con, model.relation):
            self._exec(model, [f"CREATE OR REPLACE TABLE {model.relation} AS\n{self.p.render(model)}"])
            return
        tmp = f"{model.schema}.__{model.name}__dbt_tmp"
        self.con.execute(f"DROP TABLE IF EXISTS {tmp}")
        stage = f"CREATE TABLE {tmp} AS\n{self.p.render(model, is_incremental=True)}"
        for s in self.p.transpile(stage):
            self.con.execute(s)
        cols = _columns(self.con, tmp)
        keys = [key] if isinstance(key, str) else list(key)
        on = " AND ".join(f"tgt.{k} = src.{k}" for k in keys)
        upd = ", ".join(f"{c} = src.{c}" for c in cols if c not in keys)
        merge = (f"MERGE INTO {model.relation} AS tgt USING {tmp} AS src ON {on}\n"
                 f"WHEN MATCHED THEN UPDATE SET {upd}\n"
                 f"WHEN NOT MATCHED THEN INSERT ({', '.join(cols)}) VALUES ({', '.join('src.' + c for c in cols)})")
        try:
            self._exec(model, [stage, merge, f"DROP TABLE {tmp}"], skip=1)
        finally:
            self.con.execute(f"DROP TABLE IF EXISTS {tmp}")

    # ------------------------------------------------------------------ snapshot (SCD2)
    def _snapshot(self, model: Model, full_refresh: bool) -> None:
        cfg = model.config
        key, updated_at, check = cfg["unique_key"], cfg["updated_at"], cfg["check_cols"]
        hash_expr = "MD5(CONCAT_WS('|', " + ", ".join(f"COALESCE(CAST({c} AS VARCHAR), '~')" for c in check) + "))"
        src = f"SELECT s.*, {hash_expr} AS row_hash FROM (\n{self.p.render(model)}\n) AS s"
        rel = model.relation
        if full_refresh or not _exists(self.con, rel):
            self._exec(model, [
                f"CREATE OR REPLACE TABLE {rel} AS\n"
                f"SELECT src.*, MD5(CONCAT_WS('|', src.{key}, CAST(src.{updated_at} AS VARCHAR))) AS scd_id,\n"
                f"       CAST(src.{updated_at} AS TIMESTAMP) AS valid_from, CAST(NULL AS TIMESTAMP) AS valid_to,\n"
                f"       TRUE AS is_current\nFROM ({src}) AS src"])
            return
        self._exec(model, [
            # 1) close the current version of every key whose tracked columns changed
            f"UPDATE {rel} SET valid_to = CAST(src.{updated_at} AS TIMESTAMP), is_current = FALSE\n"
            f"FROM ({src}) AS src\n"
            f"WHERE {rel}.{key} = src.{key} AND {rel}.is_current AND {rel}.row_hash <> src.row_hash",
            # 2) insert a new current version for changed keys and brand-new keys
            f"INSERT INTO {rel}\n"
            f"SELECT src.*, MD5(CONCAT_WS('|', src.{key}, CAST(src.{updated_at} AS VARCHAR))),\n"
            f"       CAST(src.{updated_at} AS TIMESTAMP), CAST(NULL AS TIMESTAMP), TRUE\n"
            f"FROM ({src}) AS src\n"
            f"LEFT JOIN {rel} AS cur ON cur.{key} = src.{key} AND cur.is_current\n"
            f"WHERE cur.{key} IS NULL",
        ])
