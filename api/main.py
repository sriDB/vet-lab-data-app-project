"""REST API over the lab database.

    uvicorn api.main:app --reload        # then open http://127.0.0.1:8000/docs

The API holds the only read-write connection to the DuckDB file. Each request gets its
own cursor on that connection, which is how DuckDB shares one database across threads.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Literal

import duckdb
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, Field

from vetlab import assistant, config, db, procedures as procs

Species = Literal["Swine", "Bovine", "Poultry"]
CaseStatus = Literal["Received", "In progress", "Reported"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    path = Path(getattr(app.state, "db_path", config.DB_PATH))
    if not path.exists():
        raise RuntimeError(f"{path} not found. Build it first: python -m vetlab.build_db")
    app.state.con = db.connect(path)
    yield
    app.state.con.close()


app = FastAPI(
    title="Vet Lab Data API",
    version="1.0.0",
    description="Submissions, test results and reports for a veterinary diagnostic lab. "
                "All data in this demo is synthetic.",
    lifespan=lifespan,
)


def get_con(request: Request):
    cur = request.app.state.con.cursor()
    try:
        yield cur
    finally:
        cur.close()


def lab_call(fn, *args, **kwargs):
    """Turn lab-rule errors into 4xx answers instead of 500s."""
    try:
        return fn(*args, **kwargs)
    except procs.NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except procs.LabError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except duckdb.ConstraintException as exc:
        raise HTTPException(status_code=422, detail=f"Database rule broken: {exc}")


# ---------- request bodies ----------

class SampleIn(BaseModel):
    specimen_type: str = Field(min_length=1, max_length=60, examples=["Oral fluid"])
    age_group: str | None = Field(default=None, max_length=40, examples=["Nursery"])
    tests: list[str] = Field(min_length=1, examples=[["PRRSV-PCR", "IAV-S-PCR"]])


class SubmissionIn(BaseModel):
    clinic_id: int
    premises_id: int
    received_date: date
    reason: Literal["Diagnostic", "Surveillance", "Pre-movement"] = "Diagnostic"
    samples: list[SampleIn] = Field(min_length=1, max_length=50)


class ResultIn(BaseModel):
    outcome: Literal["Positive", "Negative", "Suspect"]
    reported_date: date
    ct_value: float | None = Field(default=None, ge=5, le=45)
    sp_ratio: float | None = Field(default=None, ge=0)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    mode: Literal["auto", "builtin", "ai"] = "auto"


# ---------- endpoints ----------

@app.get("/health")
def health(con=Depends(get_con)):
    n = con.execute("SELECT count(*) FROM submissions").fetchall()[0][0]
    return {"status": "ok", "submissions": n, "as_of": config.AS_OF, "ai_enabled": assistant.ai_available()}


@app.get("/tests")
def tests(con=Depends(get_con)):
    return procs.list_tests(con)


@app.get("/clinics")
def clinics(con=Depends(get_con)):
    return procs.query(con, """
        SELECT c.*, list({'premises_id': p.premises_id, 'site_code': p.site_code, 'species': p.species}
                         ORDER BY p.premises_id) AS premises
        FROM clinics c JOIN premises p USING (clinic_id)
        GROUP BY ALL ORDER BY c.clinic_id""")


@app.get("/submissions")
def submissions(state: str | None = Query(default=None, min_length=2, max_length=2),
                species: Species | None = None, case_status: CaseStatus | None = None,
                clinic_id: int | None = None, limit: int = Query(default=50, ge=1, le=500),
                offset: int = Query(default=0, ge=0), con=Depends(get_con)):
    return procs.list_submissions(con, state=state.upper() if state else None, species=species,
                                  case_status=case_status, clinic_id=clinic_id, limit=limit, offset=offset)


@app.get("/submissions/{accession_no}")
def submission(accession_no: str, con=Depends(get_con)):
    return lab_call(procs.get_submission, con, accession_no)


@app.post("/submissions", status_code=201)
def create_submission(body: SubmissionIn, con=Depends(get_con)):
    return lab_call(procs.create_submission, con, clinic_id=body.clinic_id, premises_id=body.premises_id,
                    received_date=body.received_date, reason=body.reason,
                    samples=[s.model_dump() for s in body.samples])


@app.put("/results/{result_id}")
def record_result(result_id: int, body: ResultIn, con=Depends(get_con)):
    return lab_call(procs.record_result, con, result_id, outcome=body.outcome,
                    reported_date=body.reported_date, ct_value=body.ct_value, sp_ratio=body.sp_ratio)


@app.get("/reports/positivity")
def positivity(test_code: str, state: str | None = None, date_from: date = date(2025, 1, 1),
               date_to: date | None = None, con=Depends(get_con)):
    return lab_call(procs.positivity_by_month, con, test_code, state.upper() if state else None,
                    date_from, date_to)


@app.get("/reports/turnaround")
def turnaround(con=Depends(get_con)):
    return procs.turnaround(con)


@app.get("/reports/top-sites")
def top_sites(test_code: str, date_from: date = date(2025, 1, 1),
              limit: int = Query(default=10, ge=1, le=100), con=Depends(get_con)):
    return lab_call(procs.top_positive_sites, con, test_code, date_from, limit)


@app.get("/queue/pending")
def pending(as_of: date | None = None, con=Depends(get_con)):
    return procs.pending_queue(con, as_of)


@app.post("/ask")
def ask(body: AskIn, con=Depends(get_con)):
    return assistant.ask(con, body.question, mode=body.mode).to_dict()
