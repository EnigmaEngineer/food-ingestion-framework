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
                                             │   load_once, reconciled against a query
                                             ▼
                                        control.record_load, basis queried

  SFTP drop ────┐
  mailbox msg ──┼──► ingest/connectors.py ──► Arrival(rows, declared, scope)
  OAuth pages ──┘            │                         │
                             │   the control total travels inside the payload
                             ▼                         ▼
             ingest/arrivals.py faults      loader.load_arrival, basis declared

  external stage ──► ingest/stage_load.py ──► COPY result, one row per file
   (a local model)          │                        status, rows_parsed, rows_loaded
                            │   load metadata keyed by path and etag, shared per table
                            ▼
             load_stage_copy ──► control.record_load, with files_loaded and files_skipped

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
contracts 5 columns 36 findings 0
rules 10 of which 5 read two collections, 10 fully covered
planted defects 71 of 75 pairs, 71 refused, 71 with the expected detail
generated rows sales 210 invoices 84 counts 60 recipe 6
```

Four of the seventy five pairs could not be planted. `usda_market_reports` declares no measured
quantity, so the unit and range defects have nothing to edit in it. Those four rows stay in
the output carrying their reason, because a skipped defect reads exactly like a killed one.
`vendor_orders` is the newest contract and it added fifteen plantable pairs without
adding a rule. That is the framework's own claim holding up under its own measurement.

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

## Three transports with no source to query, and what a travelling total is worth

The reconciliation above asks the source for its own count and sum. That needs a source
which is still there and still answerable, and two of the three transports a Logic App
picks up are neither. An SFTP drop is a file the supplier wrote and walked away from. A
mail attachment exists only in the message that carried it. Only the portal API can be
asked the same question twice.

So the control total has to travel inside the payload, which is what every EDI format
does and the name for it is a trailer. `ingest/connectors.py` reads one per transport and
returns the rows beside whatever the transport claimed about them. `ingest/arrivals.py`
damages the payload before anybody parses a row out of it.

The thing that decides what a declaration can catch is not the transport. It is the scope
the declaration covers. A trailer describes one file. A mail header describes one message
and the message may carry several attachments. An API envelope describes a whole result
set and is fixed before the walk even starts.

```
connector arrivals, 18 invoice rows and 30 order rows, pages of 8
  arm                            scope        arr land decl rowvar     variance recon verdict
  sftp.clean                     file          18   18   18      0          0.0  True pass
  sftp.lost_one_line             file          17   17   18     -1      -816.81 False break
  sftp.redelivered               file          36   18   36      0          0.0  True break
  mailbox.clean                  message       18   18   18      0          0.0  True pass
  mailbox.quoted_in_reply        message       24   18   18      6      3831.57 False break
  mailbox.redelivered            message       36   18   36      0          0.0  True break
  api.clean                      result_set    30   30   30      0          0.0  True pass
  api.page_boundary_overlap      result_set    31   30   30      1       311.81 False break
  api.page_capped_silently       result_set    24   24   30     -6     -3530.27 False break
  api.token_expired_midway       result_set    16   16   30    -14     -7619.32 False break
  mailbox.declaration_stripped   message       18   18 None   None         None False break
  sftp.transfer_cut              refused by the reader True
  11 arms, reconciliation caught 6, missed 2, of which 2 were flagged by the key check
```

Read the two `redelivered` rows. Both are a batch that is exactly twice what it should
be, and both reconcile to a variance of zero on the total and zero on the row count. That
is not a tolerance being too loose. Duplicating a payload duplicates its declaration along
with it, both sides of the subtraction move together, and no arithmetic over those two
numbers can see it. The only reason either load breaks is the primary key check in
`ingest/checks.py` flagging 18 repeated keys, which is a uniqueness constraint and a
different kind of check entirely.

Now read `mailbox.quoted_in_reply` against them. An attachment repeated inside one message
is a duplication below the declared scope, so only the arrived side moves, and the
variance is 3,831.57 against a declaration that stayed put. Same defect, one level down,
and the arithmetic sees it. `api.page_boundary_overlap` is the same story for one record
at 311.81, because the envelope total was read off the first page before the overlap
happened.

Two more worth naming. `sftp.transfer_cut` is refused by the reader rather than loaded,
because the trailer is the last line of the file and a transfer that stops partway takes
it along with the rows. Put those counts in a header instead and a truncated file arrives
carrying a confident declaration about rows that are not in it. And
`mailbox.declaration_stripped` is the case where a supplier quietly stops writing the
count: there is nothing to compare, so the load breaks and the audit records its basis as
`none`. Passing it would have put a null variance in a column that otherwise means
reconciled.

That last point is why `load_audit` gained a `control_basis` column today. A zero variance
against a queried source and a zero variance against the payload's own trailer are not the
same evidence, and an audit that cannot tell them apart invites somebody to read the
second as proof the source agrees.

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
is read from and one pipeline doing the incremental copy. `infra/logic_apps.tf` adds the
three workflow standard apps that pick up the sources the factory does not reach, each
with its definition held as JSON under `infra/workflows/` so the workflow can be read on
its own rather than through a heredoc inside HCL.

```
terraform fmt -check -recursive infra
terraform -chdir=infra init -backend=false
terraform -chdir=infra validate
```

`validate` passes on the committed configuration and it caught two real argument errors
while this was being written. The dataset resource takes `table_name` and has no `schema`
argument at all, which is worth knowing before writing a comment about the one you assumed
was there. What validate cannot have an opinion on is a configuration that is valid and
wrong, so fourteen rules read the files as text and judge them. Five of them read the
workflow definitions, where a valid workflow doing the wrong thing in the wrong order is
the only kind of defect there is.

```
azure configuration 7 files 59 blocks 3 activities, 0 findings
azure rules 14 of which 5 read two collections, 14 fully covered
azure defects 22 planted 22 refused 22 naming the reason, 1 trip a second rule
```

It reads 3 workflow definitions carrying 25 actions between them, counting the ones
nested inside a loop or a switch. A rule that only read the top level would report clean
on all three, because every step worth judging in these workflows is inside a Foreach or
an Until.

Every rule is pointed at a copy of the configuration carrying a defect written for it and
has to refuse that copy. Five rules read two collections and each of those carries one
defect per collection. `infra/fixtures/misspelled_attribute/` is the control for the
validator itself: a report saying validate found nothing reads the same whether validate is
discerning or whether it never ran, so the workflow fails if that directory is accepted.

Two things came out of reading the provider schema rather than the documentation. Both
authorization keys on the self hosted runtime are computed and neither is marked sensitive,
so the key a node registers with lands in Terraform state as plain text and nothing in the
provider stops it reaching a plan log. That is why there is no backend block yet and why
state does not belong on a laptop. A rule refuses any output that publishes the key, which
is the only part of it the configuration can control.

Two of the workflow rules were changed by the files they were written against rather than
by a planted defect. `the_storage_account_permits_a_shared_key` refused any account not
disabling shared keys, and `azurerm_logic_app_standard` takes `storage_account_access_key`
as a required argument, so the account holding run history cannot disable them and still
start. The rule now refuses a key grant nothing in the configuration reads, which is the
thing actually worth refusing, and it also refuses the reverse. And
`a_secret_bearing_action_leaves_its_run_history_readable` found the page fetch sending its
bearer token in a header with no `secureData` on it, which was a real defect in a file
written the same hour. Its first version then demanded that the same action hide its
outputs, which are purchase orders. It now asks for the side that holds the credential.

## The Snowflake load, which is written and not deployed

`infra/snowflake.tf` declares the database and its raw and control schemas. On top of
that it declares an Azure storage integration and an external stage that reads the
landing container through it. Then a CSV file format and the landing table and the audit
table. Then a warehouse and the loader role with four grants. `infra/snowflake/` holds
the two SQL files. One is the COPY statement and the other is the DDL for the audit
table. No plan has ever run against a Snowflake account. `cloud-ids.md` carries a blank
account identifier and a blank CI user name.

```
terraform fmt -check -diff -recursive infra
terraform -chdir=infra init -backend=false
terraform -chdir=infra validate
```

`validate` reported four deprecated resources on this file within minutes of it being
written. Each has a typed replacement. The generic storage integration. The generic
file format. The generic stage. And the primary key block on a table. All four are
fixed and the configuration now validates with no warnings at all. That is a better strike rate than
the Azure side, where ten planted defects produced one catch. The reason is that this
provider is mid migration rather than that validate got smarter.

The one defect it did not see is the one worth naming. `snowflake_table` and
`snowflake_table_constraint` are both marked preview resources in the provider schema,
and the provider refuses them unless `preview_features_enabled` names them.
`terraform validate` accepted the configuration with the list absent and both resources
present. So twelve rules read the HCL and the SQL as text and judge them.

```
snowflake rules 12 of which 4 read two collections, 12 fully covered, 0 findings on the committed configuration
snowflake defects 17 of which 17 planted 17 refused 17 naming the reason, 0 trip a second rule
```

## What the per load reconciliation can see once a COPY is in front of it

Every figure in this section comes from `ingest/stage_load.py`, which is a local model of
three documented behaviours and not a Snowflake run. A stage is a directory listing and
COPY INTO walks it. Load metadata lives per target table and is keyed by a file's path
together with its etag. `ON_ERROR` decides what a row the file format cannot parse does
and `CONTINUE` reports `rows_parsed` separately from `rows_loaded`.

```
stage loads, a model of COPY INTO and not a Snowflake run, 6 rows in a day declaring 2654.08
  arm                          on_error         load skip fail parsed loaded    variance dupk verdict
  stage.clean                  ABORT_STATEMENT     1    0    0      6      6         0.0    0 pass
  stage.same_path_redelivered  ABORT_STATEMENT     0    1    0      0      0        none    0 no_op
  stage.resend_second_name     ABORT_STATEMENT     1    1    0      6      6         0.0    0 pass
  stage.overwritten_in_place   ABORT_STATEMENT     1    0    0      6      6         0.0    0 pass
  stage.forced_reload          ABORT_STATEMENT     1    0    0      6      6         0.0    0 pass
  stage.on_error_continue      CONTINUE            1    0    0      6      4     -101.28    0 break
  stage.on_error_abort         ABORT_STATEMENT     0    0    1      0      0        none    0 break
  stage.on_error_skip_file     SKIP_FILE           1    0    1      6      6         0.0    0 break
  stage.no_trailer             ABORT_STATEMENT     1    0    0      6      6        none    0 break
  stage.empty_prefix           ABORT_STATEMENT     0    0    0      0      0        none    0 break
  10 arms, 4 pass, 1 no_op, 5 break
```

Two of those rows are the reason this section exists.

`stage.same_path_redelivered` loaded nothing and skipped one file, which is correct. A
supplier resending yesterday's file under yesterday's name is handled by load metadata
and there is nothing to do. `stage.empty_prefix` also loaded nothing and skipped nothing,
and it is broken. Before `files_skipped` was in the audit table both of those wrote a row
of zeroes, so a dashboard counting loaded rows showed a flat line for either reason.

The second one is harder. Load metadata is keyed by a path and not by the rows inside it,
so the same payload written under a second name is a second file and it loads. Inside one
COPY that reads exactly like the redelivery result on the mail transport above.

```
  one COPY carrying the resend too: 12 rows loaded, variance 0.0, 6 duplicate keys
```

Twice the rows and a variance of zero, because duplicating a payload duplicates its
trailer with it. The uniqueness check catches every repeated key and the arithmetic sees
nothing, which is the same conclusion the three transports reached by a different route.

Across two COPYs it is worse, and this is what a second file name actually produces. The
original is already in load metadata by the time the resend arrives, so the resend lands
on a later COPY on its own.

```
  the resend on a later COPY: 2 copies, 12 rows audited, absolute variance 0.0, 0 audit rows breaking
  and the target holds 12 rows over 6 distinct keys
  a file overwritten in place: 12 rows audited over 6 distinct keys, 0 audit rows breaking
```

Every audit row is correct. Each load reconciled against the trailer of the file it read
and each one reconciled exactly, so there is no variance anywhere to find and nothing in
the audit reports a break. The duplication exists only in the target table, and the
duplicate keys appear only when the two loads are graded together, which no per load
check does.

The second line is the same thing from a supplier who did nothing wrong. Correcting one
row and overwriting the file at the same path changes its etag, so the whole file loads
again and the rows that did not change land twice. Two clean audit rows, six duplicated
rows in the target.

The uncomfortable part is that Snowflake does not enforce a primary key. It is metadata,
`rely` is off in the configuration for that reason, and the check doing the catching in
these arms is `ingest/checks.py` rather than the warehouse. So in the deployed version of
this design the thing that sees a resend is a `MERGE` on the key or a scheduled query
counting distinct keys against rows. Neither is written and both are in the limitations.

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

495 checks, none skipped.

```
python3 -m pytest -q
```

The counts and digests above were derived on 2026-12-02 by `scripts/measure.py`. The
window table is the probe manifest and it carries the date the capture was taken, which
the capture file states itself.

`scripts/measure.py` derives every figure above and writes `measurements/latest.json`.
`tests/test_measure.py` runs that script into a temporary path and compares its arithmetic
against a grading the checks do themselves, so an edit to the script fails a check rather
than republishing a number.

## Known limitations

- Nothing is deployed and nothing has been planned. `terraform plan` needs credentials, so
  a variable validation block in this configuration grades nothing and the role assignment
  on the vault has never resolved a principal id. The three Logic Apps are definitions that
  no Logic App engine has parsed, and the Snowflake stage is a configuration no plan has read.
- The workflow rules grade the definitions against this repository's reading of the
  product and nothing else. A JSON file that satisfies all five would still be refused by
  the engine for something none of them knows about, and the `$connections` parameter in
  two of them resolves to a connection resource that is not declared in Terraform at all.
- The connector measurement runs on payloads this repository also wrote. The readers are
  graded against files `ingest/payloads.py` built, so the arms measure what the
  reconciliation does about a defect and not whether a real supplier's file parses. A
  genuine export from a point of sale system is the thing that would settle that.
- `load_arrival` reconciles on the arrived total and not the landed one, which is the same
  choice `load_once` makes. On the redelivered arms that means a reconciled true sitting
  beside a breaking verdict, and the two have to be read together.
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
  columns, and `infra/snowflake/control.sql` is that DDL. A rule compares the two column
  lists and nothing has ever run the DDL.
- `ingest/stage_load.py` is a model of three documented COPY INTO behaviours and not a
  Snowflake client. Every figure in the stage section is a property of that model. It never
  expires load metadata and the service does so after 64 days. It also has nothing to say
  about a partitioned stage or about `MATCH_BY_COLUMN_NAME` or about a transformation
  inside the COPY.
- Nothing dedupes on the way into the landing table. The arms show that a per load
  reconciliation cannot see a resend under a second name, and the fix is a `MERGE` on the
  primary key or a scheduled query comparing distinct keys against rows. Neither exists.
- Snowflake does not enforce the primary key the configuration declares. The duplicate key
  findings in the stage arms come from `ingest/checks.py` reading the rows before they
  would reach the warehouse, so the deployed version of this design has no equivalent until
  the merge above is written.
- The COPY statement reads a `STAGE_TRAILERS` table that Terraform does not declare. The
  trailer rows need a second COPY over the same files with a different file format, and
  writing that against a stage no run can list would be guessing at each supplier's trailer
  layout. The TODO in the file says so.
- `preview_features_enabled` is a hand kept list of two feature names in
  `ingest/snowflake_rules.py`. Deriving it needs the provider downloaded and the suite runs
  where terraform is absent, so a check compares the list against the resources the
  configuration uses rather than against the provider.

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
