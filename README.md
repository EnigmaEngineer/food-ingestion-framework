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

No cloud resource has been created. The Azure configuration and the Snowflake
configuration are both written and both graded, and neither has ever been applied, because
the subscription and the account they would deploy into have no trust set up for this
repository. The Power BI report is a semantic model and a report definition on disk and no
service has opened either. Nothing here is a claim that any of them runs.

That paragraph said the Snowflake half was not written until 2026-12-07. It was committed on
2026-12-02 and the sentence stayed wrong for three days after that. Every number in this
document is gated against a measurement and no gate reads a claim, which is the one kind of
error this repository had no defence against.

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

  BLS average prices ──► ingest/market.py ──► price per invoice unit, basis per series
                                 │             per_invoice_unit is 12 for eggs
                                 ▼
  recipe seed ──► ingest/cost.py ──► usage variance, price variance, residual
   standard costs      │      dbt/models/marts is the same arithmetic in SQL
                       ▼
                  cost.waste, cost.basis_suspects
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
  pounds_to_ounces        16.0      84      38  0.4524                  16.0
```

A supplier moving from pounds to kilograms reports a smaller number for the same goods, so
every row lands further inside a bound it already passed. The range check sees nothing. The
same switch in the loud direction is caught on 38 of 84 rows, and even that is only the
rows whose original quantity was above 125 pounds.

The loud arm read 46 until 2026-12-06 and the 8 rows it lost were the egg lines. Eggs are
bought by the each and the contract declared one unit for the whole column, so an egg count
was being graded against a range written for pounds of flour. The column now declares a
range per permitted unit and those 8 rows stopped being a catch. Nothing about the finding
changed and the number it rests on was wrong in the direction that flattered it.

The control total moves by the factor in both directions. That is the whole argument for
reconciling a control total against the source system on every load rather than trusting a
per row check, and it is why `load_audit` carries one.

## What the contract rules grade

Thirteen rules over the contract document. Six of them fire on an absence rather than on
a wrong value, which is the case a schema validator cannot reach. A numeric column with no
declared unit is well formed YAML and it is the defect this project exists to catch.

Each rule records how many independent collections it reads, and a rule reading two
carries two planted defects, one per collection. One edit that empties one collection and
fills another gets refused for two reasons at once and grades neither of them.

```
contracts 9 columns 64 findings 0
rules 13 of which 8 read two collections, 13 fully covered
planted defects 143 of 189 pairs, 143 refused, 143 with the expected detail
generated rows sales 210 invoices 84 counts 60 recipe 6
```

46 of the 189 pairs could not be planted, and the share went up on purpose. Three of the thirteen rules grade declarations most contracts do not
make: a unit column, an identity, a baseline band. A contract that declares none of them
has nothing for those defects to edit, so the row stays in the output carrying its reason.
A skipped defect reads exactly like a killed one and that is the only reason the count is
published rather than the refusal rate.

`usda_market_reports` is still the contract that declares no measured quantity, so the
unit and range defects have nothing to edit in it either. The three sources added on
2026-12-06 added fifty three plantable pairs between them without adding a rule.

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

Every row in every window carries a distinct report title. The feed returns the latest
publish of each report inside the window rather than every publish event.

**Do not read anything into the size of a window.** That table is the capture committed
on 2026-11-26 and the counts in it are a property of the hour it was taken. The same
five windows were read again on 2026-12-05 and the second reading is committed beside
the first, in `measurements/usda-windows-2026-12-05.json`.

```
window          2026-11-26   2026-12-05
current_date            1            2
1                     242           15
2                     292          354
7                     660          804
30                    957          961
```

The one day window answered 242 and then 15. The seven day window went from 660 to 804
while the thirty day window barely moved. On the second reading the one day window is
smaller than the two day window by a factor of twenty three. An earlier version of this
file argued from the ratio between two of these numbers and that argument was
worthless.

What survives both readings is the structural claim. These are two different endpoints
answering two different questions, the feed is a snapshot keyed by report rather than a
log of publishes, and a count falling between two readings is the clearest evidence of
that available. A client keeps the windows distinct and reads no magnitude off any of
them. The 2026-12-05 reading was taken with `--windows-only`, so the committed capture and
every figure this document derives from it are untouched.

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
azure configuration 7 files 65 blocks 3 activities, 0 findings
azure rules 14 of which 5 read two collections, 14 fully covered
azure defects 22 planted 22 refused 22 naming the reason, 1 trip a second rule
```

The block count includes `snowflake.tf`, because both rule modules glob the same
configuration directory. It moved from 59 to 65 when the three landing tables were added
and no azurerm rule has a finding on any of them.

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

## Food cost, split into a usage half and a price half

Theoretical cost against actual, waste, and supplier price variance against market
prices. `dbt/` is the deployable half and `ingest/cost.py` is the same arithmetic in
Python, which is the half the checks grade.

A single number saying food cost came in over theoretical tells a kitchen nothing,
because two different things produce it. They used more than the recipe says, or they
paid more than the standard cost says. Those have different owners.

```
usage variance = (actual quantity used - theoretical quantity) * standard unit cost
price variance = (actual unit price - reference unit price) * actual quantity
```

Actual usage is the inventory identity and not the purchase total. Opening plus
purchases minus closing. Buying a pallet in week one does not mean it was eaten in
week one.

The two halves reconcile to the total variance only when the standard cost and the
market reference are the same number. They are not, so the residual is kept as a
column rather than folded into one of the halves. It is the standard cost drifting
away from the market, which is a third thing with an owner of its own.

```
market series 6 rows 60 months 10 newest 2026-10, bases needing conversion 1
standard costs within two percent of market 4 of 6
  item         standard  reference  share apart
  BF-GRND-81       6.75      6.755      0.00074
  CH-BRST-BL        4.1      4.099     0.000244
  EG-LRGE-15       0.19   0.193333      0.01724
  FL-APUR-50       0.54      0.536     0.007463
  PO-RUSS-50       0.78      2.084      0.62572
  TO-ROMA-25       1.32       0.99     0.333333
cost variance arms
  arm                        suspects  unpriced  egg gap   theoretical     actual    usage var    price var  unaccounted
  committed                         2         0 -0.002084      14953.89   27239.05     10960.04      -704.81      2029.93
  basis_conversion_dropped          3         0 -0.91684      14953.89   27239.05     10960.04     -4705.49      6030.61
  one_inventory_count               2         0 -0.002084      14953.89   26579.39     10341.41      -704.81       1988.9
  menu_item_with_no_recipe          2         1 -0.002084      13080.99   27239.05     12832.94      -704.81      2029.93
  items below theoretical usage 1, unaccounted share of total 0.165234
```

### The price half is not worth what it looks like

Four of the six standard costs sit within two percent of the published market price.
The generator draws each invoice line at 0.9 to 1.15 of the standard cost, so for
those four items the price variance is measuring that multiplier and nothing else. All
four measured gaps fall inside the band. A reader who takes the figure as a
procurement result has been misled by arithmetic that is correct.

The two items that disagree are the ones where the real world disagrees. White
potatoes retail against russet wholesale, and field tomatoes retail against roma. The
basis check flags both and neither is a basis error, so every finding it returns on
the committed data is a false positive.

Its one true positive only shows up in the control arm. Eggs are published per dozen
and invoiced per each, and dropping that one division moves the egg price gap from
minus 0.2 percent to minus 91.7 percent on an item priced correctly. Nothing else in
this repository sees it, because both numbers are valid dollar amounts inside the
declared range. That is why the basis lives in `ingest/market.py` as a field with a
reason attached rather than being assumed to be one.

### What the market reference is

The USDA Market News row endpoint carries the prices and refuses an unauthenticated
caller. Probed again on 2026-12-05 and it still answers 403. No scheduled build here
handles a credential, so that endpoint is out permanently.

The reference is the BLS average price series under `publicAPI/v1`, which needs no key
and publishes a dollar price per unit per month for each of the six items. It is
monthly, so there is no daily market price for anything and a daily food cost report
compares against the most recently published month. The lag is a property of the
source. It is also a retail average across US cities, and a distributor's wholesale
cost is a different number.

## The dbt project, and what parse turned out not to grade

```
python3 -m pytest -q                              the rules below, no dbt needed
dbt parse --profiles-dir . --target duckdb        exit 0
dbt parse --profiles-dir . --target snowflake     exit 0
dbt/fixtures/undeclared_source: dbt parse         exit 2, source 'raw.supplier_invoces'
                                                  which was not found
```

`dbt parse` resolved every relation against the Snowflake adapter with no credentials
and exited zero. Every schema it resolved into was a schema no Terraform resource
created, and four of the source column names did not exist on the table the
configuration declares. Parse grades a project against itself. The warehouse is in
another tool and parse never connects to it.

So `ingest/dbt_rules.py` reads both sides. Four of its eleven rules are the
reconciliation and each of those gets a planted defect on the dbt side and a second
one on the Terraform side, because breaking the model and breaking the warehouse are
different failures.

```
dbt models 11 seeds 2 source tables 4 source columns 25 model schemas 3
dbt rules 11 of which 4 reconcile against the warehouse, 11 fully covered, 0 findings
dbt defects 15 of which 15 planted 15 refused 15 naming the reason, 0 trip a second rule
```

On its first run against a project that parsed clean it returned eleven findings.
Three model schemas nothing created. Three source tables nothing declared. Four column
names that were not on the table. And a database name in the profile that was not the
database the configuration builds. The landing table carried a comment saying its shape
follows `contracts/supplier_invoices.yaml` and four of its columns were not in that
contract at all.

The rule module had a defect of its own on that run too. It keyed the schema files by
file name, and both `models/marts/schema.yml` and `models/staging/schema.yml` are
called `schema.yml`. One overwrote the other and seven described models came back as
undescribed. A rule refusing a project that was correct is how the last one of these
was found too.

## Drift quarantine, and the one arm nothing catches

The range check in this repository was measured on 2026-11-26 and it caught 0 of 84 rows
when a supplier switched from pounds to kilograms. A smaller number lands further inside
a range it already passed. The three checks added on 2026-12-06 work on the batch instead
of the row, and a route decides what to do about each finding.

Every arm below moves the quantity column by the factor a real switch moves it by and
leaves the contract alone, so the bound stays where the review put it. What differs is how
much else the supplier's extract changed with it, and that is what decides which check can
see it. The baseline is built from the first half of the corpus and every arm is graded
over the second half, so the trailing median comes from loads that were accepted.

```
drift baseline from 42 rows over 6 groups, arms graded over 42 rows
drift arms
  arm                         rows  range  unperm  change  ident   base  landed   quar   held
  no_drift                      42      0       0       0      0      0      42      0  false
  eggs_switch_to_pounds         42      0       0       1      0      0       0     42   true
  declared_kg                   42      0       1       6      0      6       0     42   true
  silent_kg_consistent          42      0       0       0      0      6       0     42   true
  silent_kg_partial             42      0       0       0      1      0       0     42   true
  ounces_second_half            42     18       0       0      1      0       0     42   true
  silent_kg_cold_start          42      0       0       0      0      0      42      0  false
  cold_chain_as_generated      240      0       0       0      0      0     240      0  false
  cold_chain_truck_relabels    240      0       0       1      0      0       0    240   true
  drifted arms 7, caught by nothing 1, clean arms 2 of which 2 landed every row
```

Read the columns rather than the totals.

- **`silent_kg_consistent` is the case the old README said nothing could see.** The
  supplier bills the same money for the same goods, so the quantity falls by 2.2 and the
  unit price rises by 2.2 and the extended cost does not move. The range sees nothing. The
  unit field still says lb, so the unit check sees nothing. The product still reconciles,
  so the identity sees nothing. The trailing median on the unit price moves by the factor
  and catches all six groups.
- **`silent_kg_partial` is caught by the identity and not by the baseline.** Only the
  quantity field moved, so the money stops reconciling against the product. The price is
  untouched, which is exactly why the price baseline is quiet.
- **`silent_kg_cold_start` is the same batch as `silent_kg_consistent` against a source
  with no history, and nothing catches it.** 42 rows land. This is not a gap somebody
  forgot. A distributional check needs loads it already accepted, and the first load of a
  new source is both the moment there is no history and the moment a wrong unit is most
  likely. The check reports `unbaselined_group` rather than passing silently, and that
  advisory does not hold the load, because holding every first load of every source would
  mean no source onboards.
- **`ounces_second_half` is the loud direction and the range still only gets 18 of 42.** Only
  the rows whose original quantity was above the bound divided by 16.

### The level check works on the price and not on the quantity

The band on the unit price is 0.7 to 1.4 and it is a measurement rather than a judgement.
Over 60 seeds and 360 per item comparisons, the clean median ratio for the unit price ran
from 0.8606 to 1.1855, so the band has margin on both sides and still excludes 0.4536 and
2.2046. Zero of 360 clean ratios fall outside it.

The same measurement is why there is no band on the quantity. The clean median ratio for
delivered quantity ran from 0.1957 to 5.0299 over the same 360 comparisons, which straddles
both unit factors. A band wide enough to avoid firing on an ordinary delivery cannot exclude
a unit switch. So the check that reaches a quantity unit change does it indirectly, through
the price that change implies, and a supplier who changed the unit without changing the
money per unit would be invisible to it.

### Routing, and why a batch level finding cannot be quarantined row by row

```
quarantine policy 10 kinds of which 5 hold the batch, 2 advisory, an unlisted kind holds the batch true
invoice quantity total spans families count, weight, cross family true
cold chain 240 rows of which 96 report celsius, temperature additive false
```

A per row finding is answered by setting that row aside. A missing field or a wrong type or
a value outside its range or a repeated key: each is a property of one row. The rest of the
batch is fine, the good rows land and the watermark advances. A load that refuses in full
over one bad row turns a supplier's typo into an outage.

A batch level finding cannot be answered that way. A supplier that changed the unit of a
column changed it for every row, so quarantining 42 of 42 is a refusal carrying more
bookkeeping than a refusal, and the audit row then reads as a partial success with some
losses. Those findings hold the load. Nothing lands, the watermark stays put, and the rows
sit in quarantine under one reason naming the batch.

A finding kind the policy has never heard of holds the batch. The other default is to land
rows nothing graded, and that is how a check added next week ships and grades nothing.

### The route had no caller for a day, and what that cost

The checks above and the module that routes them both shipped on 2026-12-06 and nothing in
the load path imported either. The quarantine and baseline tables were reachable from the
measurement and from the checks and from nothing else. `ingest/stage_load.py` graded a
batch, wrote an audit row saying break, and landed every row anyway.

`load_stage_copy` keeps that behaviour behind `route=False`, because the comparison is the
result worth publishing. Two loads of one corpus, the first half then the second half with
the quantity divided by 2.2046 and the price multiplied by it so the money still
reconciles:

| | audit says | rows landed | in quarantine | watermark |
| --- | --- | --- | --- | --- |
| the old path, both loads | pass then pass | 42 then 42 | 0 | advanced past both |
| the wired route, both loads | pass then hold | 42 then 0 | 42 | held at the first load |

The old path reports a clean load on a batch whose unit changed. Not because the check was
wrong but because nothing ever wrote a baseline, so the check that catches a silent unit
switch had nothing to compare against and could not fire at all. A check with no caller is
not a weak check. It is not a check.

Three decisions make up `land_batch` and each one is a way the obvious version is wrong.

**The watermark comes from the rows that landed and never from the batch.** Taking the
maximum over every row advances past a row that was set aside, so a quarantined newest row
is skipped for good and a reviewer releasing it has nothing to replay against. The cost of
the correct version is that a batch whose newest row is bad re-reads a window it has
already partly loaded, and the duplicate key check catches that on the next poll.

**The baseline comes from the landed rows too.** A row the route refused did not land, so
letting its value into the trailing median moves the baseline toward the thing the check
just rejected. A held batch writes no baseline at all. Without that guard the next load
agrees with the drift and reports clean, which is the specific way this kind of check
destroys itself.

**A release is a decision to re-examine and not a decision to accept.** `release_quarantined`
marked a reviewer's decision and landed nothing, so the only way out of quarantine was an
insert nobody wrote. `reland_released` replays those rows through the same route that
refused them, so a reviewer who releases a row that is still wrong gets it quarantined
again under the current reason.

Wiring it found a defect in the identity check. The share that separates a bad row from a
changed source was 0.1 with no floor under it, and a share only means anything once the
batch is big enough that one bad row sits below the threshold. At ten rows it is not. So a
reviewer releasing ten rows with one still wrong had all nine good ones refused with it.
The floor is now derived from the share rather than chosen, which is eleven rows at a
tenth, and moving the share moves the floor.

## The band on the price, re-derived

The band is 0.7 to 1.4 and it sits on the unit price rather than on the quantity that
actually moves. For one day the measurement behind that choice existed only as five numbers
in this document and in the contract's own comments.

```
band calibration 60 seeds, 7 day halves, band 0.7 to 1.4 on unit_price
  column           comparisons      min      p05   median      p95      max  outside
  quantity                360   0.1957   0.4933   1.0033   2.1693   5.0299      163
  unit_price              360   0.8606   0.9101   1.0004   1.1049   1.1855        0
  unit confusion factors 0.4536 and 2.2046, band available for unit_price, unavailable for quantity
```

The last column is the one that settles it. A band of 0.7 to 1.4 on the quantity would fire
on 163 of 360 clean comparisons, and it would still fail to exclude either factor a weight
confusion produces. On the price it fires on none of the 360 and excludes both with margin.

Reproducing those five figures took four attempts. The numbers were right and two choices
behind them were in nothing but a shell history: the seeds start at 23, which is the
generator's own default rather than zero, and the percentile index is the share times the
count rather than times the count less one. Starting at zero gives a minimum of 0.8652
against the published 0.8606. The other convention gives a p05 of 0.9086 against 0.9101.
Both are now named in `scripts/measure.py` and both are asserted.

## What onboarding a source actually cost

The headline claim of this framework is that adding a source is configuration. Three
sources were added on 2026-12-06 to find out whether that is true.

```
onboarding 3 sources, 2 configuration only, 1 needed a module change
  source                 yaml  cols  modules  refused before
  waste_log                37     6        0               0
  vendor_credits           49     9        0               0
  cold_chain_readings      50     6        1               3
```

Two of the three were one YAML file each and nothing else. `waste_log` reuses the SFTP
connector the point of sale export already uses. `vendor_credits` reuses the blob connector
and adds an identity over three of its own columns, which is a declaration and not code.

`cold_chain_readings` was not configuration. The refused column counts what the contract
rules said about that file against the unit table as it stood the day before, and the first
of the three is the one that matters:

```
column temperature declares unit degF which is not a known unit
```

Every unit in `ingest/units.py` converted by multiplying, and Celsius does not. A table
holding a single factor per unit has no way to express an offset, and the naive entry for
Celsius is a plausible looking number that is wrong by 32 at every reading. Nothing in this
repository would have refused it. An entry now carries a scale and an offset, and a factor
of 1.0 with an offset of 0.0 means a unit somebody checked rather than one nobody looked at.

The onboarding cost that is not in the table is the drift coverage. After the module change
the cold chain source still has no working level check. There is no control total, because
summing n converted readings adds n offsets and the result is not a temperature.
`units.sum_to_canonical` refuses rather than returning that number. There is no baseline
band either, because a ratio against a trailing median is a property of the scale and not of
the quantity: 38 degF and 3.3 degC are the same reading and divide differently. So the only
level check on that column is its range, and the 2026-11-26 measurement says a range cannot
see a unit change in the shrinking direction. What does work is the per truck unit check,
which caught `cold_chain_truck_relabels` on all 240 rows.

A review of all nine contracts takes between 44.6 and 47.3 milliseconds over twelve repeats
on this machine, which is the Linux VM on the build host running Python 3.10.12. That number
is in the script's stdout and not in the manifest. A millisecond does not re-derive on
another machine and a committed figure has to.

## The report, which is the only tool here with no validator

Three pages of Power BI, as a semantic model in TMDL and a report definition in JSON. No
service has opened either, which is the position every other tool in this repository is in.
What makes the report different is what happens when it is wrong.

```
report model 4 tables 14 measures 2 relationships, 3 pages 10 visuals 21 field bindings
report rules 9 with 13 defects planted, 13 refused, 13 naming the reason, 0 findings on the real report
  warehouse tables the model may import 5, figures mapped from the python half 6
```

Terraform has `validate` and dbt has `parse`. Both turned out weaker than they look and at
least they refuse something. A Power BI visual bound to a field the model does not define
renders a blank card in the same font as a real one, so a page can lose a number and look
finished. A measure that answers a question about a share by averaging a per row ratio is
not an error in any sense the tool has: it returns a real number in a plausible range and
the card renders it with a percent sign.

That second one is the rule worth having and it is the reason the module exists.
`price_gap_share` is a per row ratio in the variance mart. `AVERAGE` over it weights a
sixty cent bag of flour the same as a four hundred dollar beef line, and the answer is not
a share of anything. The measure is two sums divided instead.

Two of the nine rules reconcile against something outside the report. Every table has to be
a mart dbt builds or a table the warehouse configuration creates, and every column has to
be one its mart actually selects. The first run of that rule caught a real defect: the
model's share measure divided by `purchase_cost`, and `fct_food_cost_variance` computed that
column in a common table expression and never put it in the select list.

The allowlist of warehouse tables is read from the Terraform and the DDL rather than
written down. The hand written version named `quarantine`, which the route writes to in the
local control model and which no resource and no DDL file creates in the warehouse, so the
allowlist permitted a model importing a table that is not there. A regular expression over
every `name` attribute was the second attempt and it returned forty seven names, because
every column inside a table resource carries one too.

The variance measures are checked against `ingest/cost.py` rather than against a list.
`cost.totals` is the authority and the mapping from its keys to measure names is read at
run time, so a money figure added to the Python half with no measure behind it is a finding
rather than something that quietly stops being checked.

## What each connector costs to run

Onboarding a source is configuration. Running it is not, and that is the honest limit on
the headline.

```
connector cost 3 workflows of which 3 bill per item, rates verified false
  workflow                   trigger                   idle  runs/mo   fixed  per item   at 1   at 10   at 50
  mailbox_supplier_invoices  ApiConnectionNotification  false     none       5         1   none    none    none
  oauth_vendor_orders        Recurrence                 true   121.67       7         5   1582    7057   31390
  sftp_pos_sales             Recurrence                 true    182.5       3         4   1460    8030   37230
  oauth_vendor_orders against sftp_pos_sales, cheaper at one item sftp_pos_sales, equal at 2, order reverses at 3
```

A consumption workflow bills per action execution and an action inside a loop executes once
per item. All three of these have a loop, so not one of them has a cost that is a property
of its configuration. A cost per source stated as a single number hides that entirely.

The SFTP source is the cheaper of the two scheduled ones at a single file in the drop
folder. They cost exactly the same at two files. From three on, the SFTP source is the more
expensive, and it keeps getting worse because its loop body carries three connector calls
against the OAuth loop's zero. The item counts on the two sides are not the same unit
either. One iterates files in a folder and the other pages an API cursor, and the figures
print beside each other because the comparison is useful and not because anybody
established an equivalence.

The mailbox source has no runs per month at all. Its trigger is a webhook, so an idle day
costs nothing, and nothing in this repository knows how many invoices arrive by email. The
two scheduled sources pay 182 and 121 trigger executions a month before a single row has
arrived, because a polling trigger bills on a fire that finds nothing.

**The executions re-derive and the dollars do not.** Every count above comes out of the
workflow definitions. The price per execution is an Azure published list price, there is no
subscription here to measure one against, and `rates_verified` is false in the manifest and
stays false until a run reads the pricing page. A currency figure derived from these carries
that flag with it rather than a comment, so a caller cannot print the number without
reading past the caveat.

## Teardown, which is mostly about what stays

```
teardown 43 resources of which 15 hold data, 0 protected by a lifecycle block, 2 rest on somebody's consent
  created by sql only nothing, local control model only BASELINES, QUARANTINE, deliberately local SOURCES, WATERMARKS
```

There is no subscription to destroy from here, so this is read rather than run. The useful
half of a teardown turns out to be the part that does not go.

Fifteen resources hold data or the record of it and none carries `prevent_destroy`. That is
deliberate rather than an oversight: a portfolio repository should come down in one command.
The thing worth knowing is that the command takes `LOAD_AUDIT` with it, and a landing table
costs a reload while the audit costs the answer to what was loaded and whether it
reconciled. Those are different losses and a count of data bearing resources treats them
alike, so the audit gets a finding of its own.

Two resources work because a person clicked through a consent screen. Destroy removes the
object and nothing anywhere records that the authorisation existed, so the next apply
produces a workflow that looks deployed and fails at its first call.

`BASELINES` and `QUARANTINE` exist in the sqlite control model and in no warehouse
configuration. The route writes to both. So everything in the routing section above is the
behaviour of the local model, and a deployed copy of this framework would have the checks
and nowhere to put what they set aside. `SOURCES` and `WATERMARKS` are also local and that
is a decision rather than a gap, which `infra/snowflake/control.sql` states in a line the
teardown module reads, so a table added to the control model with no entry there shows up
as the gap it is.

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

700 checks, none skipped.

```
python3 -m pytest -q
```

The counts and digests above were derived on 2026-12-07 by `scripts/measure.py`. The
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
- The range check still cannot see a unit change in the shrinking direction. The
  distributional check that can is written now and it works on the unit price rather than
  on the quantity, because the clean ratio for delivered quantity straddles both unit
  factors. A supplier changing the unit without changing the money per unit is invisible to
  every check here.
- The baseline check has nothing to say about the first load of a source. Measured rather
  than described: `silent_kg_cold_start` lands 42 of 42 rows. The advisory naming the
  missing baseline does not hold the load, on the grounds that holding every first load
  would mean no source onboards, and that is a judgement rather than a measurement.
- The band of 0.7 to 1.4 was measured against this repository's generator, where the unit
  price is drawn from a fixed interval around a base cost. A real supplier's pricing moves
  for reasons a seeded uniform draw does not have, so the zero false positives over 360
  comparisons is a property of the corpus. A year of real invoices is the thing that would
  settle it.
- The quarantine and the baselines exist in the sqlite control model and in no warehouse
  configuration. The route writes to both. So the routing section above describes the
  behaviour of the local model, and a deployed copy of this framework would have the checks
  and nowhere to put what they set aside. This is the largest gap between what this
  document describes and what the Terraform would build.
- A released row that lands again is landed by `reland_released` and nothing schedules it.
  There is a path out of quarantine now and a person or a cron has to take it, and nothing
  in this repository is that person.
- The watermark is only as precise as the column. Every invoice in a day carries one
  timestamp here, so a sibling row landing at the same stamp carries the watermark past a
  quarantined row anyway, and the replay is then the only way that row gets back in. A
  strictly increasing key per row would fix it and no source in this project has one.
- `route=False` is still reachable on `load_stage_copy` and it lands every row whatever the
  checks found. It is kept because the comparison in the routing section needs both arms
  computed the same way, and a caller that passes it gets the unrouted behaviour with no
  warning.
- The invoice quantity control total adds pounds of flour to counts of eggs. The column
  permits both units because the distributor sells both ways, and the total has summed them
  since the first audited load because nothing read the unit the row carries. `cross_family`
  on the total now says so. The number still reconciles against itself, so no published figure moved and
  every arm that used it kept working, which is the 2026-12-01 finding about one computation
  wearing two hats arriving one level down. Splitting the total per family changes the audit
  table and four days of committed measurement rest on it, so it is reported and not fixed.
- The cold chain source has no working level check at all. No control total, because a
  family carrying an offset has no total. No baseline band, because a ratio over that family
  is a property of the scale. Only a range, which is blind in the shrinking direction. The
  per truck unit check is the only thing defending that column.
- The temperature conversion factors were read from the definition of the Celsius scale and
  are pinned by value in the tests, which catches an edit and proves nothing about the
  reading, because the test number and the module number came from the same place.
- The source store is sqlite standing in for SQL Server. The window query, the strict
  inequality and the control totals are the same shape, and nothing about the driver or the
  network is exercised.
- The reconciliation tolerance is 0.005 and it is not doing any work. The source sum and the
  loader sum agreed to the float on this corpus, which is a property of 84 values carrying
  two decimal places rather than a guarantee.
- A row lost to the watermark boundary is only measured at the newest stamp. A row sharing
  a stamp in the middle of a window has the same exposure and no arm reaches it.
- The USDA catalogue carries no prices and the USDA row endpoint needs a key this build
  does not hold. The price comparison is against the BLS average price series instead.
  That source is keyless and it is monthly rather than daily. It is also a retail
  average rather than a wholesale cost. Two of the six items are a different product on
  each side and the comparison says so rather than reporting a variance.
- The price variance is measuring the generator on four of six items, because their
  standard costs already sit on the published market price. Measured above rather than
  argued. A corpus whose base prices did not come from a retail average is the thing
  that would settle it.
- The basis check cannot tell a basis error from two different products. Every finding
  it returns on the committed data is the second kind, and its threshold of 0.25 is a
  judgement rather than a measured bound.
- Nothing lands the BLS rows into the warehouse. `scripts/probe_market.py` writes a
  capture and the dbt project sources a `market_average_prices` table that no COPY
  statement fills. The Terraform declares it and that is as far as it goes.
- Everything in the cost model is at item grain across all stores. Sales carry a store
  and invoices do not, because the distributor bills the group, so there is no per store
  food cost here. An invoice carrying a delivery location is what would fix it and no
  source in this project has one.
- `dbt deps` cannot reach the package registry from the machine this is built on, so
  the two generic tests this project needed are written under `dbt/macros` instead of
  taken from `dbt_utils`. `packages.yml` declares nothing on purpose.
- No dbt model has ever been run. `dbt parse` resolves the graph and the relation names
  and executes no SQL, so every model here is graded by parse, by the text rules and by
  the Python twin in `ingest/cost.py`. Whether the SQL returns what the Python returns
  is not checked by anything, and a duckdb run against the generated rows is the cheap
  thing that would check it.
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
- The cost counting treats a loop inside a loop as a single loop. No workflow here has one,
  so the figures are right today, and the honest coefficient for a nested loop is a product
  where this computes a sum. A drop folder of ten files each holding ten pages would be
  counted at twenty executions rather than a hundred.
- Every currency figure in the cost section rests on an Azure published list price that no
  run here has verified. `rates_verified` is false in the manifest. The execution counts
  re-derive from the workflow definitions and the dollars are a multiplication a reader can
  redo with a rate they trust more.
- The share rule on the report reads a measure's name. A measure called `Price Gap Share` is
  required to divide two sums and a measure answering the same question under another name
  is missed. The alternative is a declared list of which measures are shares, which is a
  second place to forget.
- The Power BI model and report are files in a real format that no Power BI service has
  opened. The rules grade them against this repository's reading of the product, and a model
  satisfying all nine would still be refused by the service for something none of them knows
  about.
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

The checks and the route should have been built one at a time with the wiring attached. All
three drift checks and the routing module landed in one sitting on 2026-12-06 with nothing
calling them. The next day found three defects in that work. A baseline nothing ever wrote,
an identity share with no floor under it, and a release that could not land anything. Each
one is about an hour's fix and none of them is visible until something calls the code. A
mutation score over an unwired module measures how well the tests exercise it rather than
whether it runs.

Every number in this document is gated against a measurement and no gate reads a claim. The
second paragraph said the Snowflake configuration was not written for three days after it
was committed. A sentence is harder to grade than a number and that is not an argument for
leaving it ungraded, because the sentence is the part a reader believes first.

The quarantine should have gone into the warehouse configuration the day it went into the
control model. Two tables in the Terraform and two in the DDL is an hour's work, and
skipping it means the most interesting thing this framework does is the one thing a
deployed copy of it could not do.

The Power BI report should have come much earlier. It is the only artifact a person
outside the team ever opens and it has the weakest grading of anything here, and finding
that out at the end meant the rules and the model they grade were written by the same hand
on the same afternoon.
