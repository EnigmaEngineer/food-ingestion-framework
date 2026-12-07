-- The control schema, as DDL, for the reader who wants the shape without reading HCL.
--
-- The authority is infra/snowflake.tf and this file is checked against it. A column
-- added to the Terraform and not here is a finding, which is what
-- tests/test_snowflake_rules.py asserts, because two hand maintained copies of one
-- schema drift and the drift is silent.
--
-- SOURCES and WATERMARKS are not here. They are written by scripts/onboard.py from the
-- YAML contracts and the sqlite shape in ingest/control.py is the authority for those.
--
-- The line below is read by ingest/teardown.py, which compares the sqlite control model
-- against the warehouse and reports every table that exists only locally. Declaring the
-- deliberate ones here means the rest are findings rather than noise, and a table added
-- to ingest/control.py with no entry here shows up as the gap it is.
-- local-only: SOURCES, WATERMARKS

CREATE TABLE IF NOT EXISTS FOODINGEST_INGEST.CONTROL.LOAD_AUDIT (
    LOAD_ID          NUMBER(18,0) NOT NULL AUTOINCREMENT,
    SOURCE_ID        VARCHAR(64)  NOT NULL,
    ROWS_READ        NUMBER(18,0),
    ROWS_LOADED      NUMBER(18,0),
    ROWS_QUARANTINED NUMBER(18,0),
    CONTROL_COLUMN   VARCHAR(64),
    CONTROL_SOURCE   NUMBER(18,6),
    CONTROL_TARGET   NUMBER(18,6),
    CONTROL_BASIS    VARCHAR(16),
    FILES_LOADED     NUMBER(9,0),
    FILES_SKIPPED    NUMBER(9,0),
    VERDICT          VARCHAR(16)  NOT NULL,
    HIGH_WATERMARK   VARCHAR(64)
);
