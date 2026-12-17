"""A small dbt-style model runner: Snowflake SQL models, executed locally on DuckDB."""
from .loader import batches, load_batch
from .materialize import Materializer, RunResult
from .project import Model, Project
from .testing import TestResult, run_tests

__all__ = ["Project", "Model", "Materializer", "RunResult", "run_tests", "TestResult", "batches", "load_batch"]
