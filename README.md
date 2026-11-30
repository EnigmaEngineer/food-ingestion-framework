# Metadata driven ingestion framework for food distribution

Onboarding a new data source here is a configuration change rather than a new pipeline.
A control table and one YAML contract per source declare everything a load needs. The
file names the connector and the schedule. It also names the watermark column, the target
and the expected schema. A review of the YAML is therefore a review of the pipeline.

```
python scripts/onboard.py --db control.db
```

## What is real and what is synthetic

Sales, supplier invoices and inventory counts are generated. They are seeded, so every
count and digest in this document re-derives from a clean clone.

Market reports are real. They come from the public half of the USDA Market News service
and `fixtures/usda-published-7.json` is a committed capture of 660 reports taken on
2026-11-26.

No cloud resource has been created. The Azure configuration is written and graded and it
has never been applied, because the subscription it would deploy into has no trust set up
for this repository. The Snowflake half is not written. Nothing here is a claim that
either one runs.

## Architecture as it stands

```
contracts/*.yaml ──► scripts/onboard.py ──► control table
                            │                 sources       declarative, from the YAML
                            │                 watermarks    operational, never reset
                            │                 load_audit    one row per load
                            ▼
  SQL source ──► ingest/source_db.py ──► window ──► ingest/transport.py ──► arrived rows
       │                                                                          │
       │  count and sum over the source table                                     ▼
       └──────────────────────────────► ingest/loader.py ◄── ingest/checks.py verdict
                                             │
                                             ▼
                                        control.record_load, two totals per load

  ingest/units.py converts a declared range into canonical units for the row checks

  USDA Market News ──► ingest/usda.py ──► catalogue rows, watermark on the publish stamp
```

## The finding worth reading first

A plausible range is the obvious defence against a supplier changing the unit of a
quantity column. It is close to useless in one of the two directions.

Both arms below move one thing. The number in the invoice quantity column is scaled by the
factor a real unit switch would scale it by. The contract is untouched, so the bound stays
exactly where a review put it.

```
  arm                  factor     rows  caught  share   control total ratio
  pounds_to_kilograms  0.453592      84       0     0.0              0.453592
  pounds_to_ounces        16.0      84      46  0.5476                  16.0
```

A supplier moving from pounds to kilograms reports a smaller number for the same goods, so
every row lands further inside a bound it already passed. The range check sees nothing. The
same switch in the loud direction is caught on 46 of 84 rows, and even that is only the
rows whose original quantity was above 125 pounds.

The control total moves by the factor in both directions. That is the whole argument for
reconciling a control total against the source system on every load rather than trusting a
per row check, and it is why `load_audit` carries one.

## What the contract rules grade

Ten rules over the contract document. Five of them fire on an absence rather than on a
wrong value, which is the case a schema validator cannot reach. A numeric column with no
declared unit is well formed YAML and it is the defect this project exists to catch.

Each rule records how many independent collections it reads, and a rule reading two
carries two planted defects, one per collection. One edit that empties one collection and
fills another gets refused for two reasons at once and grades neither of them.

```
contracts 4 columns 29 findings 0
rules 10 of which 5 read two collections, 10 fully covered
planted defects 56 of 60 pairs, 56 refused, 56 with the expected detail
generated rows sales 210 invoices 84 counts 60 recipe 6
```

Four of the sixty pairs could not be planted. `usda_market_reports` declares no measured
quantity, so the unit and range defects have nothing to edit in it. Those four rows stay in
the output carrying their reason, because a skipped defect reads exactly like a killed one.

## What the public USDA endpoints actually give you

The service has two halves and only one of them answers without a key.

```
window        reports  declared  ids  titles  corrections
current_date        1         1    1       1            0
1                 242       242  242     242           13
2                 292       292  292     292           15
7                 660       660  660     660           53
30                957       957  957     957           81
```

Every row in every window carries a distinct report title. The 30 day window holds 957
reports against 242 in the last day, so a month is not four times a week. The feed returns
the latest publish of each report inside the window rather than every publish event.

That decides how the loader works. A watermark over `publishedDateMilliseconds` moves
forward correctly and cannot reconstruct what an earlier version of a report said, so a
correction is visible only because the row carries a flag. 53 of the 660 reports in the
committed capture are flagged as corrections.

The prices are in the other half. An unauthenticated request to the report rows endpoint
returns 403 with `Access is denied`, which is recorded in `ingest/usda.py` rather than
worked around.

## The reconciliation, and the one shape it cannot see

The load now has a real other side. `ingest/source_db.py` holds the rows in a SQL store
the loader does not own, and the count and the sum come back from a query over that table.
The loader sums what arrived. Those are two computations over two stores, which is the
only arrangement where a variance means anything.

Each arm below damages the copy in transit and leaves the source alone.

```
incremental load, 84 rows in the source, tolerance 0.005
  arm                        arrived  landed  rowvar     on arrival  after quarantine
  clean                           84      84      0            0.0               0.0
  lost_one_row                    83      83     -1         -176.2            -176.2
  duplicated_one_row              85      84      1          176.2               0.0
  substituted_one_row             84      83      0           0.11           -171.19
  unit_switch_to_kilograms        84      84      0   -5965.749537      -5965.749537
  closest quantity pair rows 35 and 50, gap 0.11
  source and loader totals agree exactly True
  a row arriving mid load with_a_ceiling     pass   rowvar   0 variance 0.0
  a row arriving mid load without_a_ceiling  break  rowvar  -1 variance -223.47
```

Read the substitution row. It drops one line and repeats another, so the row count comes
back exactly right and the sum moves by 0.11 against a total of 10,918.13. That is one
part in ninety nine thousand. The pair was chosen by searching the batch for the two
closest quantities, so it is the smallest variance a substitution can produce here.

This matters because of what a copy activity tells you. Data Factory reports how many rows
it wrote and nothing about what was in them, so the comparison available inside the factory
is a count. `infra/pipelines/copy_sql_server_incremental.json` fails the run when the source
count and `rowsCopied` disagree, and against a substitution both numbers are correct. The
sum has to be reconciled somewhere else or that damage lands silently.

Two smaller results in the same table. A repeated line is caught by the primary key check
and not by the total, because quarantining it puts the sum back to zero variance. And a
reconciliation with no upper bound fails a load for being punctual: a row inserted into the
source between the extract and the reconciliation query is counted on one side only.

## Which watermark the loader records, and why it usually changes nothing

The careful looking fix for a lost row is to take the high watermark from what arrived
rather than from what the source offered. Below, the transport drops the newest row once
and then works. Two runs per setting.

```
watermark source over 2 runs per setting
  source             watermark   gate   ever landed  lost for good
  supplier_invoices  extract     False           83              1
  supplier_invoices  extract     True            84              0
  supplier_invoices  delivered   False           83              1
  supplier_invoices  delivered   True            84              0
  supplier_invoices  rows 84 distinct stamps 14 at the newest 6
  pos_sales          extract     False          209              1
  pos_sales          extract     True           210              0
  pos_sales          delivered   False          210              0
  pos_sales          delivered   True           210              0
  pos_sales          rows 210 distinct stamps 174 at the newest 1
```

On invoices it recovers nothing. Six lines of one invoice share a timestamp, so another
line of the same invoice carries the watermark past the dropped row whichever side the
loader reads it from. On point of sale rows, where 174 stamps cover 210 rows and the newest
is unique, the same setting recovers the row.

So the fix works exactly where the watermark column happens to be unique per row, and a
README that claimed it as the answer would be describing a property of the data rather than
of the loader. The mechanism that recovers the row on both sources is the total
reconciliation. It fails the first load, the watermark stays where it was, and the next run
reads the window again.

## The Azure configuration, which is written and not deployed

Terraform under `infra/` declares a Data Factory and a self hosted integration runtime
that reaches the source network. It also declares the Key Vault the SQL connection string
is read from and one pipeline doing the incremental copy.

```
terraform fmt -check -recursive infra
terraform -chdir=infra init -backend=false
terraform -chdir=infra validate
```

`validate` passes on the committed configuration and it caught two real argument errors
while this was being written. The dataset resource takes `table_name` and has no `schema`
argument at all, which is worth knowing before writing a comment about the one you assumed
was there. What validate cannot have an opinion on is a configuration that is valid and
wrong, so nine rules read the files as text and judge them.

```
azure configuration 5 files 27 blocks 3 activities, 0 findings
azure rules 9 of which 3 read two collections, 9 fully covered
azure defects 13 planted 13 refused 13 naming the reason, 1 trip a second rule
```

Every rule is pointed at a copy of the configuration carrying a defect written for it and
has to refuse that copy. Three rules read two collections and each of those carries one
defect per collection. `infra/fixtures/misspelled_attribute/` is the control for the
validator itself: a report saying validate found nothing reads the same whether validate is
discerning or whether it never ran, so the workflow fails if that directory is accepted.

Two things came out of reading the provider schema rather than the documentation. Both
authorization keys on the self hosted runtime are computed and neither is marked sensitive,
so the key a node registers with lands in Terraform state as plain text and nothing in the
provider stops it reaching a plan log. That is why there is no backend block yet and why
state does not belong on a laptop. A rule refuses any output that publishes the key, which
is the only part of it the configuration can control.

## The dates this document publishes

Three files hold the date the USDA capture was taken. The capture states it in
`createdDate`, the probe manifest records it in `captured_on` and this README prints it
in prose. Before today none of the three was derived from another. Each one was moved
four months forward in turn and the whole suite passed on all three.

```
capture date 2026-11-26 held in 3 places, 0 disagree, 3 of 3 moves refused
```

The capture is the authority, because the service wrote that field and nothing in this
repository did. `captured_on` now comes from it, `--measured-on` on the probe is a cross
check that refuses a run rather than a field the run gets to set, and
`ingest/doc_dates.py` compares the prose against the capture. The third arm moves the
capture and leaves both copies alone, which is the direction three fields compared
against each other cannot see.

## Checks

303 checks, none skipped.

```
python3 -m pytest -q
```

The counts and digests above were derived on 2026-11-30 by `scripts/measure.py`. The
window table is the probe manifest and it carries the date the capture was taken, which
the capture file states itself.

`scripts/measure.py` derives every figure above and writes `measurements/latest.json`.
`tests/test_measure.py` runs that script into a temporary path and compares its arithmetic
against a grading the checks do themselves, so an edit to the script fails a check rather
than republishing a number.

## Known limitations

- Nothing is deployed and nothing has been planned. `terraform plan` needs credentials, so
  a variable validation block in this configuration grades nothing and the role assignment
  on the vault has never resolved a principal id. There is no Logic App and no Snowflake
  stage.
- The integration runtime resource creates the runtime object inside the factory and
  installs nothing. A node on the source network has to be registered against it with an
  auth key by hand, and that key is a credential this repository never holds.
- The pipeline reconciles a row count and not a sum, because the copy activity reports only
  what it wrote. The measurement above says what that misses.
- The range check cannot see a unit change in the shrinking direction. A distributional
  check against a trailing baseline is the mechanism that could, and it is not written.
- Quarantine is not built. A breaking load is audited and refuses to advance its watermark,
  and the rows are not routed anywhere yet.
- The source store is sqlite standing in for SQL Server. The window query, the strict
  inequality and the control totals are the same shape, and nothing about the driver or the
  network is exercised.
- The reconciliation tolerance is 0.005 and it is not doing any work. The source sum and the
  loader sum agreed to the float on this corpus, which is a property of 84 values carrying
  two decimal places rather than a guarantee.
- A row lost to the watermark boundary is only measured at the newest stamp. A row sharing
  a stamp in the middle of a window has the same exposure and no arm reaches it.
- The real source is a catalogue rather than prices. Supplier price variance against market
  prices needs the keyed endpoint and this build holds no key.
- `scripts/probe_usda.py` is the only thing that touches the network, and its counts are a
  property of the date they were taken. They are kept in a separate manifest that says so.
- The control table is sqlite. In Snowflake it is a table in a control schema with the same
  columns, and that move is not made.

## What I would do differently

The unit arms should have come before the range check rather than after it. The range was
written because a contract obviously wants plausible bounds, and measuring what it catches
took twenty minutes and changed what the next step has to be.

The same mistake, one layer out. The first version of this loader asked the source for its
control total and then handed the loader's own sum back as both sides of the comparison,
and the variance it published was 0.0. A number computed twice looks exactly like a number
that agrees. The fix was to give the source a store the loader cannot read and the fix took
less time than deciding the first version was wrong.

The audit table stores totals and not keys. So the question "which row went missing" has no
answer after a load closes its window, only "how many". Carrying a key digest per load
would answer it and cost a column.
