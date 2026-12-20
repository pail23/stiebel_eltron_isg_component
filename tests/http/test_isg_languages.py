"""Every value is found in every ISG UI language, at the same row as in German.

The fixture holds the table headings and row labels of several installations as
the ISG shows them in each of its UI languages. Tables and rows are in the same
order in every language, so the German row of a value tells where it is in the
other languages.
"""

from html import escape
import json
from pathlib import Path

import pytest

from custom_components.stiebel_eltron_isg.http.isg_labels import DE, SUPPORTED_LANGUAGES
from custom_components.stiebel_eltron_isg.http.isg_values import (
    ALL_DESCRIPTIONS,
    PAGE_DIAGNOSIS_SYSTEM,
    discover_pages,
    extract_version,
    parse_tables,
)

FIXTURE = Path(__file__).parent / "fixtures" / "isg_labels_by_language.json"
PLANTS = {
    key: value
    for key, value in json.loads(FIXTURE.read_text(encoding="utf-8")).items()
    if not key.startswith("_")
}
# The ISG shows the same label on two rows here, so neither row can be told
# apart: (plant, language, key).
AMBIGUOUS_ON_THE_ISG = {
    ("air_injection", "POLSKI", "superheat_ze_target"),
    ("air_injection", "POLSKI", "superheat_ze_actual"),
}
LOCATED = [
    description for description in ALL_DESCRIPTIONS if description.value_fn is None
]


def _render(tables: list) -> str:
    """Render the tables of one page, each row valued with its position."""
    html = []
    for table_index, (heading, rows) in enumerate(tables):
        cells = "".join(
            f'<tr><td class="key">{escape(label)}</td>'
            f'<td class="value">{table_index}.{row_index}</td></tr>'
            for row_index, label in enumerate(rows)
        )
        html.append(f"<table><tr><th>{escape(heading)}</th></tr>{cells}</table>")
    return f"<html><body>{''.join(html)}</body></html>"


def _pages(plant: str, language: str) -> dict:
    return {
        page: parse_tables(_render(tables))
        for page, tables in PLANTS[plant][language].items()
        if not page.startswith("_")
    }


@pytest.mark.parametrize("plant", sorted(PLANTS))
@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_values_found_at_the_german_row(plant: str, language: str) -> None:
    """Each value of the German pages is read from the same row in every language."""
    german = _pages(plant, DE)
    translated = _pages(plant, language)
    found = 0
    for description in LOCATED:
        expected = description.find_raw(description.key, german, DE)
        if (
            expected is None
            or (plant, language, description.key) in AMBIGUOUS_ON_THE_ISG
            or not all(page in translated for page in description.pages)
        ):
            continue
        found += 1
        actual = description.find_raw(description.key, translated, language)
        assert actual == expected, (description.key, language, actual, expected)
    assert found > 15


def test_every_language_was_captured() -> None:
    """The fixture covers each language the integration knows."""
    for plant in PLANTS.values():
        assert set(plant) == set(SUPPORTED_LANGUAGES)


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_system_page_found_in_the_menu(language: str) -> None:
    """Diagnosis > System is found by its menu label in every language."""
    menu = PLANTS["wpm3i"][language]["_menu"]
    links = "".join(f'<a href="{path}">{escape(label)}</a>' for path, label in menu)
    pages = discover_pages(f"<html><body>{links}</body></html>")
    assert pages[PAGE_DIAGNOSIS_SYSTEM] == "/?s=2,1"


@pytest.mark.parametrize("plant", ["air_injection", "wpm3i"])
@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_isg_version_read_in_every_language(plant: str, language: str) -> None:
    """The ISG version rows on Diagnosis > System are known in every language."""
    tables = PLANTS[plant][language][PAGE_DIAGNOSIS_SYSTEM]
    isg_rows = next(rows for heading, rows in tables if heading == "ISG")
    html = "".join(
        f'<tr><td class="key">{escape(label)}</td><td class="value">{index}</td></tr>'
        for index, label in enumerate(isg_rows)
    )
    page = parse_tables(
        f"<html><body><table><tr><th>ISG</th></tr>{html}</table></body></html>"
    )
    assert extract_version(page, language) == "0.1.2"
