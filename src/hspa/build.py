"""Warehouse build orchestration.

`build()` replays the landing batches in order, exactly as a monthly feed would arrive:
for each batch, load RAW, then run the *stateful* models (incremental tables and the SCD2
snapshot). After the last batch, every model is (re)built and all data tests run.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path

import duckdb

from . import config as C
from .runner import Materializer, Project, batches, load_batch, run_tests

STATEFUL = ["stg_facilities", "snap_facilities", "stg_ed_visits", "stg_admissions"]


def connect(path: Path = C.WAREHOUSE, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path), read_only=read_only)


def run_models(con, project: Project, select=None, full_refresh=False, verbose=True) -> list:
    mat = Materializer(project, con)
    results = []
    for name in project.order(select):
        r = mat.run(project.models[name], full_refresh=full_refresh)
        results.append(r)
        if verbose:
            mark = "OK " if r.status == "success" else "ERR"
            print(f"  {mark} {r.materialized:<11} {project.models[name].relation:<40} {r.rows:>10,} rows  {r.seconds:6.2f}s"
                  + (f"  {r.message}" if r.message else ""))
    return results


def build(fresh: bool = True, db_path: Path = C.WAREHOUSE, verbose: bool = True) -> dict:
    t0 = time.perf_counter()
    if fresh and db_path.exists():
        db_path.unlink()
    con = connect(db_path)
    project = Project()
    project.write_manifest()
    (C.TARGET / "lineage.mmd").write_text(project.lineage_mermaid())
    all_batches = batches()
    for b in all_batches:
        loaded = load_batch(con, b)
        if not loaded:
            continue
        res = run_models(con, project, select=STATEFUL, verbose=False)
        errs = [r for r in res if r.status != "success"]
        if verbose:
            print(f"batch {b}: loaded {sum(loaded.values()):>7,} rows; stateful models "
                  + ("ok" if not errs else f"ERRORS: {[(e.model, e.message) for e in errs]}"))
        if errs:
            raise RuntimeError(errs)
    if verbose:
        print("full build:")
    results = run_models(con, project, select=[n for n in project.order() if n not in STATEFUL], verbose=verbose)
    tests = run_tests(project, con)
    con.close()
    summary = {
        "seconds": round(time.perf_counter() - t0, 1),
        "batches": len(all_batches),
        "models": {r.model: {"status": r.status, "rows": r.rows} for r in results},
        "tests": {s: sum(t.status == s for t in tests) for s in ("pass", "warn", "fail", "error")},
    }
    (C.TARGET / "run_results.json").write_text(json.dumps(
        {"summary": summary, "models": [asdict(r) for r in results]}, indent=2, default=str))
    return summary
