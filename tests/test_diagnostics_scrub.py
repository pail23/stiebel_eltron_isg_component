"""Identifying web values never leave Home Assistant in the diagnostics."""

import pytest

from custom_components.stiebel_eltron_isg.diagnostics import REDACTED, _scrub


@pytest.mark.parametrize(
    "label",
    [
        "HP-ID",
        "SERIENNUMMER",
        "SERIAL NUMBER",
        "NUMÉRO DE SÉRIE",
        "NUMERO DI SERIE",
        "NUMER SERYJNY",
        "SÉRIOVÉ ČÍSLO",
        "SOROZATSZÁM",
        "SARJANUMERO",
    ],
)
def test_identifying_rows_are_redacted(label: str) -> None:
    """Heat pump id and serial-number rows are removed from the web tables."""
    tables = {"diagnosis_system": {"WÄRMEPUMPE": {label: "12345", "WP-TYP": "WPC"}}}
    rows = _scrub(tables)["diagnosis_system"]["WÄRMEPUMPE"]
    assert rows[label] == REDACTED
    assert rows["WP-TYP"] == "WPC"


def test_mac_addresses_are_redacted_anywhere() -> None:
    """A MAC address inside any text is replaced."""
    assert _scrub(["ISG 00:1A:2B:3C:4D:5E"]) == [f"ISG {REDACTED}"]
