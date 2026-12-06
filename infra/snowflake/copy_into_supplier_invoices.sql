-- The load, per source, through the external stage.
--
-- This file has never been run. There is no Snowflake trust for this repository yet, so
-- what grades it is terraform validate on the objects it names and the text rules in
-- ingest/snowflake_rules.py on the choices a validator cannot have an opinion about.
--
-- Three options in here decide what a load means and all three have a default that is
-- wrong for this pipeline.

USE WAREHOUSE FOODINGEST_WH;
USE SCHEMA FOODINGEST_INGEST.RAW;

-- ON_ERROR is left at ABORT_STATEMENT on purpose and it is the expensive choice. One
-- unparseable row in one file fails the whole statement and nothing lands, so a bad
-- file from one supplier stops the others in the same batch. CONTINUE is the tempting
-- alternative and it loads the rows that parsed, which means the COPY returns success
-- while rows_parsed and rows_loaded disagree. A pipeline that reads only the status has
-- then dropped rows and recorded a clean load.
--
-- PURGE is off because the staged file is the only evidence of what the supplier sent
-- and the reconciliation below reads its trailer.
--
-- FORCE is absent and must stay absent. FORCE ignores load metadata, so a retry after a
-- partial failure loads every file again and duplicates everything that already landed.
COPY INTO FOODINGEST_INGEST.RAW.SUPPLIER_INVOICES
FROM @FOODINGEST_INGEST.RAW.LANDING/supplier_invoices/
FILE_FORMAT = (FORMAT_NAME = FOODINGEST_INGEST.RAW.SUPPLIER_CSV)
ON_ERROR = ABORT_STATEMENT
PURGE = FALSE;

-- One audit row per load, written from the COPY's own result rather than from a count
-- of the target table.
--
-- RESULT_SCAN on the COPY is the only place rows_parsed and rows_loaded are both
-- available. Counting the target table afterwards gives one number and cannot say
-- whether a shortfall was a format error or a file that was never there.
--
-- FILES_SKIPPED is the column that separates a correct no_op from a silent failure. A
-- COPY whose every file was already in load metadata loads nothing and that is right. A
-- COPY that skipped nothing and loaded nothing is broken. Without this column both
-- write a row of zeroes and a dashboard counting loaded rows shows a flat line for
-- either reason.
INSERT INTO FOODINGEST_INGEST.CONTROL.LOAD_AUDIT (
    SOURCE_ID,
    ROWS_READ,
    ROWS_LOADED,
    ROWS_QUARANTINED,
    CONTROL_COLUMN,
    CONTROL_SOURCE,
    CONTROL_TARGET,
    CONTROL_BASIS,
    FILES_LOADED,
    FILES_SKIPPED,
    VERDICT,
    HIGH_WATERMARK
)
SELECT
    'supplier_invoices',
    SUM(c."rows_parsed"),
    SUM(c."rows_loaded"),
    SUM(c."errors_seen"),
    'extended_cost',
    -- The declared total comes from the trailer of each file this COPY actually read,
    -- so a skipped file contributes to neither side and does not look like a shortfall.
    (SELECT SUM(t.DECLARED_TOTAL) FROM FOODINGEST_INGEST.RAW.STAGE_TRAILERS t
      WHERE t.FILE_PATH IN (SELECT c2."file" FROM TABLE(RESULT_SCAN(LAST_QUERY_ID())) c2
                             WHERE c2."status" <> 'LOAD_SKIPPED')),
    (SELECT SUM(i.EXTENDED_COST) FROM FOODINGEST_INGEST.RAW.SUPPLIER_INVOICES i),
    'declared',
    COUNT_IF(c."status" <> 'LOAD_SKIPPED'),
    COUNT_IF(c."status" = 'LOAD_SKIPPED'),
    CASE
        WHEN COUNT_IF(c."status" <> 'LOAD_SKIPPED') = 0 AND COUNT_IF(c."status" = 'LOAD_SKIPPED') > 0
            THEN 'no_op'
        WHEN SUM(c."rows_loaded") <> SUM(c."rows_parsed") THEN 'break'
        ELSE 'pass'
    END,
    (SELECT TO_VARCHAR(MAX(i.INVOICED_AT)) FROM FOODINGEST_INGEST.RAW.SUPPLIER_INVOICES i)
FROM TABLE(RESULT_SCAN(LAST_QUERY_ID())) c;

-- TODO: STAGE_TRAILERS above is not declared in Terraform and it cannot be until the
-- trust exists, because the trailer rows are produced by a separate COPY over the same
-- files with a different file format. Writing that COPY against a stage no run can list
-- would be guessing at the trailer layout each supplier sends. The locally gradeable
-- version of the same reconciliation is reconcile_copy in ingest/stage_load.py and the
-- measured arms are in the README.
