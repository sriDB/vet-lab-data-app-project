from datetime import date

from vetlab import assistant

AS_OF = date(2026, 12, 15)


def test_reads_test_state_and_period():
    assert assistant.find_test("prrs in nursery pigs") == "PRRSV-PCR"
    assert assistant.find_test("avian influenza") == "AIV-PCR"
    assert assistant.find_test("swine flu") == "IAV-S-PCR"
    assert assistant.find_state("cases in Iowa") == "IA"
    assert assistant.find_state("what came in last week") is None  # "in" is not Indiana
    assert assistant.find_period("last 3 months", AS_OF)[0] == date(2026, 10, 1)
    assert assistant.find_period("in 2025", AS_OF)[:2] == (date(2025, 1, 1), date(2025, 12, 31))


def test_every_example_gets_a_builtin_answer(con):
    for question in assistant.EXAMPLES:
        answer = assistant.ask(con, question, AS_OF, mode="builtin")
        assert answer.source == "built-in", question
        assert answer.sql, question


def test_positivity_numbers_match_rows(con):
    answer = assistant.ask(con, "PRRSV positivity in 2025", AS_OF)
    pos = sum(r["n_positive"] for r in answer.rows)
    total = sum(r["n_final"] for r in answer.rows)
    assert f"{pos} of {total}" in answer.answer


def test_unknown_question_without_key_gets_help(con, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("VETLAB_AI", raising=False)
    answer = assistant.ask(con, "Is PRRS worse in winter?", AS_OF)
    assert answer.source == "help"


def test_sql_guard():
    assert assistant.check_sql("SELECT 1")[0]
    assert assistant.check_sql("with a as (select 1) select * from a;")[0]
    assert assistant.check_sql("SELECT 'drop table x' AS note")[0]  # words inside strings are fine
    for bad in ["DROP TABLE results", "SELECT 1; DELETE FROM results", "UPDATE results SET status='Final'",
                "SELECT * FROM read_csv('x.csv')", "COPY results TO 'out.csv'", "ATTACH 'x.db'", ""]:
        assert not assistant.check_sql(bad)[0], bad


def test_ai_path_runs_checked_sql(con):
    def fake_writer(question, as_of):
        return ("```sql\nSELECT test_code, count(*) AS n FROM v_result_detail "
                "WHERE status = 'Final' GROUP BY test_code ORDER BY n DESC\n```\nCounts of final results by test.")

    answer = assistant.ask(con, "Is PRRS worse in winter?", AS_OF, writer=fake_writer)
    assert answer.source == "ai" and answer.rows and answer.answer.startswith("Counts of final results")


def test_ai_path_refuses_writes(con):
    before = con.execute("SELECT count(*) FROM results").fetchall()[0][0]
    answer = assistant.ask(con, "anything", AS_OF, mode="ai",
                           writer=lambda q, d: "```sql\nDELETE FROM results\n```")
    assert answer.rows == [] and "didn't run" in answer.answer
    assert con.execute("SELECT count(*) FROM results").fetchall()[0][0] == before
