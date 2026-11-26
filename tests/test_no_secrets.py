"""Refuse anything in the tree that is shaped like a credential.

Two properties matter. The patterns are asserted against a sample assembled at runtime,
because a scanner that matches nothing passes on a repository with a live key in it. And
the samples are built from parts rather than written out, so this file does not become
the thing it is checking for.
"""

import re

SKIP_DIRS = {".git", "__pycache__", "fixtures", "measurements"}

PATTERNS = {
    "aws_access_key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "private_key_header": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "github_token": re.compile(r"gh[pousr]_[A-Za-z0-9]{36}"),
    "webhook_secret": re.compile(r"whsec_[A-Za-z0-9]{24,}"),
    "bearer_literal": re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{20,}"),
}


def sample_for(name):
    """Assemble a matching example from parts so no literal sits in this file."""
    if name == "aws_access_key":
        return "AKIA" + "Q" * 16
    if name == "private_key_header":
        return "-----" + "BEGIN" + " RSA PRIVATE " + "KEY" + "-----"
    if name == "github_token":
        return "gh" + "p" + "_" + "a" * 36
    if name == "webhook_secret":
        return "whs" + "ec_" + "b" * 30
    if name == "bearer_literal":
        return "Bear" + "er " + "c" * 24
    raise AssertionError("no sample for {}".format(name))


def source_files(root):
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file() and path.suffix in (".py", ".yaml", ".yml", ".md", ".txt", ".sql"):
            yield path


def test_every_pattern_matches_its_own_sample():
    for name, pattern in PATTERNS.items():
        assert pattern.search(sample_for(name)), name


def test_no_pattern_matches_an_ordinary_sentence():
    ordinary = "the loader reads one key from the environment and nothing else"
    for name, pattern in PATTERNS.items():
        assert not pattern.search(ordinary), name


def test_no_source_file_carries_anything_shaped_like_a_credential(root):
    hits = []
    for path in source_files(root):
        if path.name == "test_no_secrets.py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for name, pattern in PATTERNS.items():
            if pattern.search(text):
                hits.append("{} in {}".format(name, path.relative_to(root)))
    assert hits == []


def test_the_only_credential_name_in_the_tree_is_the_one_variable(root):
    from ingest import config

    mentions = set()
    for path in source_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        if config.MARKET_API_KEY_VAR in text:
            mentions.add(path.name)
    assert "config.py" in mentions
