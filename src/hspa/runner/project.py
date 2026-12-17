"""Model discovery, Jinja rendering, dependency graph and SQL compilation.

Models are Snowflake SQL files under models/, written the way dbt models are:

    {{ config(materialized='incremental', unique_key='visit_id', schema='staging') }}
    SELECT ... FROM {{ source('raw', 'ed_visits') }}
    {% if is_incremental() %} WHERE _batch > (SELECT MAX(_batch) FROM {{ this }}) {% endif %}

Snowflake is the source dialect. sqlglot transpiles each statement to DuckDB for
local execution, and the Snowflake text is written to target/compiled/snowflake/
so the same project deploys to a Snowflake account unchanged.
"""
from __future__ import annotations

import graphlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import jinja2
import sqlglot
import yaml

from .. import config as C

SOURCE_DIALECT = "snowflake"


@dataclass
class Model:
    name: str
    path: Path
    raw_sql: str
    config: dict = field(default_factory=dict)
    refs: set = field(default_factory=set)
    sources: set = field(default_factory=set)
    description: str = ""
    columns: dict = field(default_factory=dict)
    tests: list = field(default_factory=list)

    @property
    def schema(self) -> str:
        return self.config.get("schema", self.path.parent.name)

    @property
    def relation(self) -> str:
        return f"{self.schema}.{self.name}"

    @property
    def materialized(self) -> str:
        return self.config.get("materialized", "view")


class Project:
    def __init__(self, models_dir: Path = C.MODELS):
        self.dir = models_dir
        self.env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True, lstrip_blocks=True)
        self.models: dict[str, Model] = {}
        self.sources: dict[str, dict] = {}
        self._discover()

    # ------------------------------------------------------------------ discovery
    def _discover(self) -> None:
        for path in sorted(self.dir.rglob("*.sql")):
            self.models[path.stem] = Model(path.stem, path, path.read_text())
        for yml in sorted(self.dir.rglob("*.yml")):
            doc = yaml.safe_load(yml.read_text()) or {}
            for src in doc.get("sources", []):
                self.sources[src["name"]] = {t["name"]: t for t in src.get("tables", [])}
            for m in doc.get("models", []):
                if m["name"] not in self.models:
                    raise ValueError(f"{yml}: documented model {m['name']!r} has no SQL file")
                model = self.models[m["name"]]
                model.description = m.get("description", "").strip()
                model.tests = m.get("tests", [])
                model.columns = {c["name"]: c for c in m.get("columns", [])}
        for model in self.models.values():  # first render: collect config and dependencies
            self.render(model, is_incremental=False, capture=True)

    # ------------------------------------------------------------------ rendering
    def render(self, model: Model, is_incremental: bool = False, capture: bool = False) -> str:
        def ref(name: str) -> str:
            if name not in self.models:
                raise ValueError(f"{model.name}: ref('{name}') does not exist")
            if capture:
                model.refs.add(name)
            return self.models[name].relation

        def source(src: str, table: str) -> str:
            if src not in self.sources or table not in self.sources[src]:
                raise ValueError(f"{model.name}: source('{src}', '{table}') is not declared")
            if capture:
                model.sources.add(f"{src}.{table}")
            return f"{src}.{table}"

        def config(**kwargs) -> str:
            if capture:
                model.config.update(kwargs)
            return ""

        ctx = {"ref": ref, "source": source, "config": config, "is_incremental": lambda: is_incremental,
               "this": model.relation if model.config else f"{model.path.parent.name}.{model.name}",
               "var": lambda k, d=None: {"start_date": C.START, "end_date": C.END}.get(k, d)}
        return self.env.from_string(model.raw_sql).render(**ctx).strip().rstrip(";")

    # ------------------------------------------------------------------ graph
    def graph(self) -> dict[str, set]:
        return {name: set(m.refs) for name, m in self.models.items()}

    def order(self, select: list[str] | None = None) -> list[str]:
        """Topological build order; `select` supports names, +name (with upstream) and name+ (with downstream)."""
        order = list(graphlib.TopologicalSorter(self.graph()).static_order())   # raises CycleError on cycles
        if not select:
            return order
        chosen: set[str] = set()
        for sel in select:
            if sel.startswith("materialized:"):
                chosen |= {n for n, m in self.models.items() if m.materialized == sel.split(":", 1)[1]}
                continue
            name = sel.strip("+")
            chosen.add(name)
            if sel.startswith("+"):
                chosen |= self.upstream(name)
            if sel.endswith("+"):
                chosen |= self.downstream(name)
        return [n for n in order if n in chosen]

    def upstream(self, name: str) -> set[str]:
        out, stack = set(), list(self.models[name].refs)
        while stack:
            n = stack.pop()
            if n not in out:
                out.add(n)
                stack.extend(self.models[n].refs)
        return out

    def downstream(self, name: str) -> set[str]:
        return {n for n in self.models if name in self.upstream(n)}

    # ------------------------------------------------------------------ compilation
    @staticmethod
    def transpile(sql: str, write: str = "duckdb") -> list[str]:
        return sqlglot.transpile(sql, read=SOURCE_DIALECT, write=write, pretty=True)

    def write_manifest(self) -> Path:
        C.TARGET.mkdir(parents=True, exist_ok=True)
        manifest = {
            "models": {
                n: {"relation": m.relation, "materialized": m.materialized, "depends_on": sorted(m.refs),
                    "sources": sorted(m.sources), "description": m.description,
                    "columns": {c: v.get("description", "") for c, v in m.columns.items()},
                    "path": str(m.path.relative_to(C.ROOT))}
                for n, m in self.models.items()
            },
            "build_order": self.order(),
        }
        path = C.TARGET / "manifest.json"
        path.write_text(json.dumps(manifest, indent=2))
        return path

    def lineage_mermaid(self) -> str:
        lines = ["flowchart LR"]
        for src_name, tables in self.sources.items():
            for t in tables:
                lines.append(f"  {src_name}_{t}[({src_name}.{t})]:::src")
        for n, m in self.models.items():
            shape = {"snapshot": "[[{}]]", "incremental": "[/{}/]", "table": "[{}]", "view": "({})"}[m.materialized]
            lines.append(f"  {n}" + shape.format(n) + f":::{m.schema}")
            for s in m.sources:
                lines.append(f"  {s.replace('.', '_')} --> {n}")
            for r in sorted(m.refs):
                lines.append(f"  {r} --> {n}")
        lines += ["  classDef src fill:#eef5fd,stroke:#257de0", "  classDef staging fill:#f4f4f4,stroke:#999",
                  "  classDef snapshots fill:#fff6e0,stroke:#f2a600", "  classDef intermediate fill:#f4f4f4,stroke:#666",
                  "  classDef marts fill:#e6f7f2,stroke:#00b894"]
        return "\n".join(lines)
