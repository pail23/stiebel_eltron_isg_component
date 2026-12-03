"""Tests for the custom integration quality-scale evidence."""

import json
from pathlib import Path
import re
from typing import Any

import pytest
import yaml
from yaml.nodes import MappingNode, ScalarNode

ROOT = Path(__file__).parent.parent
INTEGRATION_DIR = ROOT / "custom_components" / "stiebel_eltron_isg"
QUALITY_SCALE_FILE = INTEGRATION_DIR / "quality_scale.yaml"
MANIFEST_FILE = INTEGRATION_DIR / "manifest.json"
DOCUMENTATION_FILES = {
    "README.md": ROOT / "README.md",
    "info.md": ROOT / "info.md",
}
DOCUMENTATION_REFERENCE = re.compile(
    r"\b(?P<file>README\.md|info\.md)#(?P<anchor>[a-z0-9-]+)"
)
MARKDOWN_HEADING = re.compile(r"^#{1,6}\s+(?P<title>.+?)\s*#*$")

# Independently verified on 2026-12-03: AST extraction of ALL_RULES from
# https://github.com/home-assistant/core/blob/2026.12.0/script/hassfest/quality_scale.py
# (Home Assistant 2026.12.0) matched all 54 names below and in the YAML,
# unchanged from 2026.10.0 and 2026.11.2.
# This offline test checks local consistency, not upstream provenance. When
# changing either inventory or its pin, repeat the independent source comparison;
# do not merely edit both local inventories until they agree.
PINNED_RULES = frozenset({
    "action-exceptions",
    "action-setup",
    "appropriate-polling",
    "async-dependency",
    "brands",
    "common-modules",
    "config-entry-unloading",
    "config-flow",
    "config-flow-test-coverage",
    "dependency-transparency",
    "devices",
    "diagnostics",
    "discovery",
    "discovery-update-info",
    "docs-actions",
    "docs-conditions",
    "docs-configuration-parameters",
    "docs-data-update",
    "docs-examples",
    "docs-high-level-description",
    "docs-installation-instructions",
    "docs-installation-parameters",
    "docs-known-limitations",
    "docs-removal-instructions",
    "docs-supported-devices",
    "docs-supported-functions",
    "docs-triggers",
    "docs-troubleshooting",
    "docs-use-cases",
    "dynamic-devices",
    "entity-category",
    "entity-device-class",
    "entity-disabled-by-default",
    "entity-event-setup",
    "entity-translations",
    "entity-unique-id",
    "entity-unavailable",
    "exception-translations",
    "has-entity-name",
    "icon-translations",
    "inject-websession",
    "integration-owner",
    "log-when-unavailable",
    "parallel-updates",
    "reauthentication-flow",
    "reconfiguration-flow",
    "repair-issues",
    "runtime-data",
    "stale-devices",
    "strict-typing",
    "test-before-configure",
    "test-before-setup",
    "test-coverage",
    "unique-config-entry",
})
VALID_STATUSES = frozenset({"done", "todo", "exempt"})


@pytest.fixture
def raw_quality_scale() -> str:
    """Return the raw custom quality evidence."""
    return QUALITY_SCALE_FILE.read_text(encoding="utf-8")


@pytest.fixture
def quality_rules(raw_quality_scale: str) -> dict[str, Any]:
    """Return the parsed rule mapping."""
    document = yaml.safe_load(raw_quality_scale)
    assert set(document) == {"rules"}
    assert isinstance(document["rules"], dict)
    return document["rules"]


def _status(value: Any) -> Any:
    """Return the normalized status for one rule value."""
    return value if isinstance(value, str) else value.get("status")


def _mapping_keys(node: MappingNode) -> list[str]:
    """Return scalar keys from a YAML mapping node."""
    keys: list[str] = []
    for key_node, _ in node.value:
        assert isinstance(key_node, ScalarNode)
        keys.append(key_node.value)
    return keys


def _github_heading_anchors(path: Path) -> set[str]:
    """Return GitHub-style anchors for the ATX headings in a Markdown file."""
    anchors: set[str] = set()
    occurrences: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = MARKDOWN_HEADING.match(line)
        if match is None:
            continue

        anchor = re.sub(
            r"[^a-z0-9 _-]",
            "",
            match.group("title").lower(),
        ).replace(" ", "-")
        occurrence = occurrences.get(anchor, 0)
        occurrences[anchor] = occurrence + 1
        anchors.add(anchor if occurrence == 0 else f"{anchor}-{occurrence}")
    return anchors


def test_quality_scale_file_exists() -> None:
    """Require the repository to publish its custom quality evidence."""
    assert QUALITY_SCALE_FILE.is_file()


def test_quality_scale_tracks_pinned_rule_inventory(
    quality_rules: dict[str, Any],
) -> None:
    """Keep the YAML consistent with the independently verified inventory."""
    assert set(quality_rules) == PINNED_RULES, (
        "Quality rules differ from the verified inventory. Before updating either "
        "local list or the pin, independently extract ALL_RULES from the pinned "
        "Home Assistant source named above and compare both inventories against it."
    )


def test_quality_scale_defines_each_rule_once(raw_quality_scale: str) -> None:
    """Reject duplicate YAML keys that a normal loader would hide."""
    document_node = yaml.compose(raw_quality_scale)
    assert isinstance(document_node, MappingNode)
    assert _mapping_keys(document_node) == ["rules"]

    rules_node = document_node.value[0][1]
    assert isinstance(rules_node, MappingNode)
    rule_keys = _mapping_keys(rules_node)
    assert len(rule_keys) == len(set(rule_keys))

    for _, value_node in rules_node.value:
        if not isinstance(value_node, MappingNode):
            continue
        value_keys = _mapping_keys(value_node)
        assert len(value_keys) == len(set(value_keys))


def test_quality_scale_entries_match_custom_schema(
    quality_rules: dict[str, Any],
) -> None:
    """Keep statuses and their supporting rationale fail closed."""
    for rule, value in quality_rules.items():
        if isinstance(value, str):
            assert value == "done", rule
            continue

        assert isinstance(value, dict), rule
        assert set(value) == {"status", "comment"}, rule
        assert value["status"] in VALID_STATUSES, rule
        assert isinstance(value["comment"], str), rule
        assert value["comment"].strip(), rule


def test_completed_documentation_rules_cite_local_evidence(
    quality_rules: dict[str, Any],
) -> None:
    """Resolve each completed documentation rule to a local heading."""
    anchors_by_file = {
        name: _github_heading_anchors(path)
        for name, path in DOCUMENTATION_FILES.items()
    }
    for rule, value in quality_rules.items():
        if not rule.startswith("docs-") or _status(value) != "done":
            continue

        assert isinstance(value, dict), rule
        references = DOCUMENTATION_REFERENCE.findall(value["comment"])
        assert references, rule
        for filename, anchor in references:
            assert anchor in anchors_by_file[filename], rule


def test_quality_scale_is_explicitly_a_custom_self_assessment(
    raw_quality_scale: str,
) -> None:
    """Avoid presenting the checklist as an official Home Assistant tier."""
    header, separator, _ = raw_quality_scale.partition("rules:")
    assert separator
    assert "custom integration" in header.lower()
    assert "self-assessment" in header.lower()
    assert "Home Assistant Core 2026.12.0" in header
    # The source link names the pinned tag, not a moving branch.
    assert "/blob/2026.12.0/" in header


def test_manifest_does_not_claim_an_official_quality_tier() -> None:
    """Keep the custom checklist out of the Home Assistant manifest schema."""
    manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    assert "quality_scale" not in manifest
