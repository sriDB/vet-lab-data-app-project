"""Opening the DuckDB file and building the schema."""
from __future__ import annotations

from pathlib import Path

import duckdb

from . import config


def connect(path: Path | str | None = None, *, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Open the database file.

    External access (reading or writing files, ATTACH, extensions) is switched off and
    the setting is locked, so SQL sent through the app can only touch the tables inside.
    """
    path = Path(path or config.DB_PATH)
    return duckdb.connect(
        str(path),
        read_only=read_only,
        config={"enable_external_access": False, "lock_configuration": True},
    )


def run(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> None:
    """Run statements that return no rows (DDL, INSERT, UPDATE).

    DuckDB 2 keeps a result open after execute(); complete() finishes it so the
    connection is free for the next call.
    """
    con.execute(sql, params) if params is not None else con.execute(sql)
    finish = getattr(con, "complete", None)
    if finish:
        finish()


def run_sql_file(con: duckdb.DuckDBPyConnection, name: str) -> None:
    run(con, (config.DB_DIR / name).read_text(encoding="utf-8"))


def create_schema(con: duckdb.DuckDBPyConnection) -> None:
    run_sql_file(con, "schema.sql")
    run_sql_file(con, "views.sql")
