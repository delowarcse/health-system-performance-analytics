import duckdb
import pytest

from hspa import config as C


@pytest.fixture(scope="session")
def wh():
    """Read-only connection to the built warehouse; integration tests skip without it."""
    if not C.WAREHOUSE.exists():
        pytest.skip("warehouse not built: run `make all` first")
    con = duckdb.connect(str(C.WAREHOUSE), read_only=True)
    yield con
    con.close()


@pytest.fixture
def tmp_target(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "TARGET", tmp_path / "target")
    return tmp_path / "target"
