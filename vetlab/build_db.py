"""Build the DuckDB database from scratch: schema, views, macros and the sample data.

    python -m vetlab.build_db            # writes data/vetlab.duckdb
    python -m vetlab.build_db --path x.duckdb --submissions 500
"""
from __future__ import annotations

import argparse
from pathlib import Path

import duckdb

from . import config, db, seed

LOAD_ORDER = ["clinics", "premises", "test_catalog", "submissions", "samples", "results"]


def build(path: Path | str, n_submissions: int = 1800) -> dict[str, int]:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for stale in (path, path.with_name(path.name + ".wal")):
        if stale.exists():
            stale.unlink()  # this file is only ever the app's own generated database

    data = seed.generate(n_submissions=n_submissions)
    con = duckdb.connect(str(path))
    try:
        db.create_schema(con)
        counts = {}
        for table in LOAD_ORDER:
            frame = getattr(data, table)
            con.register("frame", frame)
            cols = ", ".join(frame.columns)
            db.run(con, f"INSERT INTO {table} ({cols}) SELECT {cols} FROM frame")
            con.unregister("frame")
            counts[table] = con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
        # Start the id sequences after the generated rows so new records don't collide.
        for seq, table, col in [("seq_submission", "submissions", "submission_id"),
                                ("seq_sample", "samples", "sample_id"),
                                ("seq_result", "results", "result_id")]:
            start = con.execute(f"SELECT max({col}) + 1 FROM {table}").fetchall()[0][0]
            db.run(con, f"DROP SEQUENCE {seq}")
            db.run(con, f"CREATE SEQUENCE {seq} START {start}")
        db.run(con, "CHECKPOINT")
    finally:
        con.close()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--path", default=str(config.DB_PATH), help="DuckDB file to create")
    parser.add_argument("--submissions", type=int, default=1800, help="number of sample cases")
    args = parser.parse_args()
    try:
        counts = build(args.path, args.submissions)
    except (duckdb.IOException, PermissionError) as exc:
        raise SystemExit(f"Could not write {args.path}. If the API is running, stop it first.\n{exc}")
    print(f"Built {args.path} (synthetic sample data, as of {config.AS_OF})")
    for table, n in counts.items():
        print(f"  {table:<13} {n:>6} rows")


if __name__ == "__main__":
    main()
