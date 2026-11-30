"""Rules over the Azure configuration, read as text, for the defects a validator cannot see.

A measured result on another project in this program is that terraform validate caught
one planted defect in ten. The nine it accepted were valid configurations that are
wrong, which is the only category that matters once the syntax is settled. So the gate
that earns its place reads the files and judges them, and it runs on a clone with no
terraform installed and no credentials anywhere.

The weakness is regular expressions over HCL and the answer to it is the same one the
contract rules use. Every rule is pointed at a copy of the configuration carrying a
defect written for it and has to refuse that copy. A rule reading two collections gets
one defect per collection, because a single edit that moves both grades neither.

Whole line comments are stripped before any rule looks for a literal. Most of these
rules search for a string that also appears in the comment explaining the line it
governs, so a rule matching prose would pass on a file whose configuration had changed.
"""

import json
import re

WHOLE_LINE_COMMENT = re.compile(r"^[ \t]*#.*$", re.M)
BLOCK_HEAD = re.compile(r'^(resource|variable|provider|output)\s+("([^"]+)")(?:\s+"([^"]+)")?\s*\{', re.M)

# A linked service that reaches a private network has to go through the runtime. The
# lake is reached over the public internet with a managed identity and does not.
NEEDS_THE_RUNTIME = ("azurerm_data_factory_linked_service_sql_server",)

TRUST_VARIABLES = ("subscription_id", "tenant_id")

# The whole reference and not a fragment of it. An earlier version accepted the runtime
# name appearing anywhere in the attribute, which matches a runtime called onpremises
# when the one declared is onprem. A mutation pass found it by turning the redundant
# second half of that test into an and, which changed nothing.
RUNTIME_REFERENCE = "azurerm_data_factory_integration_runtime_self_hosted.{}."


def strip_comments(text):
    return WHOLE_LINE_COMMENT.sub("", text)


def _body(text, open_brace):
    """Return the text between a block's braces, counting nesting."""
    depth = 0
    for i in range(open_brace, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace + 1 : i]
    return text[open_brace + 1 :]


def parse_blocks(text):
    """Every top level block, as a dict carrying its kind and type and name and body.

    Returned as a list rather than a dict keyed by name, because two files declaring the
    same name is itself something a rule may want to see.
    """
    clean = strip_comments(text)
    out = []
    for m in BLOCK_HEAD.finditer(clean):
        out.append(
            {
                "kind": m.group(1),
                "type": m.group(3),
                "name": m.group(4),
                "body": _body(clean, m.end() - 1),
            }
        )
    return out


def _attr(body, name):
    m = re.search(r'^\s*{}\s*=\s*(.+)$'.format(re.escape(name)), body, re.M)
    return None if m is None else m.group(1).strip()


def _has_sub_block(body, name):
    return re.search(r"^\s*{}\s*\{{".format(re.escape(name)), body, re.M) is not None


def _of_type(blocks, type_name):
    return [b for b in blocks if b["kind"] == "resource" and b["type"] == type_name]


def a_trust_variable_carries_a_default(cfg):
    """A variable naming a real subscription or tenant must not have a default.

    This is the defect a validator cannot have an opinion about. The configuration is
    correct and somebody runs an apply against a cloud they did not mean to touch.
    """
    bad = []
    for b in cfg["blocks"]:
        if b["kind"] != "variable" or b["type"] not in TRUST_VARIABLES:
            continue
        if _attr(b["body"], "default") is not None:
            bad.append(b["type"])
    return ["variable {} carries a default".format(n) for n in bad]


def the_sql_linked_service_holds_a_connection_string(cfg):
    """The SQL Server connection string has to arrive from the vault, never as an attribute."""
    bad = []
    for b in _of_type(cfg["blocks"], "azurerm_data_factory_linked_service_sql_server"):
        if _attr(b["body"], "connection_string") is not None:
            bad.append(b["name"])
        elif not _has_sub_block(b["body"], "key_vault_connection_string"):
            bad.append(b["name"])
    return ["linked service {} does not read its credential from the vault".format(n) for n in bad]


def the_vault_can_be_purged(cfg):
    """Purge protection off means a deleted vault takes the secret with it for good."""
    bad = []
    for b in _of_type(cfg["blocks"], "azurerm_key_vault"):
        if _attr(b["body"], "purge_protection_enabled") != "true":
            bad.append(b["name"])
    return ["key vault {} has purge protection off".format(n) for n in bad]


def a_secret_value_sits_in_the_configuration(cfg):
    """A secret in a resource is a secret in the state file."""
    bad = []
    for b in _of_type(cfg["blocks"], "azurerm_key_vault_secret"):
        if _attr(b["body"], "value") is not None:
            bad.append(b["name"])
    return ["secret {} carries a value in the configuration".format(n) for n in bad]


def the_storage_account_permits_a_shared_key(cfg):
    """A shared key is a credential nobody can rotate without breaking every reader."""
    bad = []
    for b in _of_type(cfg["blocks"], "azurerm_storage_account"):
        if _attr(b["body"], "shared_access_key_enabled") != "false":
            bad.append(b["name"])
    return ["storage account {} still allows a shared key".format(n) for n in bad]


def a_trigger_is_active_with_no_runtime_declared(cfg):
    """Reads the triggers and the self hosted runtimes.

    A schedule firing at a factory whose runtime has no node produces a failed run every
    interval. People learn to ignore the alert and then the alert is worth nothing.
    """
    runtimes = _of_type(cfg["blocks"], "azurerm_data_factory_integration_runtime_self_hosted")
    triggers = _of_type(cfg["blocks"], "azurerm_data_factory_trigger_schedule")
    if not triggers:
        return []
    active = [t["name"] for t in triggers if _attr(t["body"], "activated") != "false"]
    if runtimes and not active:
        return []
    out = []
    if not runtimes:
        out.append("no self hosted runtime is declared")
    for name in active:
        out.append("trigger {} is active before a runtime node can exist".format(name))
    return out


def a_source_linked_service_names_no_runtime(cfg):
    """Reads the linked services and the self hosted runtimes.

    Without integration_runtime_name the linked service resolves to the factory's own
    managed runtime, which has no route to a private network. The apply succeeds and
    every copy fails at run time.
    """
    runtime_names = [
        b["name"]
        for b in _of_type(cfg["blocks"], "azurerm_data_factory_integration_runtime_self_hosted")
    ]
    out = []
    for type_name in NEEDS_THE_RUNTIME:
        for b in _of_type(cfg["blocks"], type_name):
            declared = _attr(b["body"], "integration_runtime_name")
            if declared is None:
                out.append("linked service {} names no integration runtime".format(b["name"]))
                continue
            if not any(RUNTIME_REFERENCE.format(n) in declared for n in runtime_names):
                out.append(
                    "linked service {} names a runtime this configuration does not declare".format(
                        b["name"]
                    )
                )
    return out


def the_pipeline_copies_without_reconciling(cfg):
    """Reads the pipeline's activities and its dependency edges.

    A copy with nothing downstream of it reports success for writing whatever arrived.
    The reconciliation has to exist and it has to depend on the copy, because an
    activity that runs beside the copy rather than after it is comparing the window
    against a sink that is still being written.
    """
    activities = cfg["activities"]
    if not activities:
        return ["the pipeline declares no activities"]
    names = {a.get("name") for a in activities}
    copies = [a["name"] for a in activities if a.get("type") == "Copy"]
    if not copies:
        return ["the pipeline declares no copy activity"]

    edges = {}
    for a in activities:
        edges[a.get("name")] = [d.get("activity") for d in a.get("dependsOn") or []]

    out = []
    for a in activities:
        if a.get("type") != "IfCondition":
            continue
        if not any(c in edges.get(a["name"], []) for c in copies):
            out.append("{} does not depend on the copy it is checking".format(a["name"]))
        if not _declares_a_failure(a):
            out.append("{} compares two numbers and does nothing when they differ".format(a["name"]))
    if not any(a.get("type") == "IfCondition" for a in activities):
        out.append("nothing in the pipeline compares the source count against the copy")
    for parent in edges.values():
        for ref in parent:
            if ref is not None and ref not in names:
                out.append("a dependency names {} which is not an activity".format(ref))
    return out


def a_runtime_authorization_key_is_published(cfg):
    """An output or a local that carries the runtime's registration key.

    Read out of the provider schema rather than guessed. Both authorization keys on the
    self hosted runtime resource are computed and neither is marked sensitive, so the
    value lands in state as plain text and nothing stops it reaching a plan log. The
    configuration cannot keep it out of state. It can refuse to publish it further.
    """
    out = []
    for b in cfg["blocks"]:
        if b["kind"] not in ("output", "variable"):
            continue
        if "authorization_key" in b["body"]:
            out.append("{} {} exposes a runtime authorization key".format(b["kind"], b["type"]))
    if re.search(r"^\s*locals\s*\{[^}]*authorization_key", cfg["text"], re.M | re.S):
        out.append("a local value carries a runtime authorization key")
    return out


def _declares_a_failure(activity):
    branch = (activity.get("typeProperties") or {}).get("ifFalseActivities") or []
    return any(a.get("type") == "Fail" for a in branch)


RULES = (
    (a_trust_variable_carries_a_default, 1),
    (the_sql_linked_service_holds_a_connection_string, 1),
    (the_vault_can_be_purged, 1),
    (a_secret_value_sits_in_the_configuration, 1),
    (the_storage_account_permits_a_shared_key, 1),
    (a_trigger_is_active_with_no_runtime_declared, 2),
    (a_source_linked_service_names_no_runtime, 2),
    (the_pipeline_copies_without_reconciling, 2),
    (a_runtime_authorization_key_is_published, 1),
)


def read_configuration(infra_dir, pipeline_path):
    """Load every .tf in a directory plus the pipeline activities, as one object."""
    text = "\n".join(
        sorted(p.read_text(encoding="utf-8") for p in sorted(infra_dir.glob("*.tf")))
    )
    activities = json.loads(pipeline_path.read_text(encoding="utf-8"))
    return {"text": text, "blocks": parse_blocks(text), "activities": activities}


def findings(cfg):
    out = []
    for rule, _ in RULES:
        for detail in rule(cfg):
            out.append({"rule": rule.__name__, "detail": detail})
    return out
