"""Load monthly landing batches into the RAW schema (append-only, idempotent, with lineage)."""
from __future__ import annotations

from pathlib import Path

import duckdb

from .. import config as C

TABLES = ["ed_visits", "admissions", "facilities", "patients"]


def batches(landing: Path = C.LANDING) -> list[str]:
    return sorted(p.name for p in landing.iterdir() if p.is_dir())


def loaded_batches(con: duckdb.DuckDBPyConnection) -> set[str]:
    con.execute("CREATE SCHEMA IF NOT EXISTS meta")
    con.execute("CREATE TABLE IF NOT EXISTS meta.load_log (batch VARCHAR, table_name VARCHAR, rows BIGINT, "
                "loaded_at TIMESTAMP DEFAULT current_timestamp)")
    return {r[0] for r in con.execute("SELECT DISTINCT batch FROM meta.load_log").fetchall()}


def load_batch(con: duckdb.DuckDBPyConnection, batch: str, landing: Path = C.LANDING) -> dict:
    """Append one batch to raw.<table>. Re-loading a batch that is already in meta.load_log is a no-op."""
    if batch in loaded_batches(con):
        return {}
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    counts = {}
    for t in TABLES:
        f = landing / batch / f"{t}.parquet"
        select = f"SELECT *, '{batch}' AS _batch, '{f.relative_to(C.ROOT)}' AS _source_file, current_timestamp AS _loaded_at FROM read_parquet('{f}')"
        exists = con.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='raw' AND table_name=?", [t]).fetchone()[0]
        if exists:
            con.execute(f"INSERT INTO raw.{t} BY NAME {select}")
        else:
            con.execute(f"CREATE TABLE raw.{t} AS {select}")
        n = con.execute(f"SELECT COUNT(*) FROM read_parquet('{f}')").fetchone()[0]
        con.execute("INSERT INTO meta.load_log (batch, table_name, rows) VALUES (?, ?, ?)", [batch, t, n])
        counts[t] = n
    return counts
