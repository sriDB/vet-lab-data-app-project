def test_health(api):
    body = api.get("/health").json()
    assert body["status"] == "ok" and body["submissions"] == 400


def test_list_and_get_submission(api):
    rows = api.get("/submissions", params={"species": "Swine", "limit": 5}).json()
    assert len(rows) == 5 and all(r["species"] == "Swine" for r in rows)
    case = api.get(f"/submissions/{rows[0]['accession_no']}").json()
    assert case["results"] and case["accession_no"] == rows[0]["accession_no"]
    assert api.get("/submissions/nope").status_code == 404


def test_validation_errors(api):
    assert api.get("/submissions", params={"species": "Goat"}).status_code == 422
    assert api.get("/reports/positivity", params={"test_code": "XYZ"}).status_code == 404


def test_reports(api):
    trend = api.get("/reports/positivity", params={"test_code": "IAV-S-PCR", "state": "ia"}).json()
    assert trend and {"month", "n_final", "n_positive", "pct_positive"} <= set(trend[0])
    assert len(api.get("/reports/turnaround").json()) >= 1
    assert api.get("/reports/top-sites", params={"test_code": "PRRSV-PCR", "limit": 3}).status_code == 200


def test_create_then_finalize(api):
    clinic = api.get("/clinics").json()[0]
    site = clinic["premises"][0]
    test_code = next(t["test_code"] for t in api.get("/tests").json() if t["species"] == site["species"])
    made = api.post("/submissions", json={
        "clinic_id": clinic["clinic_id"], "premises_id": site["premises_id"], "received_date": "2026-12-14",
        "samples": [{"specimen_type": "Serum", "tests": [test_code]}]})
    assert made.status_code == 201, made.text
    result_id = made.json()["results"][0]["result_id"]
    done = api.put(f"/results/{result_id}", json={"outcome": "Negative", "reported_date": "2026-12-15"})
    assert done.status_code == 200 and done.json()["status"] == "Final"
    again = api.put(f"/results/{result_id}", json={"outcome": "Positive", "reported_date": "2026-12-15"})
    assert again.status_code == 422
    case = api.get(f"/submissions/{made.json()['accession_no']}").json()
    assert case["case_status"] == "Reported"


def test_ask(api):
    body = api.post("/ask", json={"question": "What is pending right now?", "mode": "builtin"}).json()
    assert body["source"] == "built-in" and "pending" in body["answer"] and body["sql"]
