"""How the Streamlit app reaches the data.

ApiClient talks to the REST API (the normal setup: front end -> API -> database).
LocalClient calls the same functions directly on the DuckDB file, for when the API
isn't running. Only one of them is used at a time, because DuckDB lets one process
hold a file open for writing.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import requests

from vetlab import assistant, config, db, procedures as procs


class ClientError(Exception):
    pass


class ApiClient:
    mode = "REST API"

    def __init__(self, base_url: str = config.API_URL, timeout: float = 60):
        self.base = base_url.rstrip("/")
        self.timeout = timeout

    def _call(self, method: str, path: str, **kwargs) -> Any:
        resp = requests.request(method, self.base + path, timeout=self.timeout, **kwargs)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail")
            except ValueError:
                detail = resp.text
            raise ClientError(str(detail))
        return resp.json()

    def health(self): return self._call("GET", "/health")
    def tests(self): return self._call("GET", "/tests")
    def clinics(self): return self._call("GET", "/clinics")
    def submissions(self, **filters): return self._call("GET", "/submissions", params={k: v for k, v in filters.items() if v})
    def submission(self, accession_no): return self._call("GET", f"/submissions/{accession_no}")
    def create_submission(self, body): return self._call("POST", "/submissions", json=body)
    def record_result(self, result_id, body): return self._call("PUT", f"/results/{result_id}", json=body)
    def turnaround(self): return self._call("GET", "/reports/turnaround")
    def pending(self): return self._call("GET", "/queue/pending")
    def ask(self, question, mode="auto"): return self._call("POST", "/ask", json={"question": question, "mode": mode})

    def positivity(self, test_code, state=None, date_from="2025-01-01"):
        params = {"test_code": test_code, "date_from": date_from}
        if state:
            params["state"] = state
        return self._call("GET", "/reports/positivity", params=params)


class LocalClient:
    mode = "local DuckDB file"

    def _run(self, fn, *args, **kwargs):
        con = db.connect()
        try:
            return fn(con, *args, **kwargs)
        except procs.LabError as exc:
            raise ClientError(str(exc))
        finally:
            con.close()

    def health(self):
        n = self._run(lambda con: con.execute("SELECT count(*) FROM submissions").fetchall()[0][0])
        return {"status": "ok", "submissions": n, "as_of": str(config.AS_OF), "ai_enabled": assistant.ai_available()}

    def tests(self): return self._run(procs.list_tests)
    def submissions(self, **filters): return self._run(procs.list_submissions, **{k: v for k, v in filters.items() if v})
    def submission(self, accession_no): return self._run(procs.get_submission, accession_no)
    def turnaround(self): return self._run(procs.turnaround)
    def pending(self): return self._run(procs.pending_queue)
    def ask(self, question, mode="auto"): return self._run(lambda con: assistant.ask(con, question, mode=mode).to_dict())
    def positivity(self, test_code, state=None, date_from="2025-01-01"):
        return self._run(procs.positivity_by_month, test_code, state, date_from)

    def clinics(self):
        return self._run(lambda con: procs.query(con, """
            SELECT c.*, list({'premises_id': p.premises_id, 'site_code': p.site_code, 'species': p.species}
                             ORDER BY p.premises_id) AS premises
            FROM clinics c JOIN premises p USING (clinic_id) GROUP BY ALL ORDER BY c.clinic_id"""))

    def create_submission(self, body):
        body = {**body, "received_date": date.fromisoformat(body["received_date"])}
        return self._run(lambda con: procs.create_submission(con, **body))

    def record_result(self, result_id, body):
        body = {**body, "reported_date": date.fromisoformat(body["reported_date"])}
        return self._run(lambda con: procs.record_result(con, result_id, **body))


def get_client():
    api = ApiClient()
    try:
        api.health()
        return api
    except (requests.RequestException, ClientError):
        if not config.DB_PATH.exists():
            raise ClientError(f"The API isn't running and {config.DB_PATH} doesn't exist. "
                              "Run: python -m vetlab.build_db")
        return LocalClient()
