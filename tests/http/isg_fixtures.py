"""Render the captured ISG page contents (isg_pages.json) as ISG-like HTML."""

from html import escape
import json
from pathlib import Path

FIXTURE_FILE = Path(__file__).parent / "fixtures" / "isg_pages.json"
ON_ICON = "./pics/ste-symbol_an-97b765.png"


def load_devices() -> dict:
    """Return the captured devices without comment keys."""
    data = json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))
    return {key: value for key, value in data.items() if not key.startswith("_")}


def render_page(device: dict, path: str) -> str:
    """Render one page of a captured device, including the navigation menu."""
    nav = "".join(
        f'<li><a href="{escape(href)}">{escape(label)}</a></li>'
        for label, href in device["nav"]
    )
    content = device["pages"].get(path.lstrip("/"), [])
    if isinstance(content, str):  # raw HTML, e.g. the message list
        return f'<html><body><div id="content">{content}</div></body></html>'
    tables = []
    for heading, rows in content:
        html_rows = []
        for index, (label, value) in enumerate(rows):
            css = "even" if index % 2 == 0 else "odd"
            cell = (
                f'<img height="15" src="{ON_ICON}">'
                if value == "IMG:on"
                else escape(value)
            )
            html_rows.append(
                f'<tr class="{css}"><td class="key">{escape(label)}</td>'
                f'<td class="value">{cell}</td></tr>'
            )
        tables.append(
            '<table class="info"><tbody>'
            f'<tr><th colspan="2" class="round-top">{escape(heading)}</th></tr>'
            + "".join(html_rows)
            + "</tbody></table>"
        )
    return (
        "<html><head><title>STIEBEL ELTRON Reglersteuerung</title></head><body>"
        '<div class="eingestelle_sprache"><strong>'
        f'<a href="?s=5,3">{escape(device.get("_language", "DEUTSCH"))}</a>'
        "</strong></div>"
        f'<ul id="nav">{nav}</ul><div id="content">{"".join(tables)}</div>'
        "</body></html>"
    )
