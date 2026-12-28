"""'Ask the lab data': answer plain-English questions about the lab's test results.

Two ways to answer, tried in this order:

1. Built-in questions (no key, no internet). A small matcher picks out the test, state
   and time period from the question and calls one of the named queries in
   procedures.py. Covers positivity, trends, turnaround, the pending queue, case counts,
   the sites with the most positives, and the test menu.
2. An AI model (optional). With ANTHROPIC_API_KEY set (or VETLAB_AI=1 after
   `ant auth login`), any other question goes to
   Claude, which writes one read-only SQL query over the reporting views. The app checks
   that the query is a single SELECT, runs it inside a transaction that is always rolled
   back, caps the rows, and shows the SQL next to the answer.

Every answer comes back with the SQL that produced it, so lab staff can check it.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from . import config, procedures as procs

ROW_LIMIT = 200
CLAUDE_MODEL = os.environ.get("VETLAB_CLAUDE_MODEL", "claude-opus-5-6")


@dataclass
class Answer:
    answer: str
    sql: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)
    source: str = "built-in"  # "built-in", "ai" or "help"

    def to_dict(self) -> dict:
        return {"answer": self.answer, "sql": self.sql, "rows": self.rows, "source": self.source}


# ---------- reading the question ----------

TEST_WORDS = [  # (pattern, test code); first match wins, so specific patterns come first
    (r"avian|bird|poultry|\bhpai\b|\baiv\b", "AIV-PCR"),
    (r"prrs", "PRRSV-PCR"),
    (r"\bped\b|pedv|epidemic diarrh", "PEDV-PCR"),
    (r"influenza|\bflu\b|\biav", "IAV-S-PCR"),
    (r"mycoplasma|\bmhp\b|hyopneumoniae", "MHP-PCR"),
    (r"bvd", "BVDV-ELISA"),
    (r"brsv|respiratory syncytial", "BRSV-PCR"),
    (r"johne", "JOHNES-ELISA"),
    (r"salmonella", "SAL-CULT"),
]
STATE_NAMES = {"iowa": "IA", "minnesota": "MN", "illinois": "IL", "nebraska": "NE",
               "south dakota": "SD", "missouri": "MO", "indiana": "IN"}
EXAMPLES = [
    "What is the PRRSV positivity rate in Iowa this year?",
    "Show the monthly trend for PEDV over the last 12 months",
    "Which sites had the most influenza positives in 2026?",
    "How is turnaround time for Salmonella culture?",
    "What is pending right now, and is anything overdue?",
    "How many submissions came from Minnesota in 2025?",
    "What tests does the lab run?",
]


def find_test(text: str) -> str | None:
    low = text.lower()
    for pattern, code in TEST_WORDS:
        if re.search(pattern, low):
            return code
    return None


def find_state(text: str) -> str | None:
    low = text.lower()
    for name, code in STATE_NAMES.items():
        if re.search(rf"\b{name}\b", low):
            return code
    # Two-letter codes only in capitals, so the word "in" is never read as Indiana.
    match = re.search(r"\b(IA|MN|IL|NE|SD|MO|IN)\b", text)
    return match.group(1) if match else None


def find_period(text: str, as_of: date) -> tuple[date, date, str]:
    """Return (from, to, words) for the time span the question names; default all data."""
    low = text.lower()
    months = re.search(r"(?:last|past)\s+(\d{1,2})\s+months?", low)
    if months:
        n = int(months.group(1))
        start_month = as_of.year * 12 + (as_of.month - 1) - (n - 1)
        start = date(start_month // 12, start_month % 12 + 1, 1)
        return start, as_of, f"in the last {n} months"
    if "this year" in low:
        return date(as_of.year, 1, 1), as_of, f"in {as_of.year} so far"
    if "last year" in low:
        y = as_of.year - 1
        return date(y, 1, 1), date(y, 12, 31), f"in {y}"
    year = re.search(r"\b(20\d\d)\b", low)
    if year:
        y = int(year.group(1))
        return date(y, 1, 1), min(date(y, 12, 31), as_of), f"in {y}"
    return date(2025, 1, 1), as_of, "since January 2025"


def _lit(value: Any) -> str:
    return "NULL" if value is None else f"'{value}'"


# ---------- built-in answers ----------

def _test_name(con, code: str) -> str:
    return procs.query(con, "SELECT test_name FROM test_catalog WHERE test_code = $1", [code])[0]["test_name"]


def _positivity(con, q: str, as_of: date) -> Answer | None:
    code = find_test(q)
    if not code:
        return None
    state = find_state(q)
    start, end, when = find_period(q, as_of)
    rows = procs.positivity_by_month(con, code, state, start, end)
    sql = f"SELECT * FROM positivity_by_month({_lit(code)}, {_lit(state)}, {_lit(start)}, {_lit(end)});"
    where = f" in {state}" if state else ""
    name = _test_name(con, code)
    if not rows:
        return Answer(f"There are no final {name} results{where} {when}.", sql, rows)
    n = sum(r["n_final"] for r in rows)
    pos = sum(r["n_positive"] for r in rows)
    text = f"{name}{where} {when}: {pos} of {n} final results were positive ({100 * pos / n:.1f}%)."
    # Name the highest month only among months with enough results to mean something.
    solid = [r for r in rows if r["n_final"] >= 10]
    if len(solid) > 1:
        peak = max(solid, key=lambda r: (r["pct_positive"], r["n_final"]))
        text += (f" The highest month with at least 10 results was {peak['month']:%B %Y} at "
                 f"{peak['pct_positive']}% ({peak['n_positive']} of {peak['n_final']}).")
    return Answer(text, sql, rows)


def _top_sites(con, q: str, as_of: date) -> Answer | None:
    code = find_test(q)
    if not code:
        return Answer("Which test do you mean? For example: which sites had the most PRRSV positives?",
                      source="help")
    start, end, when = find_period(q, as_of)
    rows = procs.top_positive_sites(con, code, start, 10)
    sql = f"SELECT * FROM top_positive_sites({_lit(code)}, {_lit(start)}, 10);"
    name = _test_name(con, code)
    if not rows:
        return Answer(f"No site had a positive {name} result since {start:%B %Y}.", sql, rows)
    top = rows[0]
    text = (f"Since {start:%B %Y}, {top['site_code']} ({top['county']} County, {top['state']}) had the most "
            f"{name} positives: {top['n_positive']} of {top['n_final']} results. The top {len(rows)} are listed.")
    return Answer(text, sql, rows)


def _turnaround(con, q: str, as_of: date) -> Answer:
    rows = procs.turnaround(con)
    sql = "SELECT * FROM v_turnaround ORDER BY test_code;"
    code = find_test(q)
    if code:
        rows = [r for r in rows if r["test_code"] == code]
        sql = f"SELECT * FROM v_turnaround WHERE test_code = {_lit(code)};"
        r = rows[0]
        text = (f"{r['test_name']} takes {r['avg_days']} days on average from receipt to report "
                f"(90% within {r['p90_days']:g} days). {r['pct_on_time']}% met the {r['turnaround_target_days']}-day target.")
    else:
        worst = min(rows, key=lambda r: r["pct_on_time"])
        text = (f"Across {sum(r['n_final'] for r in rows)} final results, the test least often on time is "
                f"{worst['test_name']}: {worst['pct_on_time']}% within its {worst['turnaround_target_days']}-day target.")
    return Answer(text, sql, rows)


def _pending(con, q: str, as_of: date) -> Answer:
    rows = procs.pending_queue(con, as_of)
    sql = f"SELECT * FROM pending_queue({_lit(as_of)});"
    overdue = [r for r in rows if r["overdue"]]
    cases = len({r["accession_no"] for r in rows})
    text = f"As of {as_of:%b %d, %Y}, {len(rows)} tests are pending across {cases} cases."
    if overdue:
        oldest = overdue[0]
        text += (f" {len(overdue)} are past their turnaround target; the oldest is {oldest['accession_no']} "
                 f"({oldest['test_name']}, waiting {oldest['days_waiting']} days).")
    else:
        text += " None is past its turnaround target."
    return Answer(text, sql, rows)


def _count_cases(con, q: str, as_of: date) -> Answer:
    state = find_state(q)
    start, end, when = find_period(q, as_of)
    sql = ("SELECT species, count(*) AS submissions FROM v_submission_summary\n"
           f"WHERE received_date BETWEEN {_lit(start)} AND {_lit(end)}"
           + (f" AND state = {_lit(state)}" if state else "") + "\nGROUP BY species ORDER BY submissions DESC;")
    rows = procs.query(con, """
        SELECT species, count(*) AS submissions FROM v_submission_summary
        WHERE received_date BETWEEN $1 AND $2 AND ($3 IS NULL OR state = $3)
        GROUP BY species ORDER BY submissions DESC""", [start, end, state])
    total = sum(r["submissions"] for r in rows)
    where = f" from {state}" if state else ""
    parts = ", ".join(f"{r['submissions']} {r['species'].lower()}" for r in rows)
    return Answer(f"The lab received {total} submissions{where} {when}" + (f" ({parts})." if parts else "."), sql, rows)


def _test_menu(con, q: str, as_of: date) -> Answer:
    rows = procs.list_tests(con)
    text = "The lab runs " + "; ".join(f"{r['test_name']} ({r['species'].lower()})" for r in rows) + "."
    return Answer(text, "SELECT * FROM test_catalog ORDER BY species, test_code;", rows)


INTENTS: list[tuple[str, Callable]] = [  # (pattern, handler); checked in order
    (r"\b(tests?|panel|menu)\b.*\b(run|offer|do|available)\b|\btest (menu|list)\b|what tests", _test_menu),
    (r"turnaround|how (long|fast)|on time|tat\b", _turnaround),
    (r"pending|backlog|queue|waiting|overdue|not (yet )?reported", _pending),
    (r"\b(which|what|top)\b.*\b(sites?|premises|farms?|herds?)\b", _top_sites),
    (r"how many\b.*\b(submissions?|cases?|accessions?)", _count_cases),
    (r"positiv|rate|trend|percent|%|by month|monthly|how (bad|common)", _positivity),
]


def builtin_answer(con, question: str, as_of: date | None = None) -> Answer | None:
    as_of = as_of or config.AS_OF
    for pattern, handler in INTENTS:
        if re.search(pattern, question, re.IGNORECASE):
            answer = handler(con, question, as_of)
            if answer is not None:
                return answer
    return None


def help_answer() -> Answer:
    return Answer("I can answer questions like these without an AI key:\n- " + "\n- ".join(EXAMPLES)
                  + "\nWith the AI step turned on (see the README), I can also try other questions by writing SQL.",
                  source="help")


# ---------- AI-written SQL ----------

SCHEMA_DOC = """
Views (DuckDB). Use only these.

v_result_detail  -- one row per test result
  result_id, accession_no, submission_id, received_date DATE, reason ('Diagnostic','Surveillance','Pre-movement'),
  clinic_id, clinic_name, site_code, species ('Swine','Bovine','Poultry'), state (IA, MN, IL, NE, SD, MO, IN), county,
  sample_id, specimen_type, age_group, test_code, test_name, method ('PCR','ELISA','Culture'), target,
  turnaround_target_days, status ('Pending','Final'), outcome ('Positive','Negative','Suspect', NULL while pending),
  ct_value (PCR cycle threshold, positives only; lower = more target), sp_ratio (ELISA), reported_date DATE,
  turnaround_days (received to reported, final only)

v_submission_summary  -- one row per submission (case)
  submission_id, accession_no, received_date, reason, clinic_name, site_code, species, state, county,
  n_samples, n_tests, n_pending, n_positive, case_status ('Received','In progress','Reported')

v_monthly_positivity  -- one row per test, state and month (final results only)
  test_code, test_name, state, month DATE, n_final, n_positive, pct_positive

v_turnaround  -- one row per test
  test_code, test_name, turnaround_target_days, n_final, avg_days, p90_days, pct_on_time

Test codes: PRRSV-PCR, PEDV-PCR, IAV-S-PCR, MHP-PCR (swine); BVDV-ELISA, BRSV-PCR, JOHNES-ELISA (bovine);
AIV-PCR, SAL-CULT (poultry).
""".strip()


def system_prompt(as_of: date) -> str:
    return f"""You write one DuckDB SQL query that answers a question about a veterinary diagnostic lab's test results.
The data is synthetic sample data that runs through {as_of:%Y-%m-%d}; treat that date as today.

{SCHEMA_DOC}

Rules:
- Return exactly one read-only SELECT statement (a WITH clause is fine). No other statements.
- Use only the views above.
- Positivity is positives divided by all final results; leave pending results out.
- Order rows so the answer is easy to read, and return at most {ROW_LIMIT} rows.
- If the question can't be answered from these views, return: SELECT 'not answerable from this data' AS note
- Reply with the query in a ```sql code block, then one plain sentence saying what it returns."""


_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|create|drop|alter|grant|revoke|truncate|copy|attach|detach|"
    r"install|load|pragma|export|import|set|reset|call|checkpoint|vacuum|begin|commit|rollback|"
    r"read_csv\w*|read_parquet|read_json\w*|read_text|read_blob|glob)\b",
    re.IGNORECASE,
)


def strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", sql)


def check_sql(sql: str) -> tuple[bool, str]:
    """Accept only one SELECT (or WITH ... SELECT) statement. Returns (ok, sql or reason)."""
    body = strip_comments(sql).strip().rstrip(";").strip()
    if not body:
        return False, "The query is empty."
    no_strings = re.sub(r"'(?:[^']|'')*'", "''", body)
    if ";" in no_strings:
        return False, "Only one statement is allowed."
    if not re.match(r"^(select|with)\b", body, re.IGNORECASE):
        return False, "Only SELECT queries are allowed."
    bad = _FORBIDDEN.search(no_strings)
    if bad:
        return False, f"The query uses a word that isn't allowed here: {bad.group(0).upper()}."
    return True, body


def extract_sql(text: str) -> tuple[str, str]:
    match = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip(), (text[: match.start()] + text[match.end():]).strip()
    return text.strip(), ""


def run_readonly(con, sql: str) -> list[dict]:
    """Run a checked SELECT in a transaction that is always rolled back, with a row cap."""
    cur = con.cursor()
    try:
        cur.begin()
        rows = procs.query(cur, f"SELECT * FROM (\n{sql}\n) AS answer LIMIT {ROW_LIMIT}")
    finally:
        cur.rollback()
        cur.close()
    return rows


def claude_writer(question: str, as_of: date) -> str:
    """Ask Claude for the SQL. Needs the anthropic package and ANTHROPIC_API_KEY."""
    import anthropic

    client = anthropic.Anthropic()
    response = client.beta.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=4000,
        output_config={"effort": "medium"},
        # If the model declines, the API retries on a fallback model in the same call.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=system_prompt(as_of),
        messages=[{"role": "user", "content": question}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("The model declined to answer that question.")
    return "".join(block.text for block in response.content if block.type == "text")


def ai_available() -> bool:
    """On when an API key is set, or when VETLAB_AI=1 (for a sign-in made with `ant auth login`)."""
    return bool(os.environ.get("ANTHROPIC_API_KEY")) or os.environ.get("VETLAB_AI") == "1"


def ai_answer(con, question: str, as_of: date | None = None,
              writer: Callable[[str, date], str] | None = None) -> Answer:
    as_of = as_of or config.AS_OF
    reply = (writer or claude_writer)(question, as_of)
    sql, explanation = extract_sql(reply)
    ok, checked = check_sql(sql)
    if not ok:
        return Answer(f"I didn't run the AI's query. {checked}", sql, source="ai")
    rows = run_readonly(con, checked)
    text = explanation or "Here is what the query returned."
    return Answer(f"{text} ({len(rows)} rows.)", checked + ";", rows, source="ai")


def ask(con, question: str, as_of: date | None = None, mode: str = "auto",
        writer: Callable[[str, date], str] | None = None) -> Answer:
    """mode: "auto" (built-in first, then AI if a key is set), "builtin", or "ai"."""
    question = (question or "").strip()
    if not question:
        return help_answer()
    if mode in ("auto", "builtin"):
        answer = builtin_answer(con, question, as_of)
        if answer is not None:
            return answer
        if mode == "builtin":
            return help_answer()
    if writer is None and not ai_available():
        return help_answer()
    try:
        return ai_answer(con, question, as_of, writer)
    except Exception as exc:  # network, key, model or SQL errors
        return Answer(f"The AI step didn't work: {exc}", source="ai")
