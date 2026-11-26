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

No cloud resource has been created. The Azure and Snowflake halves of this project are not
written yet, so nothing here is a claim about either.

## Architecture as it stands

```
contracts/*.yaml ──► scripts/onboard.py ──► control table
                            │                 sources       declarative, from the YAML
                            │                 watermarks    operational, never reset
                            │                 load_audit    one row per load
                            ▼
  source rows ──► ingest/checks.py ──► verdict ──► control.record_load
                            │
                            └── ingest/units.py converts a range into canonical units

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

## Checks

171 checks, none skipped.

```
python3 -m pytest -q
```

`scripts/measure.py` derives every figure above and writes `measurements/latest.json`.
`tests/test_measure.py` runs that script into a temporary path and compares its arithmetic
against a grading the checks do themselves, so an edit to the script fails a check rather
than republishing a number.

## Known limitations

- Nothing is deployed. There is no Data Factory pipeline, no Logic App, no Snowflake stage
  and no Terraform. The connector names in the contracts are a vocabulary this framework
  understands and not a resource that exists.
- The range check cannot see a unit change in the shrinking direction. A distributional
  check against a trailing baseline is the mechanism that could, and it is not written.
- Quarantine is not built. A breaking load is audited and refuses to advance its watermark,
  and the rows are not routed anywhere yet.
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
