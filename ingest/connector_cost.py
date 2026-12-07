"""What each connector costs per month, counted from the workflow and not estimated.

The framework's headline is that onboarding a source is configuration. That claim has
been measured in modules changed, which was zero for two sources and one for the third.
This measures the other half of it, which is what a source costs to run once it is on,
and the answer is less flattering than the module count.

Two kinds of figure and they are kept apart the way scripts/onboard_cost.py keeps counts
apart from wall times.

**Billable action executions per month re-derive anywhere.** They come out of the
workflow definitions under infra/workflows and the trigger recurrence declared in each
one. Nothing about them depends on this machine, on a clock, or on a price.

**A price per execution does not re-derive and no run here has measured one.** Azure
publishes list prices per meter and this repository has no Azure subscription, so the
rates below are declared with the meter name, where the figure came from, and a flag
saying nobody verified it against the pricing page. Every currency figure this module
returns carries that flag with it. A dollar number without it would be an estimate
written like a measurement, which is the thing this program exists to avoid.

So the figure the README publishes is executions per month. The dollars are a
multiplication a reader can do with a rate they trust more.

The finding is in the shape rather than in any one number. A consumption workflow bills
per action execution, and an action inside a loop executes once per item. All three of
these sources have a loop, so all three have a cost that is a function of how much data
arrives rather than of how the source is configured, and the per item coefficient is the
number that decides which source is expensive. A cost per source stated as one number
hides that completely.

This paragraph said two of three until the count was run. The mailbox workflow's loop is
nested inside a Switch case and reading the file by eye missed it, which is the same
mistake the nested action reader below exists to stop a machine making. The framework's
headline is that onboarding a source is configuration, and the honest version is that
onboarding is configuration and running is not.
"""

import json

# Action types Logic Apps Consumption bills at the built in rate rather than as a
# connector call. Variables, control flow and data operations run inside the engine and
# never leave it.
BUILT_IN_TYPES = (
    "InitializeVariable",
    "SetVariable",
    "IncrementVariable",
    "AppendToArrayVariable",
    "AppendToStringVariable",
    "Compose",
    "ParseJson",
    "Query",
    "Select",
    "Table",
    "Http",
    "Response",
    "Scope",
    "Switch",
    "If",
    "Foreach",
    "Until",
    "Terminate",
    "Wait",
)

# Types that execute once per item of the collection they are given, so every action
# inside them bills per item too. This is the whole finding.
LOOP_TYPES = ("Foreach", "Until")

# Triggers that cost a trigger execution on every fire whether or not they find
# anything. A recurrence fires on its schedule regardless. A notification trigger is a
# webhook and the service calls it only when there is something, so an idle day is free.
#
# This is the asymmetry that makes the mailbox source the cheapest of the three despite
# having the least configuration behind it, and it is a property of the connector rather
# than of anything in this repository.
POLLING_TRIGGER_TYPES = ("Recurrence", "ApiConnection")
WEBHOOK_TRIGGER_TYPES = ("ApiConnectionNotification", "HttpWebhook", "Request")

HOURS_PER_MONTH = 730

# How far the crossover walk goes before giving up. Both curves are linear in the item
# count, so a reversal that has not happened by here will not happen later, and a drop
# folder holding this many files in one four hour window is already past anything these
# three sources see. The first value was ten thousand and it cost forty seconds of the
# test suite for an answer that is always under ten.
ITEM_LIMIT = 500


# Declared rates, not measured. Each entry names the meter, the figure, where the figure
# came from, and whether any run has checked it. verified stays False until a run reads
# the pricing page, and every currency figure derived from these carries that flag.
#
# The reason the structure is this heavy for three numbers is the 2026-12-05 note about
# the BLS series: a lookup returning a bare default is the whole defect. A rate with no
# basis attached reads exactly like a rate somebody checked.
RATES = {
    "built_in_action": {
        "usd_per_execution": 0.000025,
        "meter": "Logic Apps Consumption, built in action execution",
        "basis": "Azure published list price, consumption plan, no region discount",
        "verified": False,
    },
    "standard_connector": {
        "usd_per_execution": 0.000125,
        "meter": "Logic Apps Consumption, standard connector execution",
        "basis": "Azure published list price, consumption plan, no region discount",
        "verified": False,
    },
    "trigger": {
        "usd_per_execution": 0.000025,
        "meter": "Logic Apps Consumption, trigger execution including skipped polls",
        "basis": "Azure published list price, consumption plan, no region discount",
        "verified": False,
    },
}


def load_workflow(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _nested_actions(action):
    """Every action block nested inside one action, whatever shape holds it.

    An If carries actions and else.actions. A Switch carries a cases mapping and a
    default. A Foreach and an Until carry actions directly. Missing one of these shapes
    undercounts a workflow silently, which is why they are listed rather than reached for
    with a single key.
    """
    out = {}
    out.update(action.get("actions") or {})
    out.update((action.get("else") or {}).get("actions") or {})
    for case in (action.get("cases") or {}).values():
        out.update(case.get("actions") or {})
    out.update((action.get("default") or {}).get("actions") or {})
    return out


def _rate_key(action):
    kind = action.get("type")
    if kind in BUILT_IN_TYPES:
        return "built_in_action"
    return "standard_connector"


def count_actions(actions, inside_loop=False):
    """Billable executions per run, split into a fixed part and a per item part.

    The split is the point. An action outside every loop executes once a run. An action
    inside a loop executes once per item, so its contribution is a coefficient and not a
    count, and adding the two together gives a number that is only correct for one item.

    A loop nested inside a loop would multiply its coefficients and this does not handle
    that. No workflow here has one and the limitation is named rather than guessed at,
    because a framework that quietly treated a nested loop as a single loop would
    understate its worst source.
    """
    fixed = {"built_in_action": 0, "standard_connector": 0}
    per_item = {"built_in_action": 0, "standard_connector": 0}
    for action in actions.values():
        bucket = per_item if inside_loop else fixed
        bucket[_rate_key(action)] += 1
        nested = _nested_actions(action)
        if not nested:
            continue
        deeper_in_loop = inside_loop or action.get("type") in LOOP_TYPES
        deeper = count_actions(nested, deeper_in_loop)
        for key in fixed:
            if deeper_in_loop:
                per_item[key] += deeper["fixed"][key] + deeper["per_item"][key]
            else:
                fixed[key] += deeper["fixed"][key]
                per_item[key] += deeper["per_item"][key]
    return {"fixed": fixed, "per_item": per_item}


def runs_per_month(definition):
    """Trigger fires a month, or None when the schedule does not decide it.

    A recurrence fires on its interval and that is arithmetic. A webhook fires when
    something arrives, and there is no honest number for that, so it returns None rather
    than a guess. The caller publishes the None.
    """
    triggers = definition.get("triggers") or {}
    for trigger in triggers.values():
        kind = trigger.get("type")
        if kind in WEBHOOK_TRIGGER_TYPES:
            return None
        recurrence = trigger.get("recurrence") or {}
        frequency = recurrence.get("frequency")
        interval = recurrence.get("interval") or 1
        if frequency == "Hour":
            return HOURS_PER_MONTH / interval
        if frequency == "Day":
            return (HOURS_PER_MONTH / 24) / interval
        if frequency == "Minute":
            return (HOURS_PER_MONTH * 60) / interval
    return None


def trigger_billing(definition):
    """Whether an idle fire costs anything, which decides a quiet source's bill.

    A polling trigger bills a trigger execution on every fire including the ones that
    find nothing. On a four hourly schedule that is 182 paid executions a month before
    any data has arrived.
    """
    triggers = definition.get("triggers") or {}
    for name, trigger in triggers.items():
        kind = trigger.get("type")
        if kind in WEBHOOK_TRIGGER_TYPES:
            return {"trigger": name, "type": kind, "bills_when_idle": False}
        return {"trigger": name, "type": kind, "bills_when_idle": True}
    return {"trigger": None, "type": None, "bills_when_idle": False}


def per_workflow(path, items_per_run=1):
    """Executions a month for one workflow at a stated item count.

    items_per_run is an input and never a measurement. Nothing in this repository knows
    how many files a supplier will drop, and a figure invented for it would make every
    number downstream an estimate.
    """
    raw = load_workflow(path)
    definition = raw.get("definition") or raw
    counted = count_actions(definition.get("actions") or {})
    runs = runs_per_month(definition)
    billing = trigger_billing(definition)

    per_run = {}
    for key in counted["fixed"]:
        per_run[key] = counted["fixed"][key] + counted["per_item"][key] * items_per_run

    monthly = None
    if runs is not None:
        # Rounded to whole executions. A month is 730 hours, so a four hourly schedule
        # gives 182.5 runs and the products come out fractional. A third of an action
        # execution is not a thing that happens, and publishing one implies a precision
        # the 730 hour convention does not have.
        monthly = {k: int(round(v * runs)) for k, v in per_run.items()}
        monthly["trigger"] = int(round(runs)) if billing["bills_when_idle"] else 0

    return {
        "workflow": path.stem,
        "trigger": billing,
        "runs_per_month": None if runs is None else round(runs, 2),
        "fixed_per_run": counted["fixed"],
        "per_item_per_run": counted["per_item"],
        "items_per_run": items_per_run,
        "executions_per_run": per_run,
        "executions_per_month": monthly,
        "has_a_loop": any(v for v in counted["per_item"].values()),
    }


def usd_per_month(executions):
    """A price for a month of executions, with the unverified flag travelling with it.

    The flag is in the return value rather than in a comment, because a caller that
    prints the number and drops the flag is the failure this guards against, and a
    caller cannot drop a key it has to read past.
    """
    if executions is None:
        return None
    total = 0.0
    for key, count in executions.items():
        rate = RATES.get(key)
        if rate is None:
            continue
        total += count * rate["usd_per_execution"]
    return {
        "usd": round(total, 4),
        "rates_verified": all(r["verified"] for r in RATES.values()),
        "basis": "declared list prices, not measured on this machine",
    }


def loop_unit(definition):
    """What each loop in a workflow iterates over, named from the definition.

    This exists because the first version of the crossover below compared the two
    looping workflows at equal item counts, and their items are not the same thing. One
    iterates the files in a drop folder and the other pages an API cursor. Ten is ten of
    different things, so the comparison needs both names printed beside it or it reads as
    an equivalence nobody established.
    """
    out = {}
    for name, action in (definition.get("actions") or {}).items():
        kind = action.get("type")
        if kind not in LOOP_TYPES:
            continue
        if kind == "Foreach":
            out[name] = {"kind": kind, "over": action.get("foreach")}
        else:
            out[name] = {"kind": kind, "over": action.get("expression")}
    return out


def crossover(a, b, limit=ITEM_LIMIT):
    """The item count where the cheaper of two workflows stops being the cheaper one.

    A genuine crossing and not the first point where one exceeds the other. The first
    draft returned the first item count where a was above b, which answered 1 for a pair
    whose order at one item was already a above b and which then flipped the other way
    at ten. That is not a crossover, it is a starting position, and publishing it as a
    crossover would have put a wrong number in the README.

    The order at one item is taken first, then the walk looks for the point where it
    reverses. None means they never reverse inside the limit, which includes the case of
    one workflow having no schedule at all.

    A tie is not a reversal and the second draft counted one as a reversal. These two
    workflows cost exactly the same at two items, so the walk answered two for a pair
    whose order does not actually change until three. Equal is equal.

    The item counts on the two sides are not the same unit. loop_unit above says what
    each one iterates over and the caller prints both, because a file is not a page.
    """
    left_at_one = _monthly_total(a, 1)
    right_at_one = _monthly_total(b, 1)
    if left_at_one is None or right_at_one is None:
        return None
    if left_at_one == right_at_one:
        return None
    a_started_above = left_at_one > right_at_one
    for items in range(2, limit + 1):
        left = _monthly_total(a, items)
        right = _monthly_total(b, items)
        if left == right:
            continue
        if (left > right) != a_started_above:
            return items
    return None


def _cheaper_at_one_item(a, b):
    """Which of two workflows costs less at a single item, or None when nobody knows.

    The first version coerced a missing total to zero, so a webhook workflow with no
    schedule came out cheaper than everything by arithmetic rather than by measurement.
    Nothing in this repository knows how often a webhook fires, and a comparison against
    an unknown is not a comparison. None says so.
    """
    left = _monthly_total(a, 1)
    right = _monthly_total(b, 1)
    if left is None or right is None:
        return None
    return a.stem if left < right else b.stem


def _tie(a, b, limit=ITEM_LIMIT):
    """Item counts at which two workflows cost exactly the same.

    Published because the pair that made the crossover wrong is a pair that is equal at
    one point, and a reader comparing two sources wants to know the number where the
    choice between them stops mattering.
    """
    out = []
    for items in range(1, limit + 1):
        left = _monthly_total(a, items)
        right = _monthly_total(b, items)
        if left is None or right is None:
            # Either side missing means one of the two has no schedule, so there is no
            # pair of curves to compare and the walk stops rather than reporting ties
            # against a number that does not exist.
            return []
        if left == right:
            out.append(items)
    return out


def _monthly_total(path, items):
    row = per_workflow(path, items)
    monthly = row["executions_per_month"]
    if monthly is None:
        return None
    return sum(monthly.values())


def section(workflow_dir, item_counts=(1, 10, 50)):
    """Every workflow at several item counts, plus the crossover between the two loops.

    Several item counts rather than one, because one would read as the cost and the
    whole finding is that there is no single number.
    """
    paths = sorted(workflow_dir.glob("*.json"))
    rows = []
    for path in paths:
        at = {}
        totals = {}
        for items in item_counts:
            row = per_workflow(path, items)
            at[str(items)] = row["executions_per_month"]
            # Summed here rather than while printing. The report used to add a column up
            # on its way to the screen, which put a figure in front of a reader that the
            # manifest did not hold, and tests/test_report.py exists because of it.
            totals[str(items)] = (
                None if row["executions_per_month"] is None
                else sum(row["executions_per_month"].values())
            )
        base = per_workflow(path, 1)
        rows.append(
            {
                "workflow": base["workflow"],
                "trigger_type": base["trigger"]["type"],
                "bills_when_idle": base["trigger"]["bills_when_idle"],
                "runs_per_month": base["runs_per_month"],
                "fixed_per_run": base["fixed_per_run"],
                "per_item_per_run": base["per_item_per_run"],
                "has_a_loop": base["has_a_loop"],
                "executions_per_month_at": at,
                "executions_per_month_total_at": totals,
            }
        )

    looped = [p for p in paths if per_workflow(p, 1)["has_a_loop"]]
    pairs = []
    for i, left in enumerate(looped):
        for right in looped[i + 1:]:
            left_units = loop_unit((load_workflow(left).get("definition") or {}))
            right_units = loop_unit((load_workflow(right).get("definition") or {}))
            pairs.append(
                {
                    "left": left.stem,
                    "right": right.stem,
                    "left_iterates": sorted(left_units),
                    "right_iterates": sorted(right_units),
                    "cheaper_at_one_item": _cheaper_at_one_item(left, right),
                    "items_where_the_order_reverses": crossover(left, right),
                    "items_where_they_are_equal": _tie(left, right),
                }
            )

    return {
        "workflows": len(rows),
        "item_counts": list(item_counts),
        "per_workflow": rows,
        "workflows_with_a_loop": len(looped),
        "crossovers": pairs,
        "rates_verified": all(r["verified"] for r in RATES.values()),
        "rate_keys": sorted(RATES),
    }
