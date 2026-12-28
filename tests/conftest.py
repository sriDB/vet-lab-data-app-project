import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vetlab import build_db, db  # noqa: E402


@pytest.fixture()
def db_path(tmp_path):
    path = tmp_path / "test.duckdb"
    build_db.build(path, n_submissions=400)
    return path


@pytest.fixture()
def con(db_path):
    con = db.connect(db_path)
    yield con
    con.close()


@pytest.fixture()
def api(db_path):
    from fastapi.testclient import TestClient

    from api.main import app

    app.state.db_path = db_path
    with TestClient(app) as client:
        yield client
    del app.state.db_path
