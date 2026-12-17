"""Data tests declared in schema.yml (dbt-style generic tests), compiled to Snowflake SQL.

Each test is a query that returns the number of failing rows; 0 means pass.

column tests : unique, not_null, accepted_values, relationships, range
model tests  : unique_combination, expression_is_true, row_count_min, freshness_days
Any test can carry severity: warn (default error) and a `where` filter.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass

from .. import config as C
from .project import Project


@dataclass
class TestResult:
    test_id: str
    model: str
    column: str | None
    test: str
    severity: str
    failures: int
    status: str
    seconds: float
    sql: str


def _spec(t) -> tuple[str, dict]:
    return (t, {}) if isinstance(t, str) else next(iter(t.items()))


def compile_test(project: Project, model_name: str, column: str | None, name: str, args: dict) -> str:
    rel = project.models[model_name].relation
    where = f" WHERE {args['where']}" if args.get("where") else ""
    w_and = f" AND ({args['where']})" if args.get("where") else ""
    if name == "unique":
        return f"SELECT COUNT(*) FROM (SELECT {column} FROM {rel}{where} GROUP BY {column} HAVING COUNT(*) > 1) AS d"
    if name == "not_null":
        return f"SELECT COUNT(*) FROM {rel} WHERE {column} IS NULL{w_and}"
    if name == "accepted_values":
        vals = ", ".join(f"'{v}'" if isinstance(v, str) else str(v) for v in args["values"])
        return f"SELECT COUNT(*) FROM {rel} WHERE {column} IS NOT NULL AND {column} NOT IN ({vals}){w_and}"
    if name == "relationships":
        to = project.models[args["to"]].relation
        return (f"SELECT COUNT(*) FROM {rel} AS c LEFT JOIN {to} AS p ON c.{column} = p.{args['field']} "
                f"WHERE c.{column} IS NOT NULL AND p.{args['field']} IS NULL{w_and}")
    if name == "range":
        conds = []
        if "min" in args:
            conds.append(f"{column} < {args['min']}")
        if "max" in args:
            conds.append(f"{column} > {args['max']}")
        return f"SELECT COUNT(*) FROM {rel} WHERE ({' OR '.join(conds)}){w_and}"
    if name == "unique_combination":
        cols = ", ".join(args["columns"])
        return f"SELECT COUNT(*) FROM (SELECT {cols} FROM {rel}{where} GROUP BY {cols} HAVING COUNT(*) > 1) AS d"
    if name == "expression_is_true":
        return f"SELECT COUNT(*) FROM {rel} WHERE NOT ({args['expression']}){w_and}"
    if name == "row_count_min":
        return f"SELECT CASE WHEN COUNT(*) < {args['min']} THEN 1 ELSE 0 END FROM {rel}"
    if name == "freshness_days":
        return (f"SELECT CASE WHEN DATEDIFF('day', MAX({args['column']}), CAST('{C.END}' AS DATE)) > {args['max']} "
                f"THEN 1 ELSE 0 END FROM {rel}")
    raise ValueError(f"unknown test {name}")


def run_tests(project: Project, con, models: list[str] | None = None) -> list[TestResult]:
    results = []
    for mname in models or list(project.models):
        m = project.models[mname]
        specs = [(None, t) for t in m.tests] + [(c, t) for c, col in m.columns.items() for t in col.get("tests", [])]
        for column, t in specs:
            name, args = _spec(t)
            args = dict(args or {})
            severity = args.pop("severity", "error")
            sql = compile_test(project, mname, column, name, args)
            t0 = time.perf_counter()
            try:
                n = sum(con.execute(s).fetchone()[0] for s in project.transpile(sql))
                status = "pass" if n == 0 else ("warn" if severity == "warn" else "fail")
            except Exception as e:  # noqa: BLE001
                n, status, sql = -1, "error", f"{sql}\n-- {e}"
            tid = f"{name}_{mname}" + (f"_{column}" if column else "")
            results.append(TestResult(tid, mname, column, name, severity, int(n), status, round(time.perf_counter() - t0, 3), sql))
    C.TARGET.mkdir(parents=True, exist_ok=True)
    (C.TARGET / "test_results.json").write_text(json.dumps([asdict(r) for r in results], indent=2))
    return results
