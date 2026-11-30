"""Planted defects for the Azure configuration rules, one per collection each rule reads.

A defect here edits the configuration text or the pipeline activities and nothing else.
The grading asserts four things. The defect changes something. The rule it was written
for refuses it. The refusal names the reason the defect was written to produce. And
where a rule reads two collections, its two defects fail with different detail strings,
because two defects that fail a rule the same way are one defect wearing two names.

The third of those was added after a mutation pass. Removing the reconciliation activity
was turned into keeping only the reconciliation activity, and the rule still refused the
result, because a pipeline with no copy in it is also wrong. The defect was graded by
nothing but the fact that something complained.

The last of those is the part that was learned the expensive way on another project. A
single edit can empty one list and fill another, which refuses the rule twice over and
grades neither half of it.
"""

import copy
import re

from ingest import infra_rules

RUNTIME_BLOCK = re.compile(
    r'resource\s+"azurerm_data_factory_integration_runtime_self_hosted"\s+"onprem"\s*\{[^}]*\}',
    re.S,
)


def _text_only(fn):
    def apply(text, activities):
        return fn(text), copy.deepcopy(activities)

    return apply


def _activities_only(fn):
    def apply(text, activities):
        return text, fn(copy.deepcopy(activities))

    return apply


@_text_only
def subscription_variable_gains_a_default(text):
    return text.replace(
        'variable "subscription_id" {\n  description = "Azure subscription the framework deploys into"\n  type        = string\n}',
        'variable "subscription_id" {\n  description = "Azure subscription the framework deploys into"\n  type        = string\n  default     = "11111111-2222-3333-4444-555555555555"\n}',
    )


@_text_only
def the_connection_string_moves_into_the_resource(text):
    return re.sub(
        r"  key_vault_connection_string \{[^}]*\}",
        '  connection_string = "Server=erp.internal;Database=DistributionERP"',
        text,
        flags=re.S,
    )


@_text_only
def purge_protection_is_turned_off(text):
    return text.replace("purge_protection_enabled   = true", "purge_protection_enabled   = false")


@_text_only
def a_secret_resource_is_added(text):
    return text + (
        '\nresource "azurerm_key_vault_secret" "sql" {\n'
        '  name         = "sql-server-connection-string"\n'
        '  value        = "PLACEHOLDER_NOT_A_CREDENTIAL"\n'
        "  key_vault_id = azurerm_key_vault.main.id\n"
        "}\n"
    )


@_text_only
def the_storage_account_allows_a_shared_key(text):
    return text.replace(
        "shared_access_key_enabled       = false", "shared_access_key_enabled       = true"
    )


@_text_only
def the_trigger_is_switched_on(text):
    return text.replace("  activated = false", "  activated = true")


@_text_only
def the_runtime_resource_is_deleted(text):
    return RUNTIME_BLOCK.sub("", text)


@_text_only
def the_linked_service_drops_its_runtime_name(text):
    return re.sub(r"^\s*integration_runtime_name\s*=.*$", "", text, flags=re.M)


@_text_only
def the_runtime_is_renamed_under_the_reference(text):
    return text.replace(
        'resource "azurerm_data_factory_integration_runtime_self_hosted" "onprem"',
        'resource "azurerm_data_factory_integration_runtime_self_hosted" "replacement"',
    )


@_text_only
def the_runtime_key_is_published_as_an_output(text):
    return text + (
        '\noutput "runtime_registration_key" {\n'
        "  value = azurerm_data_factory_integration_runtime_self_hosted.onprem.primary_authorization_key\n"
        "}\n"
    )


@_activities_only
def the_reconciliation_activity_is_removed(activities):
    return [a for a in activities if a.get("type") != "IfCondition"]


@_activities_only
def the_reconciliation_runs_beside_the_copy(activities):
    for a in activities:
        if a.get("type") == "IfCondition":
            a["dependsOn"] = [
                {"activity": "read_source_control_total", "dependencyConditions": ["Succeeded"]}
            ]
    return activities


@_activities_only
def the_failure_branch_is_emptied(activities):
    for a in activities:
        if a.get("type") == "IfCondition":
            a["typeProperties"]["ifFalseActivities"] = []
    return activities


# Four fields per defect. The rule it grades and the collection it edits come first.
# Then the edit itself and the words the refusal has to carry.
DEFECTS = (
    (
        "a_trust_variable_carries_a_default",
        "variables",
        subscription_variable_gains_a_default,
        "variable subscription_id carries a default",
    ),
    (
        "the_sql_linked_service_holds_a_connection_string",
        "linked_services",
        the_connection_string_moves_into_the_resource,
        "does not read its credential from the vault",
    ),
    (
        "the_vault_can_be_purged",
        "key_vaults",
        purge_protection_is_turned_off,
        "has purge protection off",
    ),
    (
        "a_secret_value_sits_in_the_configuration",
        "secrets",
        a_secret_resource_is_added,
        "carries a value in the configuration",
    ),
    (
        "the_storage_account_permits_a_shared_key",
        "storage_accounts",
        the_storage_account_allows_a_shared_key,
        "still allows a shared key",
    ),
    (
        "a_trigger_is_active_with_no_runtime_declared",
        "triggers",
        the_trigger_is_switched_on,
        "is active before a runtime node can exist",
    ),
    (
        "a_trigger_is_active_with_no_runtime_declared",
        "runtimes",
        the_runtime_resource_is_deleted,
        "no self hosted runtime is declared",
    ),
    (
        "a_source_linked_service_names_no_runtime",
        "linked_services",
        the_linked_service_drops_its_runtime_name,
        "names no integration runtime",
    ),
    (
        "a_source_linked_service_names_no_runtime",
        "runtimes",
        the_runtime_is_renamed_under_the_reference,
        "names a runtime this configuration does not declare",
    ),
    (
        "the_pipeline_copies_without_reconciling",
        "activities",
        the_reconciliation_activity_is_removed,
        "nothing in the pipeline compares the source count against the copy",
    ),
    (
        "the_pipeline_copies_without_reconciling",
        "edges",
        the_reconciliation_runs_beside_the_copy,
        "does not depend on the copy it is checking",
    ),
    (
        "the_pipeline_copies_without_reconciling",
        "activities",
        the_failure_branch_is_emptied,
        "does nothing when they differ",
    ),
    (
        "a_runtime_authorization_key_is_published",
        "outputs",
        the_runtime_key_is_published_as_an_output,
        "exposes a runtime authorization key",
    ),
)

RULES_BY_NAME = {rule.__name__: rule for rule, _ in infra_rules.RULES}


def grade(cfg):
    """Apply every defect to a copy of the configuration and record what refused it."""
    rows = []
    for rule_name, collection, apply, expected in DEFECTS:
        text, activities = apply(cfg["text"], cfg["activities"])
        broken = {
            "text": text,
            "blocks": infra_rules.parse_blocks(text),
            "activities": activities,
        }
        # Compared as objects. An earlier version serialised both sides to compare them,
        # which made the key ordering a thing that could be edited without any check
        # noticing.
        planted = text != cfg["text"] or activities != cfg["activities"]
        own = RULES_BY_NAME[rule_name](broken)
        others = [
            other.__name__
            for other, _ in infra_rules.RULES
            if other.__name__ != rule_name and other(broken)
        ]
        rows.append(
            {
                "rule": rule_name,
                "collection": collection,
                "defect": apply.__name__ if hasattr(apply, "__name__") else collection,
                "planted": planted,
                "refused": bool(own),
                "expected": expected,
                "expected_detail_found": any(expected in d for d in own),
                "detail": own[0] if own else None,
                "also_tripped": others,
            }
        )
    return rows


def coverage(rows=None):
    """Which collections each rule reads, against how many its defects edit.

    distinct_details counts the different ways a rule's own defects made it fail. Two
    defects on one rule that produce one detail string between them are one defect.
    """
    out = {}
    for rule, reads in infra_rules.RULES:
        name = rule.__name__
        edited = {c for n, c, _, _ in DEFECTS if n == name}
        details = None
        if rows is not None:
            details = len({r["detail"] for r in rows if r["rule"] == name})
        out[name] = {
            "collections_read": reads,
            "collections_covered": len(edited),
            "defects": sum(1 for n, _, _, _ in DEFECTS if n == name),
            "distinct_details": details,
        }
    return out
