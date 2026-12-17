"""Command line: `hspa <step>` or `python -m hspa <step>`.

    generate   simulate 24 monthly source extracts into data/landing
    build      replay batches through the SQL models into data/warehouse.duckdb, run data tests
    publish    Python analytics (SPC, forecasts, risk adjustment) -> warehouse + site/data
    tableau    export Tableau .hyper extracts (add --summary-only to skip the full star)
    deploy     compile Snowflake deployment scripts (add --execute to run them)
    figures    render README screenshots of the dashboard (needs Chrome)
    all        generate, build, publish, tableau, deploy
"""
from __future__ import annotations

import argparse
import json
import sys
import time


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hspa", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["generate", "build", "publish", "tableau", "deploy", "figures", "all"])
    ap.add_argument("--summary-only", action="store_true", help="tableau: only the small committed extract")
    ap.add_argument("--execute", action="store_true", help="deploy: run against Snowflake (needs env vars)")
    args = ap.parse_args(argv)
    steps = ["generate", "build", "publish", "tableau", "deploy"] if args.step == "all" else [args.step]
    for step in steps:
        t0 = time.perf_counter()
        print(f"==> {step}", flush=True)
        if step == "generate":
            from .generate import generate
            res = generate()
        elif step == "build":
            from .build import build
            res = build()
            if res["tests"]["fail"] or res["tests"]["error"]:
                print(json.dumps(res["tests"]))
                return 1
            res = {k: v for k, v in res.items() if k != "models"}
        elif step == "publish":
            from .publish import run
            res = run()
        elif step == "tableau":
            from .tableau import export
            res = export(full=not args.summary_only)
        elif step == "deploy":
            from .deploy import compile_deploy, execute
            res = compile_deploy()
            if args.execute:
                execute()
        elif step == "figures":
            from .figures import render
            res = render()
        print(json.dumps(res, indent=2, default=str))
        print(f"    {step} done in {time.perf_counter() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
