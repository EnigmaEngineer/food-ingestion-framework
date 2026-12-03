"""The configuration rules, graded against copies carrying one defect each.

A rule that passes on the committed files says nothing on its own. Every rule here is
pointed at a copy with a defect written for it and has to refuse that copy. A rule
reading two collections gets one defect per collection, because one edit that moves both
refuses the rule twice over and grades neither half.

These checks never shell out to terraform. The validator result is a figure in the
README with the command beside it, and this suite runs where terraform is absent.
"""

import pytest

from ingest import infra_defects, infra_rules

PIPELINE = "infra/pipelines/copy_sql_server_incremental.json"


@pytest.fixture(scope="module")
def cfg(root):
    return infra_rules.read_configuration(root / "infra", root / PIPELINE)


@pytest.fixture(scope="module")
def graded(cfg):
    return infra_defects.grade(cfg)


def test_the_committed_configuration_passes_every_rule(cfg):
    assert infra_rules.findings(cfg) == []


def test_the_parser_finds_the_blocks_the_files_declare(cfg):
    kinds = {}
    for b in cfg["blocks"]:
        kinds[b["kind"]] = kinds.get(b["kind"], 0) + 1
    assert kinds["resource"] >= 14
    assert kinds["variable"] >= 8
    # Two providers since the Snowflake configuration landed in the same directory. The
    # azurerm rules read every .tf in infra/ and that is wanted, because it is one
    # configuration and one terraform init. The count is pinned rather than loosened so
    # a third provider arriving is a decision somebody makes here.
    assert kinds["provider"] == 2
    assert kinds["output"] >= 2


def test_the_body_is_exactly_the_text_between_the_braces():
    """Character for character, because every offset in the matcher is one character.

    The matcher takes a position and returns a slice, and an off by one at either end
    still produces text every attribute pattern matches. So the check compares the whole
    string rather than looking for an attribute inside it.
    """
    text = 'resource "x" "y" {A}'
    assert infra_rules._body(text, text.index("{")) == "A"


def test_the_body_counts_nesting_and_stops_at_the_matching_brace():
    text = 'resource "x" "y" {a {b} c} trailing'
    assert infra_rules._body(text, text.index("{")) == "a {b} c"


def test_an_unclosed_block_returns_the_rest_of_the_file():
    text = 'resource "x" "y" {a {b} c'
    assert infra_rules._body(text, text.index("{")) == "a {b} c"


def test_the_parser_hands_the_matcher_the_brace_itself(cfg):
    """A body that opened one character early would carry a stray brace."""
    for b in cfg["blocks"]:
        assert not b["body"].startswith("{")
        assert not b["body"].lstrip().startswith("{") or "identity" in b["body"]


def test_a_runtime_whose_name_is_a_prefix_of_another_is_not_a_match(cfg):
    """onprem is a prefix of onpremises and a substring test would accept it."""
    text = cfg["text"].replace(
        "azurerm_data_factory_integration_runtime_self_hosted.onprem.name",
        "azurerm_data_factory_integration_runtime_self_hosted.onpremises.name",
    )
    broken = {"text": text, "blocks": infra_rules.parse_blocks(text), "activities": cfg["activities"]}
    details = infra_rules.a_source_linked_service_names_no_runtime(broken)
    assert details == ["linked service erp names a runtime this configuration does not declare"]


def test_the_reference_the_rule_looks_for_is_the_whole_reference():
    assert infra_rules.RUNTIME_REFERENCE.format("onprem").startswith("azurerm_data_factory")
    assert infra_rules.RUNTIME_REFERENCE.format("onprem").endswith("onprem.")


def test_a_nested_block_does_not_end_its_parent(cfg):
    """The brace matcher counts depth. Taking the first close brace would cut here."""
    factory = [b for b in cfg["blocks"] if b["type"] == "azurerm_data_factory"][0]
    assert "identity {" in factory["body"]
    assert "public_network_enabled" in factory["body"]


def test_comments_are_stripped_before_a_rule_reads_a_literal():
    text = '# shared_access_key_enabled = true is what we must never do\n'
    assert "shared_access_key_enabled" not in infra_rules.strip_comments(text)


def test_a_rule_cannot_be_satisfied_by_a_comment():
    """The real defect shape. A comment naming the right value, code carrying the wrong one."""
    text = (
        'resource "azurerm_key_vault" "main" {\n'
        "  # purge_protection_enabled = true because a deleted vault takes the secret\n"
        "  purge_protection_enabled = false\n"
        "}\n"
    )
    cfg = {"text": text, "blocks": infra_rules.parse_blocks(text), "activities": []}
    assert infra_rules.the_vault_can_be_purged(cfg)


def test_every_defect_actually_changes_something(graded):
    unplanted = [r for r in graded if not r["planted"]]
    assert unplanted == []


def test_every_defect_is_refused_by_the_rule_it_was_written_for(graded):
    accepted = [(r["rule"], r["collection"]) for r in graded if not r["refused"]]
    assert accepted == []


def test_every_defect_is_refused_for_the_reason_it_was_written_to_produce(graded):
    """Refused is not enough. A mutation pass turned one defect inside out and the rule
    still complained, because the mutated fixture was wrong in a second way.
    """
    wrong = [
        (r["rule"], r["collection"], r["expected"], r["detail"])
        for r in graded
        if not r["expected_detail_found"]
    ]
    assert wrong == []


def test_the_expected_reason_is_not_the_same_string_for_two_defects_of_one_rule(graded):
    by_rule = {}
    for r in graded:
        by_rule.setdefault(r["rule"], []).append(r["expected"])
    for rule, expected in by_rule.items():
        assert len(set(expected)) == len(expected), rule


def test_keeping_only_the_reconciliation_is_refused_for_a_different_reason(cfg):
    """The exact inversion the mutation pass made, written out so it stays caught."""
    import copy

    acts = [a for a in copy.deepcopy(cfg["activities"]) if a.get("type") == "IfCondition"]
    broken = {"text": cfg["text"], "blocks": cfg["blocks"], "activities": acts}
    details = infra_rules.the_pipeline_copies_without_reconciling(broken)
    assert details == ["the pipeline declares no copy activity"]
    assert "nothing in the pipeline compares" not in " ".join(details)


def test_every_rule_has_a_defect_for_every_collection_it_reads(graded):
    cov = infra_defects.coverage(graded)
    short = {k: v for k, v in cov.items() if v["collections_covered"] < v["collections_read"]}
    assert short == {}


def test_two_defects_on_one_rule_fail_it_differently(graded):
    """Two defects that fail a rule the same way are one defect wearing two names."""
    cov = infra_defects.coverage(graded)
    same = {k: v for k, v in cov.items() if v["distinct_details"] != v["defects"]}
    assert same == {}


def test_a_defect_that_trips_a_second_rule_is_recorded_rather_than_assumed(graded):
    """Deleting the runtime breaks two rules and the grading says which."""
    row = [
        r
        for r in graded
        if r["rule"] == "a_trigger_is_active_with_no_runtime_declared"
        and r["collection"] == "runtimes"
    ][0]
    assert row["also_tripped"] == ["a_source_linked_service_names_no_runtime"]


def test_the_runtime_key_rule_reads_an_output_and_not_a_resource(cfg):
    """The resource itself always holds the key. Only publishing it is a choice."""
    assert infra_rules.a_runtime_authorization_key_is_published(cfg) == []
    text = cfg["text"] + (
        'output "k" {\n  value = azurerm_data_factory_integration_runtime_self_hosted'
        ".onprem.primary_authorization_key\n}\n"
    )
    broken = {"text": text, "blocks": infra_rules.parse_blocks(text), "activities": cfg["activities"]}
    assert infra_rules.a_runtime_authorization_key_is_published(broken)


def test_a_pipeline_with_no_activities_is_refused(cfg):
    empty = dict(cfg)
    empty = {"text": cfg["text"], "blocks": cfg["blocks"], "activities": []}
    assert infra_rules.the_pipeline_copies_without_reconciling(empty)


def test_a_dependency_naming_a_missing_activity_is_refused(cfg):
    import copy

    acts = copy.deepcopy(cfg["activities"])
    acts[1]["dependsOn"] = [{"activity": "no_such_activity", "dependencyConditions": ["Succeeded"]}]
    broken = {"text": cfg["text"], "blocks": cfg["blocks"], "activities": acts}
    details = infra_rules.the_pipeline_copies_without_reconciling(broken)
    assert any("no_such_activity" in d for d in details)


def test_the_pipeline_declares_the_reconciliation_the_rule_asks_for(cfg):
    names = [a["name"] for a in cfg["activities"]]
    types = [a["type"] for a in cfg["activities"]]
    assert types.count("Copy") == 1
    assert "IfCondition" in types
    assert "read_source_control_total" in names


def test_the_reconciliation_compares_the_source_count_against_the_copy(cfg):
    branch = [a for a in cfg["activities"] if a["type"] == "IfCondition"][0]
    expression = branch["typeProperties"]["expression"]["value"]
    assert "read_source_control_total" in expression
    assert "rowsCopied" in expression


def test_the_pipeline_reconciles_a_count_and_not_a_sum(cfg):
    """Stated as a check so the limitation cannot quietly stop being true.

    The copy activity reports how many rows it wrote and nothing about what was in them,
    so the comparison available inside the factory is a count. The measurement shows a
    count alone does not see a row swapped for another.
    """
    branch = [a for a in cfg["activities"] if a["type"] == "IfCondition"][0]
    expression = branch["typeProperties"]["expression"]["value"]
    assert "quantity_total" not in expression
    lookup = [a for a in cfg["activities"] if a["type"] == "Lookup"][0]
    query = lookup["typeProperties"]["source"]["sqlReaderQuery"]["value"]
    assert "quantity_total" in query, "the source side already selects the sum"


def test_the_trust_variables_carry_no_default(cfg):
    for b in cfg["blocks"]:
        if b["kind"] == "variable" and b["type"] in infra_rules.TRUST_VARIABLES:
            assert "default" not in b["body"]


def test_no_tf_file_holds_something_that_looks_like_a_secret(root):
    import re

    pattern = re.compile(r"(password|secret|client_secret)\s*=\s*\"[^\"$]{8,}\"", re.I)
    for path in sorted((root / "infra").rglob("*.tf")):
        text = path.read_text(encoding="utf-8")
        assert not pattern.search(text), path.name


def test_every_workflow_definition_is_read(cfg):
    assert set(cfg["workflows"]) == {
        "sftp_pos_sales.json",
        "mailbox_supplier_invoices.json",
        "oauth_vendor_orders.json",
    }


def test_the_fixtures_directory_is_not_read_as_configuration(cfg, root):
    """glob is not recursive on purpose, and that is worth pinning rather than noting.

    infra/fixtures/misspelled_attribute/main.tf is the control for terraform validate
    and it is deliberately wrong. A rule module that read it would refuse the
    repository, so a change to recursive globbing has to fail here.
    """
    assert (root / "infra" / "fixtures" / "misspelled_attribute" / "main.tf").exists()
    assert "public_netowrk_enabled" not in cfg["text"]


def test_the_action_walk_reaches_the_steps_nested_in_a_loop(cfg):
    """A rule reading only the top level would report clean on all three workflows."""
    sftp = cfg["workflows"]["sftp_pos_sales.json"]["definition"]
    names = {path[-1] for path, _ in infra_rules._actions(sftp)}
    assert "for_each_file" in names
    assert "delete_after_archive" in names
    assert "delete_after_archive" not in (sftp.get("actions") or {})


def test_the_action_walk_reaches_a_step_inside_a_switch_case(cfg):
    mailbox = cfg["workflows"]["mailbox_supplier_invoices.json"]["definition"]
    names = {path[-1] for path, _ in infra_rules._actions(mailbox)}
    assert "skip_duplicate" in names
    assert "write_marker" in names


def test_an_action_whose_inputs_are_a_bare_string_does_not_crash_a_rule(cfg):
    """Compose takes a string, and that is how the first version of a rule broke."""
    mailbox = cfg["workflows"]["mailbox_supplier_invoices.json"]["definition"]
    composes = [
        action for _, action in infra_rules._actions(mailbox)
        if action.get("type") == "Compose"
    ]
    assert composes
    assert isinstance(composes[0]["inputs"], str)
    assert infra_rules._inputs(composes[0]) == {}


def test_a_delete_running_after_a_failed_archive_is_refused(cfg, graded):
    row = [r for r in graded if r["defect"] == "the_sftp_delete_runs_after_a_failed_archive"][0]
    assert row["refused"]
    assert "delete_after_archive" in row["detail"]


def test_a_delete_with_no_predecessor_at_all_is_refused(cfg):
    """The other branch of that rule, which no planted defect reaches."""
    import copy

    broken = copy.deepcopy(cfg)
    definition = broken["workflows"]["sftp_pos_sales.json"]["definition"]
    for actions, name, action in _walk(definition):
        if name == "delete_after_archive":
            action.pop("runAfter", None)
    hits = infra_rules.a_workflow_deletes_a_file_it_did_not_archive(broken)
    assert any("no predecessor" in h for h in hits)
    # The detail has to name the action and not its parent loop. This module's own
    # argument is that a rule returning a boolean cannot be told apart from a rule
    # reading the wrong field, and a mutation pass moved path[-1] to path[-2] in three
    # of these strings with every reason assertion still passing.
    assert any("delete_after_archive" in h for h in hits)
    assert not any("for_each_file:" in h for h in hits)


def _walk(definition):
    out = []
    stack = [definition.get("actions") or {}]
    while stack:
        actions = stack.pop()
        for name, action in actions.items():
            out.append((actions, name, action))
            if action.get("actions"):
                stack.append(action["actions"])
            for case in (action.get("cases") or {}).values():
                if case.get("actions"):
                    stack.append(case["actions"])
            if (action.get("default") or {}).get("actions"):
                stack.append(action["default"]["actions"])
    return out


def test_a_mailbox_trigger_with_no_guard_keyed_on_the_message_is_refused(cfg):
    """The strongest of the three failure shapes, since the arithmetic cannot help."""
    import copy
    import json as _json

    broken = copy.deepcopy(cfg)
    definition = broken["workflows"]["mailbox_supplier_invoices.json"]["definition"]
    text = _json.dumps(definition).replace("internetMessageId", "subject")
    broken["workflows"]["mailbox_supplier_invoices.json"]["definition"] = _json.loads(text)
    hits = infra_rules.a_mailbox_workflow_has_no_duplicate_guard(broken)
    assert any("no guard keyed on the message id" in h for h in hits)


def test_a_marker_written_before_the_attachments_land_is_refused(cfg):
    import copy

    broken = copy.deepcopy(cfg)
    definition = broken["workflows"]["mailbox_supplier_invoices.json"]["definition"]
    for actions, name, action in _walk(definition):
        if name == "write_marker":
            action.pop("runAfter", None)
    hits = infra_rules.a_mailbox_workflow_has_no_duplicate_guard(broken)
    assert any("before the attachments land" in h for h in hits)
    assert any("write_marker" in h for h in hits)


def test_the_guard_rule_ignores_a_workflow_with_no_notification_trigger(cfg):
    """Pointed at the SFTP workflow, which has no at least once trigger to guard."""
    only_sftp = dict(cfg, workflows={"sftp_pos_sales.json": cfg["workflows"]["sftp_pos_sales.json"]})
    assert infra_rules.a_mailbox_workflow_has_no_duplicate_guard(only_sftp) == []


def test_an_until_missing_a_count_is_refused_as_well_as_one_missing_a_timeout(cfg):
    import copy

    broken = copy.deepcopy(cfg)
    definition = broken["workflows"]["oauth_vendor_orders.json"]["definition"]
    for actions, name, action in _walk(definition):
        if name == "walk_the_cursor":
            action["limit"] = {}
    hits = infra_rules.a_paged_workflow_walks_without_a_bound(broken)
    assert any("no count and no timeout" in h for h in hits)


def test_the_page_fetch_sends_a_bearer_token_and_secures_its_inputs(cfg):
    """A real defect this rule found in a file written the same hour.

    get_page carries the token in a header, so its inputs land in the run history unless
    they are marked. Its outputs are purchase orders and hiding them would cost the only
    record of what the portal answered, which is why the rule asks per side.
    """
    oauth = cfg["workflows"]["oauth_vendor_orders.json"]["definition"]
    page = [a for p, a in infra_rules._actions(oauth) if p[-1] == "get_page"][0]
    secured = page["runtimeConfiguration"]["secureData"]["properties"]
    assert secured == ["inputs"]
    assert "outputs" not in secured
    assert infra_rules.a_secret_bearing_action_leaves_its_run_history_readable(cfg) == []


def test_the_vault_read_secures_its_outputs_and_not_its_inputs(cfg):
    oauth = cfg["workflows"]["oauth_vendor_orders.json"]["definition"]
    read = [a for p, a in infra_rules._actions(oauth) if p[-1] == "read_client_secret"][0]
    assert read["runtimeConfiguration"]["secureData"]["properties"] == ["outputs"]


def test_a_shared_key_grant_nothing_reads_is_refused(graded):
    row = [
        r for r in graded
        if r["rule"] == "the_storage_account_permits_a_shared_key"
        and r["collection"] == "storage_accounts"
    ][0]
    assert row["refused"]
    assert "nothing reads one" in row["detail"]


def test_disabling_a_shared_key_the_host_reads_is_refused_too(graded):
    """The other branch, which is the mistake somebody makes hardening uniformly."""
    row = [
        r for r in graded
        if r["rule"] == "the_storage_account_permits_a_shared_key"
        and r["collection"] == "key_consumers"
    ][0]
    assert row["refused"]
    assert "its key is read" in row["detail"]


def test_the_workflow_identity_is_granted_get_and_list_only(cfg):
    policies = [
        b for b in cfg["blocks"]
        if b["kind"] == "resource" and b["type"] == "azurerm_key_vault_access_policy"
    ]
    workflow_policies = [p for p in policies if "azurerm_logic_app_standard" in p["body"]]
    assert workflow_policies
    for p in workflow_policies:
        assert '["Get", "List"]' in p["body"]
        assert "Set" not in p["body"]


def test_every_workflow_names_its_missing_trust_in_a_todo(cfg):
    """The cycle 3 rule for a needs access day, pinned so it cannot be dropped quietly."""
    for name, wf in cfg["workflows"].items():
        notes = " ".join(wf.get("notes") or [])
        assert "TODO" in notes, name
        assert "cloud-ids.md" in notes, name


def test_no_workflow_definition_holds_something_that_looks_like_a_credential(root):
    """Separate from the tf check, because these files are new and carry auth blocks."""
    import re

    pattern = re.compile(
        r"(client_secret\s*[:=]\s*\"[^\"@$]{8,}|password\s*[:=]\s*\"[^\"@$]{6,}"
        r"|BEGIN [A-Z ]*PRIVATE KEY)"
    )
    for path in sorted((root / "infra" / "workflows").glob("*.json")):
        text = path.read_text(encoding="utf-8")
        assert not pattern.search(text), path.name


def test_every_graded_defect_names_itself_rather_than_the_decorator(graded):
    """Twenty rows and twenty names.

    This field said "apply" on every row at first, because the decorators returned an
    undecorated inner function. It was published in the manifest and in the README table
    and nothing read it, which is how a meaningless column survives.
    """
    names = [r["defect"] for r in graded]
    assert "apply" not in names
    assert len(set(names)) == len(names)


def test_a_marker_written_after_a_failed_loop_is_refused_and_names_the_action(cfg):
    """The third branch of the guard rule, which no planted defect reaches.

    A marker whose predecessor is allowed to have failed is the same mistake as writing
    it first, one step further along: the attachments did not land and the message is
    marked as done anyway.
    """
    import copy

    broken = copy.deepcopy(cfg)
    definition = broken["workflows"]["mailbox_supplier_invoices.json"]["definition"]
    for actions, name, action in _walk(definition):
        if name == "write_marker":
            action["runAfter"] = {"for_each_attachment": ["Succeeded", "Failed"]}
    hits = infra_rules.a_mailbox_workflow_has_no_duplicate_guard(broken)
    assert any("writes the marker after for_each_attachment" in h for h in hits)
    assert any("write_marker" in h for h in hits)
