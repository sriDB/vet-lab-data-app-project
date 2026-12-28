-- Veterinary diagnostic lab: core tables (DuckDB).
-- One submission (a case, with an accession number) holds one or more samples;
-- each sample gets one row per test ordered, which starts as Pending and becomes Final.

CREATE TABLE IF NOT EXISTS clinics (
    clinic_id   INTEGER PRIMARY KEY,
    name        VARCHAR NOT NULL,
    city        VARCHAR NOT NULL,
    state       VARCHAR(2) NOT NULL
);

CREATE TABLE IF NOT EXISTS premises (
    premises_id INTEGER PRIMARY KEY,
    clinic_id   INTEGER NOT NULL REFERENCES clinics (clinic_id),
    site_code   VARCHAR NOT NULL UNIQUE,
    species     VARCHAR NOT NULL CHECK (species IN ('Swine', 'Bovine', 'Poultry')),
    state       VARCHAR(2) NOT NULL,
    county      VARCHAR NOT NULL,
    head_count  INTEGER CHECK (head_count > 0)
);

CREATE TABLE IF NOT EXISTS test_catalog (
    test_code               VARCHAR PRIMARY KEY,
    test_name               VARCHAR NOT NULL,
    method                  VARCHAR NOT NULL CHECK (method IN ('PCR', 'ELISA', 'Culture')),
    target                  VARCHAR NOT NULL,
    species                 VARCHAR NOT NULL CHECK (species IN ('Swine', 'Bovine', 'Poultry')),
    turnaround_target_days  INTEGER NOT NULL CHECK (turnaround_target_days > 0)
);

CREATE TABLE IF NOT EXISTS submissions (
    submission_id  INTEGER PRIMARY KEY,
    accession_no   VARCHAR NOT NULL UNIQUE,
    clinic_id      INTEGER NOT NULL REFERENCES clinics (clinic_id),
    premises_id    INTEGER NOT NULL REFERENCES premises (premises_id),
    received_date  DATE NOT NULL,
    reason         VARCHAR NOT NULL CHECK (reason IN ('Diagnostic', 'Surveillance', 'Pre-movement'))
);

CREATE TABLE IF NOT EXISTS samples (
    sample_id      INTEGER PRIMARY KEY,
    submission_id  INTEGER NOT NULL REFERENCES submissions (submission_id),
    specimen_type  VARCHAR NOT NULL,
    age_group      VARCHAR
);

CREATE TABLE IF NOT EXISTS results (
    result_id     INTEGER PRIMARY KEY,
    sample_id     INTEGER NOT NULL REFERENCES samples (sample_id),
    test_code     VARCHAR NOT NULL REFERENCES test_catalog (test_code),
    status        VARCHAR NOT NULL CHECK (status IN ('Pending', 'Final')),
    outcome       VARCHAR CHECK (outcome IN ('Positive', 'Negative', 'Suspect')),
    ct_value      DOUBLE CHECK (ct_value BETWEEN 5 AND 45),   -- PCR cycle threshold; lower = more target
    sp_ratio      DOUBLE CHECK (sp_ratio >= 0),               -- ELISA sample-to-positive ratio
    reported_date DATE,
    UNIQUE (sample_id, test_code),
    -- A final result must have an outcome and a report date; a pending one must have neither.
    CHECK ((status = 'Final' AND outcome IS NOT NULL AND reported_date IS NOT NULL)
        OR (status = 'Pending' AND outcome IS NULL AND reported_date IS NULL))
);

CREATE SEQUENCE IF NOT EXISTS seq_submission START 100000;
CREATE SEQUENCE IF NOT EXISTS seq_sample START 1000000;
CREATE SEQUENCE IF NOT EXISTS seq_result START 1000000;
