"""Named database operations, the way a lab app would call stored procedures.

Reads go through the views and table macros in db/views.sql. Writes run here in one
transaction each, with the checks a stored procedure would make before it commits.
Every value from a caller is passed as a query parameter, never pasted into SQL text.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import duckdb

from . import config
from .db import run


class LabError(ValueError):
    """A request the lab rules don't allow (wrong test for the species, result already final...)."""


class NotFound(LabError):
    """The record asked for doesn't exist."""


def query(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> list[dict[str, Any]]:
    cur = con.execute(sql, params or [])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


# ---------- reads ----------

def list_tests(con) -> list[dict]:
    return query(con, "SELECT * FROM test_catalog ORDER BY species, test_code")


def list_submissions(con, *, state: str | None = None, species: str | None = None,
                     case_status: str | None = None, clinic_id: int | None = None,
                     limit: int = 50, offset: int = 0) -> list[dict]:
    return query(con, """
        SELECT * FROM v_submission_summary
        WHERE ($1 IS NULL OR state = $1)
          AND ($2 IS NULL OR species = $2)
          AND ($3 IS NULL OR case_status = $3)
          AND ($4 IS NULL OR submission_id IN
               (SELECT submission_id FROM submissions WHERE clinic_id = $4))
        ORDER BY received_date DESC, accession_no DESC
        LIMIT $5 OFFSET $6""", [state, species, case_status, clinic_id, limit, offset])


def get_submission(con, accession_no: str) -> dict:
    head = query(con, "SELECT * FROM v_submission_summary WHERE accession_no = $1", [accession_no])
    if not head:
        raise NotFound(f"No submission with accession number {accession_no}.")
    results = query(con, """
        SELECT result_id, sample_id, specimen_type, age_group, test_code, test_name, method,
               status, outcome, ct_value, sp_ratio, reported_date, turnaround_days
        FROM v_result_detail WHERE accession_no = $1
        ORDER BY sample_id, test_code""", [accession_no])
    return {**head[0], "results": results}


def positivity_by_month(con, test_code: str, state: str | None = None,
                        date_from: date | str = "2025-01-01", date_to: date | str | None = None) -> list[dict]:
    _require_test(con, test_code)
    return query(con, "SELECT * FROM positivity_by_month($1, $2, $3, $4)",
                 [test_code, state, str(date_from), str(date_to or config.AS_OF)])


def turnaround(con) -> list[dict]:
    return query(con, "SELECT * FROM v_turnaround ORDER BY test_code")


def pending_queue(con, as_of: date | None = None) -> list[dict]:
    return query(con, "SELECT * FROM pending_queue($1)", [str(as_of or config.AS_OF)])


def top_positive_sites(con, test_code: str, date_from: date | str = "2025-01-01", limit: int = 10) -> list[dict]:
    _require_test(con, test_code)
    return query(con, "SELECT * FROM top_positive_sites($1, $2, $3)", [test_code, str(date_from), limit])


def _require_test(con, test_code: str) -> dict:
    rows = query(con, "SELECT * FROM test_catalog WHERE test_code = $1", [test_code])
    if not rows:
        raise NotFound(f"Unknown test code {test_code}.")
    return rows[0]


# ---------- writes ----------

def create_submission(con, *, clinic_id: int, premises_id: int, received_date: date,
                      reason: str, samples: list[dict]) -> dict:
    """Log a new case: one submission, its samples, and a Pending row for each test ordered.

    samples: [{"specimen_type": "Oral fluid", "age_group": "Nursery", "tests": ["PRRSV-PCR"]}, ...]
    """
    if not samples:
        raise LabError("A submission needs at least one sample.")
    site = query(con, "SELECT * FROM premises WHERE premises_id = $1", [premises_id])
    if not site:
        raise NotFound(f"Unknown premises {premises_id}.")
    if site[0]["clinic_id"] != clinic_id:
        raise LabError("That premises is not a client of that clinic.")
    species = site[0]["species"]
    for sample in samples:
        if not sample.get("tests"):
            raise LabError("Every sample needs at least one test.")
        for code in sample["tests"]:
            test = _require_test(con, code)
            if test["species"] != species:
                raise LabError(f"{code} is a {test['species'].lower()} test; this site has {species.lower()}.")

    con.begin()
    try:
        sub_id = con.execute("SELECT nextval('seq_submission')").fetchall()[0][0]
        accession = f"{received_date:%Y}-N{sub_id}"
        run(con, "INSERT INTO submissions VALUES ($1, $2, $3, $4, $5, $6)",
            [sub_id, accession, clinic_id, premises_id, received_date, reason])
        for sample in samples:
            sample_id = con.execute("SELECT nextval('seq_sample')").fetchall()[0][0]
            run(con, "INSERT INTO samples VALUES ($1, $2, $3, $4)",
                [sample_id, sub_id, sample["specimen_type"], sample.get("age_group")])
            for code in dict.fromkeys(sample["tests"]):  # drop repeats, keep order
                run(con, """INSERT INTO results (result_id, sample_id, test_code, status)
                            VALUES (nextval('seq_result'), $1, $2, 'Pending')""", [sample_id, code])
        con.commit()
    except Exception:
        con.rollback()
        raise
    return get_submission(con, accession)


def record_result(con, result_id: int, *, outcome: str, reported_date: date,
                  ct_value: float | None = None, sp_ratio: float | None = None) -> dict:
    """Finalize one pending test result, with the checks a lab would require."""
    rows = query(con, "SELECT * FROM v_result_detail WHERE result_id = $1", [result_id])
    if not rows:
        raise NotFound(f"No result {result_id}.")
    row = rows[0]
    if row["status"] == "Final":
        raise LabError(f"Result {result_id} is already final; corrections need an amended report.")
    if outcome not in ("Positive", "Negative", "Suspect"):
        raise LabError("Outcome must be Positive, Negative or Suspect.")
    if reported_date < row["received_date"]:
        raise LabError("The report date can't be before the sample was received.")
    if ct_value is not None and row["method"] != "PCR":
        raise LabError("A Ct value only applies to PCR tests.")
    if sp_ratio is not None and row["method"] != "ELISA":
        raise LabError("An S/P ratio only applies to ELISA tests.")

    con.begin()
    try:
        run(con, """UPDATE results
                    SET status = 'Final', outcome = $2, ct_value = $3, sp_ratio = $4, reported_date = $5
                    WHERE result_id = $1 AND status = 'Pending'""",
            [result_id, outcome, ct_value, sp_ratio, reported_date])
        con.commit()
    except Exception:
        con.rollback()
        raise
    return query(con, "SELECT * FROM v_result_detail WHERE result_id = $1", [result_id])[0]
