from datetime import date

import duckdb
import pytest

from vetlab import procedures as procs, seed


def test_build_is_repeatable():
    a, b = seed.generate(200), seed.generate(200)
    assert a.results.equals(b.results)


def test_row_counts_and_keys(con):
    n_results = con.execute("SELECT count(*) FROM results").fetchall()[0][0]
    n_detail = con.execute("SELECT count(*) FROM v_result_detail").fetchall()[0][0]
    assert n_results > 0 and n_results == n_detail  # every result joins to its sample, case, site and test


def test_tests_match_site_species(con):
    bad = con.execute("""SELECT count(*) FROM v_result_detail d JOIN test_catalog t USING (test_code)
                         WHERE d.species <> t.species""").fetchall()[0][0]
    assert bad == 0


def test_final_results_are_complete(con):
    rows = con.execute("""SELECT count(*) FROM results WHERE status = 'Final'
                          AND (outcome IS NULL OR reported_date IS NULL)""").fetchall()[0][0]
    assert rows == 0


def test_constraints_reject_bad_rows(con):
    with pytest.raises(duckdb.ConstraintException):  # outcome not in the allowed list
        con.execute("INSERT INTO results VALUES (1, 1000000, 'PRRSV-PCR', 'Final', 'Maybe', NULL, NULL, DATE '2026-01-01')")
    with pytest.raises(duckdb.ConstraintException):  # sample that doesn't exist
        con.execute("INSERT INTO results VALUES (2, 999, 'PRRSV-PCR', 'Pending', NULL, NULL, NULL, NULL)")
    with pytest.raises(duckdb.ConstraintException):  # pending row can't carry an outcome
        con.execute("INSERT INTO results VALUES (3, 1000000, 'MHP-PCR', 'Pending', 'Negative', NULL, NULL, NULL)")


def test_positivity_macro_matches_raw_count(con):
    rows = procs.positivity_by_month(con, "PRRSV-PCR", None, "2025-01-01")
    raw = con.execute("""SELECT count(*) FILTER (WHERE outcome = 'Positive'), count(*)
                         FROM v_result_detail WHERE status = 'Final' AND test_code = 'PRRSV-PCR'""").fetchall()[0]
    assert (sum(r["n_positive"] for r in rows), sum(r["n_final"] for r in rows)) == raw


def test_record_result_flow(con):
    item = procs.pending_queue(con)[0]
    method = con.execute("SELECT method FROM test_catalog WHERE test_code = $1", [item["test_code"]]).fetchall()[0][0]
    ct = 25.0 if method == "PCR" else None
    saved = procs.record_result(con, item["result_id"], outcome="Positive", reported_date=date(2026, 12, 15), ct_value=ct)
    assert saved["status"] == "Final" and saved["outcome"] == "Positive"
    with pytest.raises(procs.LabError, match="already final"):
        procs.record_result(con, item["result_id"], outcome="Negative", reported_date=date(2026, 12, 15))


def test_record_result_checks(con):
    item = procs.pending_queue(con)[0]
    with pytest.raises(procs.LabError, match="before the sample was received"):
        procs.record_result(con, item["result_id"], outcome="Negative", reported_date=date(2020, 1, 1))
    with pytest.raises(procs.NotFound):
        procs.record_result(con, 1, outcome="Negative", reported_date=date(2026, 12, 15))


def test_create_submission(con):
    site = con.execute("SELECT premises_id, clinic_id FROM premises WHERE species = 'Bovine' LIMIT 1").fetchall()[0]
    case = procs.create_submission(con, clinic_id=site[1], premises_id=site[0], received_date=date(2026, 12, 15),
                                   reason="Diagnostic",
                                   samples=[{"specimen_type": "Ear notch", "tests": ["BVDV-ELISA"]}] * 3)
    assert case["n_samples"] == 3 and case["n_pending"] == 3 and case["case_status"] == "Received"
    with pytest.raises(procs.LabError, match="swine test"):
        procs.create_submission(con, clinic_id=site[1], premises_id=site[0], received_date=date(2026, 12, 15),
                                reason="Diagnostic", samples=[{"specimen_type": "Serum", "tests": ["PRRSV-PCR"]}])


def test_app_connection_blocks_file_access(con):
    with pytest.raises(duckdb.Error):
        con.execute("SELECT * FROM read_csv('/etc/passwd')").fetchall()
    with pytest.raises(duckdb.Error):  # the setting is locked, so SQL can't switch it back on
        con.execute("SET enable_external_access = true")
