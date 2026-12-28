-- Reporting views and table macros (DuckDB).
-- The macros play the part that stored procedures play in SQL Server: named,
-- parameterized queries the API and the chat call by name. See README for the mapping.

CREATE OR REPLACE VIEW v_result_detail AS
SELECT
    r.result_id,
    s.accession_no,
    s.submission_id,
    s.received_date,
    s.reason,
    c.clinic_id,
    c.name            AS clinic_name,
    p.site_code,
    p.species,
    p.state,
    p.county,
    sm.sample_id,
    sm.specimen_type,
    sm.age_group,
    t.test_code,
    t.test_name,
    t.method,
    t.target,
    t.turnaround_target_days,
    r.status,
    r.outcome,
    r.ct_value,
    r.sp_ratio,
    r.reported_date,
    CASE WHEN r.status = 'Final'
         THEN date_diff('day', s.received_date, r.reported_date) END AS turnaround_days
FROM results r
JOIN samples sm     ON sm.sample_id = r.sample_id
JOIN submissions s  ON s.submission_id = sm.submission_id
JOIN premises p     ON p.premises_id = s.premises_id
JOIN clinics c      ON c.clinic_id = s.clinic_id
JOIN test_catalog t ON t.test_code = r.test_code;

-- One row per submission with its overall status.
CREATE OR REPLACE VIEW v_submission_summary AS
SELECT
    s.submission_id,
    s.accession_no,
    s.received_date,
    s.reason,
    c.name       AS clinic_name,
    p.site_code,
    p.species,
    p.state,
    p.county,
    count(DISTINCT sm.sample_id)                           AS n_samples,
    count(r.result_id)                                     AS n_tests,
    count(r.result_id) FILTER (WHERE r.status = 'Pending') AS n_pending,
    count(r.result_id) FILTER (WHERE r.outcome = 'Positive') AS n_positive,
    CASE
        WHEN count(r.result_id) FILTER (WHERE r.status = 'Pending') = 0 THEN 'Reported'
        WHEN count(r.result_id) FILTER (WHERE r.status = 'Final') = 0 THEN 'Received'
        ELSE 'In progress'
    END AS case_status
FROM submissions s
JOIN clinics c   ON c.clinic_id = s.clinic_id
JOIN premises p  ON p.premises_id = s.premises_id
LEFT JOIN samples sm ON sm.submission_id = s.submission_id
LEFT JOIN results r  ON r.sample_id = sm.sample_id
GROUP BY ALL;

-- Monthly test positivity. Suspect results count in the total but not as positive.
CREATE OR REPLACE VIEW v_monthly_positivity AS
SELECT
    test_code,
    test_name,
    state,
    date_trunc('month', received_date)::DATE           AS month,
    count(*)                                           AS n_final,
    count(*) FILTER (WHERE outcome = 'Positive')       AS n_positive,
    round(100.0 * count(*) FILTER (WHERE outcome = 'Positive') / count(*), 1) AS pct_positive
FROM v_result_detail
WHERE status = 'Final'
GROUP BY ALL;

-- Turnaround against each test's target.
CREATE OR REPLACE VIEW v_turnaround AS
SELECT
    test_code,
    test_name,
    turnaround_target_days,
    count(*)                                                    AS n_final,
    round(avg(turnaround_days), 2)                              AS avg_days,
    quantile_cont(turnaround_days, 0.9)                         AS p90_days,
    round(100.0 * avg(CASE WHEN turnaround_days <= turnaround_target_days THEN 1 ELSE 0 END), 1)
                                                                AS pct_on_time
FROM v_result_detail
WHERE status = 'Final'
GROUP BY ALL;

-- Work queue: every pending test, oldest first. as_of is the "today" to measure from.
CREATE OR REPLACE MACRO pending_queue(as_of) AS TABLE
SELECT
    result_id, accession_no, received_date, clinic_name, species, state,
    specimen_type, test_code, test_name, turnaround_target_days,
    date_diff('day', received_date, as_of::DATE) AS days_waiting,
    date_diff('day', received_date, as_of::DATE) > turnaround_target_days AS overdue
FROM v_result_detail
WHERE status = 'Pending'
ORDER BY received_date, accession_no, result_id;

-- Positivity for one test by month, optionally for one state (NULL = all states),
-- for samples received from p_from through p_to.
CREATE OR REPLACE MACRO positivity_by_month(p_test, p_state, p_from, p_to) AS TABLE
SELECT
    date_trunc('month', received_date)::DATE     AS month,
    count(*)                                     AS n_final,
    count(*) FILTER (WHERE outcome = 'Positive') AS n_positive,
    round(100.0 * count(*) FILTER (WHERE outcome = 'Positive') / count(*), 1) AS pct_positive
FROM v_result_detail
WHERE status = 'Final'
  AND test_code = p_test
  AND (p_state IS NULL OR state = p_state)
  AND received_date BETWEEN p_from::DATE AND p_to::DATE
GROUP BY ALL
ORDER BY month;

-- Premises with the most positive results for one test since a date.
CREATE OR REPLACE MACRO top_positive_sites(p_test, p_from, p_limit) AS TABLE
SELECT
    site_code, species, state, county, clinic_name,
    count(*)                                     AS n_final,
    count(*) FILTER (WHERE outcome = 'Positive') AS n_positive
FROM v_result_detail
WHERE status = 'Final'
  AND test_code = p_test
  AND received_date >= p_from::DATE
GROUP BY ALL
HAVING count(*) FILTER (WHERE outcome = 'Positive') > 0
ORDER BY n_positive DESC, n_final DESC, site_code
LIMIT p_limit;
