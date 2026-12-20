"""Tests for the generic process data parsing across ISG generations."""

# ruff: noqa: PT009, PT027

import asyncio
from unittest import TestCase

from custom_components.stiebel_eltron_isg.http.const import (
    HEATING_KEY,
    TOTAL_HEATING_KEY,
)
from custom_components.stiebel_eltron_isg.http.isg_values import (
    PAGE_DIAGNOSIS_ANALYSIS,
    PAGE_DIAGNOSIS_HEAT_PUMP_STATUS,
    PAGE_DIAGNOSIS_SYSTEM_STATUS,
    PAGE_INFO_HEATPUMP,
    PAGE_INFO_SYSTEM,
    SENSOR_DESCRIPTIONS,
    discover_pages,
    extract_values,
    parse_number,
    parse_tables,
)
from custom_components.stiebel_eltron_isg.http.scraper import (
    StiebelEltronScrapingClient,
    StiebelEltronScrapingClientCommunicationError,
)
from tests.http.isg_fixtures import load_devices, render_page

DEVICES = load_devices()


def _tables(device: dict, pages: dict[str, str]) -> dict:
    return {
        page: parse_tables(render_page(device, path)) for page, path in pages.items()
    }


class FakeClient(StiebelEltronScrapingClient):
    """Client serving fixture pages instead of doing HTTP."""

    def __init__(self, device: dict, failing: set[str] | None = None) -> None:
        super().__init__(host="isg.invalid", session=None)  # type: ignore[arg-type]
        self.device = device
        self.failing = failing or set()
        self.requested: list[str] = []

    async def _api_wrapper(self, method: str, url: str, form=None):
        path = url.split("isg.invalid", 1)[1]
        self.requested.append(path)
        if path in self.failing or "*" in self.failing:
            raise StiebelEltronScrapingClientCommunicationError("timeout")
        return render_page(self.device, path)


class DiscoverPagesTests(TestCase):
    """Menu ids differ between controller generations."""

    def test_wpm4(self) -> None:
        device = DEVICES["wpm4_wpe_i_isgweb"]
        pages = discover_pages(render_page(device, "?s=1,0"))
        self.assertEqual(
            pages,
            {
                PAGE_INFO_SYSTEM: "/?s=1,0",
                PAGE_INFO_HEATPUMP: "/?s=1,1",
                PAGE_DIAGNOSIS_SYSTEM_STATUS: "/?s=2,0",
                PAGE_DIAGNOSIS_HEAT_PUMP_STATUS: "/?s=2,2",
                PAGE_DIAGNOSIS_ANALYSIS: "/?s=2,4",
                "diagnosis_system": "/?s=2,7",
                "energy_balance": "/?s=1,8",
                "messages": "/?s=2,9",
            },
        )

    def test_wpm3i_uses_other_ids_and_skips_missing_pages(self) -> None:
        device = DEVICES["wpm3i_isgweb"]
        pages = discover_pages(render_page(device, "?s=1,0"))
        self.assertEqual(pages[PAGE_INFO_HEATPUMP], "/?s=1,2")
        self.assertEqual(pages[PAGE_DIAGNOSIS_SYSTEM_STATUS], "/?s=2,0")
        self.assertNotIn(PAGE_DIAGNOSIS_HEAT_PUMP_STATUS, pages)
        self.assertNotIn(PAGE_DIAGNOSIS_ANALYSIS, pages)

    def test_no_menu_falls_back_to_defaults(self) -> None:
        pages = discover_pages("<html><body>nothing</body></html>")
        self.assertEqual(pages[PAGE_INFO_HEATPUMP], "/?s=1,1")


class ParseTests(TestCase):
    """Low level parsing."""

    def test_parse_number(self) -> None:
        self.assertEqual(parse_number("-12,3°C"), (-12.3, "°C"))
        self.assertEqual(parse_number("0Hz"), (0.0, "Hz"))
        self.assertEqual(parse_number("27,9l/min"), (27.9, "l/min"))
        self.assertEqual(parse_number("102,4"), (102.4, ""))
        self.assertEqual(parse_number("Aus"), (None, ""))
        self.assertEqual(parse_number(True), (None, ""))
        self.assertEqual(parse_number(None), (None, ""))

    def test_empty_and_icon_tables(self) -> None:
        device = DEVICES["wpm3i_isgweb"]
        tables = parse_tables(render_page(device, "?s=2,0"))
        self.assertNotIn("BETRIEBSSTATUS", tables)  # empty table is dropped
        self.assertIs(tables["STATUS"]["HEIZKREISPUMPE"], True)
        self.assertEqual(tables["RESTSTILLSTAND"]["RESTSTILLSTAND"], "11min")

    def test_labels_are_unique_per_page_and_table(self) -> None:
        keys = [d.key for d in SENSOR_DESCRIPTIONS]
        self.assertEqual(len(keys), len(set(keys)))


class ProcessValueTests(TestCase):
    """Values resolved from real captures."""

    def test_wpe_i_brine_heat_pump_idle(self) -> None:
        device = DEVICES["wpm4_wpe_i_isgweb"]
        pages = discover_pages(render_page(device, "?s=1,0"))
        values = extract_values(_tables(device, pages))

        self.assertEqual(values["compressor_speed_actual"], 0.0)
        self.assertEqual(values["compressor_speed_target"], 0.0)
        self.assertEqual(values["source_flow_temperature"], 15.1)
        self.assertEqual(values["source_return_temperature"], 16.4)
        self.assertEqual(values["source_pump_power"], 0.0)
        self.assertEqual(values["source_pressure"], 2.2)
        self.assertEqual(values["hp_flow_temperature"], 21.6)
        self.assertEqual(values["hp_return_temperature"], 22.1)
        self.assertEqual(values["inverter_voltage"], 214.7)
        self.assertEqual(values["total_dhw_heating_energy"], 6190.0)
        self.assertEqual(values["dhw_heating_energy"], 13.217)
        self.assertEqual(values["runtime_passive_cooling"], 5489.0)
        self.assertEqual(values["return_temperature_actual"], 22.0)
        self.assertEqual(values["heating_volume_flow"], 7.94)
        self.assertEqual(values["superheat_actual"], 9.4)
        self.assertEqual(values["remaining_standstill"], 0.0)
        # air-source-only rows are absent, not zero
        self.assertNotIn("fan_power", values)
        self.assertNotIn("defrost_starts", values)

    def test_wpl_air_heat_pump_running(self) -> None:
        device = DEVICES["wpm4_wpl25_isgconnect"]
        pages = discover_pages(render_page(device, "?s=1,0"))
        values = extract_values(_tables(device, pages))

        self.assertEqual(values["compressor_speed_actual"], 50.0)
        self.assertEqual(values["fan_power"], 40.0)
        self.assertEqual(values["medium_pressure"], 16.85)
        self.assertEqual(values["inverter_power"], 1.5)
        self.assertEqual(values["defrost_starts"], 1809.0)
        self.assertEqual(values["runtime_defrost"], 106.0)
        self.assertEqual(values["buffer_temperature"], 45.0)
        # running inverter does not show its current on this unit
        self.assertNotIn("inverter_current", values)
        self.assertNotIn("source_flow_temperature", values)

    def test_wpm3i(self) -> None:
        device = DEVICES["wpm3i_isgweb"]
        pages = discover_pages(render_page(device, "?s=1,0"))
        values = extract_values(_tables(device, pages))

        self.assertEqual(values["source_temperature"], 13.7)
        self.assertEqual(values["source_pressure"], 1.16)
        self.assertEqual(values["return_temperature_actual"], 41.6)
        self.assertEqual(values["runtime_heating"], 9485.0)
        self.assertEqual(values["remaining_standstill"], 11.0)
        self.assertNotIn("compressor_speed_actual", values)


class FetchAllTests(TestCase):
    """End-to-end over the scraping client with fixture pages."""

    def test_wpm3i_existing_energy_sensors_work(self) -> None:
        """Lower-case 'kWh' and the ?s=1,2 page id used to break these."""
        client = FakeClient(DEVICES["wpm3i_isgweb"])
        result = asyncio.run(client.async_fetch_all())
        self.assertEqual(result[HEATING_KEY], 174.003)
        self.assertEqual(result[TOTAL_HEATING_KEY], 196632.0)
        self.assertNotIn("/?s=2,2", client.requested)

    def test_failing_page_only_drops_its_values(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb"], failing={"/?s=2,4"})
        result = asyncio.run(client.async_fetch_all())
        self.assertEqual(result["source_flow_temperature"], 15.1)
        self.assertNotIn("superheat_actual", result)

    def test_all_pages_failing_raises(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb"], failing={"*"})
        with self.assertRaises(StiebelEltronScrapingClientCommunicationError):
            asyncio.run(client.async_fetch_all())

    def test_each_page_fetched_once(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb"])
        asyncio.run(client.async_fetch_all())
        requested = client.requested[1:]  # first request is menu discovery
        self.assertEqual(len(requested), len(set(requested)))


class TranslationAndLabelTests(TestCase):
    """Language mapping and entity name translations."""

    def test_every_value_has_labels_and_translations(self) -> None:
        import json  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        from custom_components.stiebel_eltron_isg.http.isg_labels import (  # noqa: PLC0415
            ROW_LABELS,
            SUPPORTED_LANGUAGES,
            TABLE_LABELS,
        )

        base = Path(__file__).parents[2] / "custom_components/stiebel_eltron_isg"
        for description in SENSOR_DESCRIPTIONS:
            if description.value_fn is not None:
                continue  # not a labelled row
            self.assertIn(description.key, ROW_LABELS)
            if description.table:
                self.assertIn(description.table, TABLE_LABELS)
            for labels in ROW_LABELS[description.key]:
                self.assertIn(labels, SUPPORTED_LANGUAGES)
        for lang in ("en", "de", "nl", "fr"):
            names = json.loads(
                (base / "translations" / f"{lang}.json").read_text(encoding="utf-8")
            )["entity"]["sensor"]
            for description in SENSOR_DESCRIPTIONS:
                with self.subTest(lang=lang, key=description.key):
                    self.assertTrue(names[description.translation_key]["name"])

    def test_detect_language_and_unknown_labels(self) -> None:
        from custom_components.stiebel_eltron_isg.http.isg_values import (  # noqa: PLC0415
            detect_language,
            unknown_labels,
        )

        device = DEVICES["wpm4_wpe_i_isgweb"]
        self.assertEqual(detect_language(render_page(device, "?s=1,0")), "DEUTSCH")
        pages = discover_pages(render_page(device, "?s=1,0"))
        unknown = unknown_labels(_tables(device, pages))
        # values we deliberately do not expose are reported, known ones not
        self.assertIn(
            "P-FAKTOR", unknown[PAGE_DIAGNOSIS_ANALYSIS]["ANALYSE WÄRMEPUMPE"]
        )
        self.assertNotIn("PROZESSDATEN", unknown.get(PAGE_INFO_HEATPUMP, {}))

    def test_other_language_labels_are_used_as_fallback(self) -> None:
        tables = {PAGE_INFO_HEATPUMP: {"AMOUNT OF HEAT": {"VD DHW TOTAL": "1,5MWh"}}}
        values = extract_values(tables, "ENGLISH")
        self.assertEqual(values["total_dhw_heating_energy"], 1500.0)
        values = extract_values(tables, "ITALIANO")
        self.assertEqual(values["total_dhw_heating_energy"], 1500.0)


class DiagnosticsScrubTests(TestCase):
    """Installation identifiers must never appear in diagnostics."""

    def test_mac_and_serial_are_removed(self) -> None:
        from custom_components.stiebel_eltron_isg.diagnostics import REDACTED, _scrub  # noqa: PLC0415

        data = {
            "tables": {
                "SYSTEM": {"SERIENNUMMER": "12345678", "MAC": "00:1A:2B:3C:4D:5E"}
            },
            "text": ["eth0 00-1a-2b-3c-4d-5e up"],
            "value": 21.5,
        }
        scrubbed = _scrub(data)
        self.assertEqual(scrubbed["tables"]["SYSTEM"]["SERIENNUMMER"], REDACTED)
        self.assertEqual(scrubbed["tables"]["SYSTEM"]["MAC"], REDACTED)
        self.assertEqual(scrubbed["text"], [f"eth0 {REDACTED} up"])
        self.assertEqual(scrubbed["value"], 21.5)


class WplATests(TestCase):
    """WPL-A on ISG web and ISG connect label the fan differently."""

    def test_fan_label_variants_and_new_values(self) -> None:
        for name, fan in (
            ("wpm4_wpla07_isgweb", 61.0),
            ("wpm4_wpla05_isgconnect", 53.0),
        ):
            device = DEVICES[name]
            tables = {PAGE_INFO_HEATPUMP: parse_tables(render_page(device, "?s=1,1"))}
            values = extract_values(tables, "DEUTSCH")
            with self.subTest(name):
                self.assertEqual(values["fan_power"], fan)
                self.assertEqual(values["defrost_duration"], 4.0)
                self.assertIn("evaporator_inlet_temperature", values)
                self.assertIn("expansion_valve_inlet_temperature", values)
                self.assertNotIn("dhw_heating_energy", values)


class LanguageFallbackTests(TestCase):
    """Firmware without language selector (issue #70) sets <html lang>."""

    def test_html_lang_attribute(self) -> None:
        from custom_components.stiebel_eltron_isg.http.isg_values import detect_language  # noqa: PLC0415

        html = '<html lang="de"><body><table class="info"></table></body></html>'
        self.assertEqual(detect_language(html), "DEUTSCH")
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb"])
        self.assertEqual(client._language_of(html), "DEUTSCH")
        self.assertIsNone(detect_language("<html><body></body></html>"))


class OriginalSensorTranslationTests(TestCase):
    """All entities, also the original ones, have translated names."""

    def test_all_descriptions_translated(self) -> None:
        import json  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415

        from custom_components.stiebel_eltron_isg.http.isg_values import (  # noqa: PLC0415
            BINARY_SENSOR_DESCRIPTIONS,
        )

        base = Path(__file__).parents[2] / "custom_components/stiebel_eltron_isg"
        for lang in ("en", "de", "nl", "fr"):
            entity = json.loads(
                (base / "translations" / f"{lang}.json").read_text(encoding="utf-8")
            )["entity"]
            for platform, descriptions in (
                ("sensor", SENSOR_DESCRIPTIONS),
                ("binary_sensor", BINARY_SENSOR_DESCRIPTIONS),
            ):
                for d in descriptions:
                    with self.subTest(lang=lang, key=d.key):
                        self.assertNotIsInstance(d.name, str)
                        self.assertTrue(entity[platform][d.translation_key]["name"])


class LanguageCaptureTests(TestCase):
    """Real English (ISG web) and French (ISG connect) captures."""

    def _values(self, name: str) -> tuple[dict, dict]:
        device = DEVICES[name]
        client = FakeClient(device)
        result = asyncio.run(client.async_fetch_all())
        pages = discover_pages(render_page(device, "?s=1,0"))
        return result, pages

    def test_english(self) -> None:
        result, pages = self._values("wpm4_wpla07_isgweb_en")
        self.assertEqual(pages[PAGE_DIAGNOSIS_ANALYSIS], "/?s=2,4")
        self.assertEqual(result["compressor_speed_actual"], 50.0)
        self.assertEqual(result["fan_power"], 62.0)
        self.assertEqual(result["hp_return_temperature"], 26.5)
        self.assertEqual(result["defrost_starts"], 3570.0)
        self.assertEqual(result["superheat_actual"], 13.6)
        self.assertEqual(result[HEATING_KEY], 34.66)

    def test_french_fixes_issue_93(self) -> None:
        result, pages = self._values("wpm4_wpla05_isgconnect_fr")
        self.assertEqual(pages[PAGE_DIAGNOSIS_ANALYSIS], "/?s=2,4")
        self.assertEqual(result["compressor_speed_target"], 27.0)
        self.assertEqual(result["inverter_power"], 0.6)
        self.assertEqual(result["runtime_heating"], 2700.0)
        self.assertEqual(result["superheat_actual"], 8.8)
        # power consumption counters were not found with the old FR labels
        self.assertEqual(result[HEATING_KEY], 30.1)
        self.assertEqual(result[TOTAL_HEATING_KEY], 11132.0)
        from custom_components.stiebel_eltron_isg.http.const import (  # noqa: PLC0415
            POWER_CONSUMPTION_KEY,
            TOTAL_POWER_CONSUMPTION_KEY,
        )

        self.assertEqual(result[POWER_CONSUMPTION_KEY], 6.166)
        self.assertEqual(result[TOTAL_POWER_CONSUMPTION_KEY], 2115.0)


class DutchTests(TestCase):
    """Dutch ISG connect: process values, original sensors and version."""

    def test_dutch(self) -> None:
        from custom_components.stiebel_eltron_isg.http.const import (  # noqa: PLC0415
            DHW_TEMPERATURE_KEY,
            OUTSIDE_TEMPERATURE_KEY,
            TOTAL_POWER_CONSUMPTION_KEY,
        )

        device = DEVICES["wpm4_wpl25_isgconnect_nl"]
        client = FakeClient(device)
        result = asyncio.run(client.async_fetch_all())
        self.assertEqual(result["medium_pressure"], 8.19)
        self.assertEqual(result["hot_gas_temperature"], 75.8)
        self.assertEqual(result["defrost_starts"], 1811.0)
        self.assertEqual(result["remaining_standstill"], 5.0)
        self.assertEqual(result["total_dhw_heating_energy"], 13657.0)
        self.assertEqual(result["subcooling_condenser"], 2.3)
        self.assertEqual(result[OUTSIDE_TEMPERATURE_KEY], 5.2)
        self.assertEqual(result[DHW_TEMPERATURE_KEY], 39.5)
        self.assertEqual(result[TOTAL_POWER_CONSUMPTION_KEY], 22231.0)
        # ISG connect prints the versions in English whatever the UI language
        self.assertEqual(client.versions()["sw_version"], "1.6.6")

    def test_french_status_page(self) -> None:
        device = DEVICES["wpm4_wpla05_isgconnect_fr"]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertEqual(result["remaining_standstill"], 0.0)


class LoginTests(TestCase):
    """ISG protected by a login (PHP session after posting the login form)."""

    LOGIN_PAGE = (
        "<html><head><title>STIEBEL ELTRON Reglersteuerung</title></head><body>"
        '<form id="werte" method="POST"><div id="loginscreen">'
        '<input type="hidden" name="make" value="send">'
        '<input type="text" name="user"><input type="password" name="pass">'
        "</div></form></body></html>"
    )

    class _LoginClient(FakeClient):
        def __init__(self, device: dict, **kwargs: str) -> None:
            super().__init__(device)
            self._username = kwargs.get("username")
            self._password = kwargs.get("password")
            self.logged_in = False
            self.posts: list[dict] = []

        async def _api_wrapper(self, method: str, url: str, form=None):
            if method == "POST":
                self.posts.append(form)
                self.logged_in = form == {"make": "send", "user": "u", "pass": "p"}
                return LoginTests.LOGIN_PAGE
            if not self.logged_in:
                return LoginTests.LOGIN_PAGE
            return await super()._api_wrapper(method, url, form)

    def test_logs_in_once_and_reads_values(self) -> None:
        client = self._LoginClient(
            DEVICES["wpm4_wpe_i_isgweb"], username="u", password="p"
        )
        result = asyncio.run(client.async_fetch_all())
        self.assertEqual(result["source_flow_temperature"], 15.1)
        self.assertEqual(len(client.posts), 1)

    def test_wrong_password(self) -> None:
        from custom_components.stiebel_eltron_isg.http.scraper import (  # noqa: PLC0415
            StiebelEltronScrapingClientAuthenticationError,
        )

        client = self._LoginClient(
            DEVICES["wpm4_wpe_i_isgweb"], username="u", password="wrong"
        )
        with self.assertRaises(StiebelEltronScrapingClientAuthenticationError):
            asyncio.run(client.async_fetch_all())

    def test_no_credentials(self) -> None:
        from custom_components.stiebel_eltron_isg.http.scraper import (  # noqa: PLC0415
            StiebelEltronScrapingClientAuthenticationError,
        )

        client = self._LoginClient(DEVICES["wpm4_wpe_i_isgweb"])
        with self.assertRaises(StiebelEltronScrapingClientAuthenticationError):
            asyncio.run(client.async_fetch_all())
        self.assertEqual(client.posts, [])


class VersionTests(TestCase):
    """ISG and heat pump manager software from Diagnosis > System."""

    def test_versions(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb"])
        asyncio.run(client.async_fetch_all())
        versions = client.versions()
        self.assertEqual(
            versions, {"sw_version": "12.2.3", "hw_version": "WPM 449.11 · WP 445.3"}
        )

    def test_dutch_controller_version(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpl25_isgconnect_nl"])
        asyncio.run(client.async_fetch_all())
        versions = client.versions()
        self.assertEqual(versions["hw_version"], "WPM 449.11")
        self.assertEqual(versions["sw_version"], "1.6.6")


class BinaryStatusTests(TestCase):
    """Status items: off when the page was read but the item is not listed."""

    def test_off_and_unknown(self) -> None:
        device = DEVICES["wpm4_wpe_i_isgweb"]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertIs(result["compressor_status"], False)
        self.assertIs(result["defrost_status"], False)
        wpm3i = asyncio.run(FakeClient(DEVICES["wpm3i_isgweb"]).async_fetch_all())
        # WPM 3i: no heat pump status page, the system status page lists it
        self.assertIs(wpm3i["compressor_status"], False)


class Wpm3iSystemPageTests(TestCase):
    """WPM 3i has Diagnosis > System at ?s=2,1."""

    def test_system_page(self) -> None:
        pages = discover_pages(render_page(DEVICES["wpm3i_isgweb"], "?s=1,0"))
        self.assertEqual(pages["diagnosis_system"], "/?s=2,1")


class BootTests(TestCase):
    """A booting ISG or heat pump manager shows incomplete pages."""

    def test_menu_read_again_until_complete(self) -> None:
        # WPM 3i: menu not readable at first, the WPM4 defaults are used
        client = FakeClient(DEVICES["wpm3i_isgweb"], failing={"/?s=1,0"})
        asyncio.run(client.async_fetch_all())
        self.assertEqual(client.pages[PAGE_INFO_HEATPUMP], "/?s=1,1")
        # menu readable again: the real page ids are used from now on
        client.failing = set()
        result = asyncio.run(client.async_fetch_all())
        self.assertEqual(client.pages[PAGE_INFO_HEATPUMP], "/?s=1,2")
        self.assertTrue(result)
        client.requested.clear()
        asyncio.run(client.async_fetch_all())
        self.assertEqual(client.requested.count("/?s=1,0"), 1)  # no extra read

    def test_incomplete_isg_version_is_unknown(self) -> None:
        from custom_components.stiebel_eltron_isg.http.isg_values import extract_version  # noqa: PLC0415

        tables = {"ISG": {"HAUPTVERSIONSNUMMER": "12", "NEBENVERSIONSNUMMER": "2"}}
        self.assertIsNone(extract_version(tables, "DEUTSCH"))


def _fast(keys: set[str]) -> set[str]:
    """Keys of values on the polled pages (the language captures lack the rest)."""
    from custom_components.stiebel_eltron_isg.http.isg_values import (  # noqa: PLC0415
        ALL_DESCRIPTIONS,
        SLOW_PAGES,
    )

    slow = {d.key for d in ALL_DESCRIPTIONS if set(d.pages) <= SLOW_PAGES}
    return keys - slow


class EnglishBrineTests(TestCase):
    """English labels of the rows only brine heat pumps show."""

    def test_english_matches_german(self) -> None:
        german = asyncio.run(FakeClient(DEVICES["wpm4_wpe_i_isgweb"]).async_fetch_all())
        english = asyncio.run(
            FakeClient(DEVICES["wpm4_wpe_i_isgweb_en"]).async_fetch_all()
        )
        self.assertEqual(_fast(set(english)), _fast(set(german)))
        self.assertEqual(english["source_pump_power"], 31.0)
        self.assertEqual(english["remaining_standstill"], 0.0)
        self.assertEqual(english["heating_volume_flow"], 13.15)
        self.assertEqual(english["dhw_temperature"], 44.9)

    def test_french_isg_web_matches_german(self) -> None:
        german = asyncio.run(FakeClient(DEVICES["wpm4_wpe_i_isgweb"]).async_fetch_all())
        french = asyncio.run(
            FakeClient(DEVICES["wpm4_wpe_i_isgweb_fr"]).async_fetch_all()
        )
        self.assertEqual(_fast(set(french)), _fast(set(german)))
        # ISG web: "COMP. CHAUFFAGE JOUR", ISG connect: "COMP. CHAUFF. JOUR"
        self.assertEqual(french["heating_energy"], 25.734)
        self.assertEqual(french["power_consumption"], 2.057)
        self.assertEqual(french["target_dhw_temperature"], 46.0)

    def test_dutch_matches_german(self) -> None:
        german = asyncio.run(FakeClient(DEVICES["wpm4_wpe_i_isgweb"]).async_fetch_all())
        dutch = asyncio.run(
            FakeClient(DEVICES["wpm4_wpe_i_isgweb_nl"]).async_fetch_all()
        )
        self.assertEqual(_fast(set(dutch)), _fast(set(german)))
        self.assertEqual(dutch["source_pump_power"], 27.0)
        self.assertEqual(dutch["heating_volume_flow"], 13.15)
        self.assertEqual(dutch["superheat_actual"], 12.7)


class RunningAndSlowPageTests(TestCase):
    """Status items, energy balance, components and message list (live capture)."""

    def test_values(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb_running"])
        result = asyncio.run(client.async_fetch_all())
        for key in (
            "heating_mode",
            "heating_circuit_1_pump",
            "buffer_charging_pump_1",
            "source_pump",
            "inverter_power_supply",
            "passive_cooling_valve",
            "compressor_status",
            "can_status",
        ):
            self.assertIs(result[key], True, key)
        self.assertIs(result["sg_ready_input_1"], False)
        self.assertIs(result["sg_ready_state"], False)
        self.assertEqual(
            result["active_status"],
            "Heizkreis 1 Pumpe, Heizen, Verdichter, Pufferladepumpe 1, "
            "Quellenpumpe, Netzversorgung Inverter, Wärmequellenpumpe, "
            "Passivkühlventil Heizen",
        )
        self.assertEqual(result["heat_heating_12m"], 4669.0)
        self.assertEqual(result["consumption_dhw_12m"], 524.0)
        self.assertEqual(result["efficiency_heating_12m"], 10.0)
        self.assertEqual(
            result["last_message"],
            "16.04.2024 16:46 - 50003: Meldung X-0003 mehrfach aufgetreten, "
            "Wärmepumpe verriegelt (Ursache beheben, Reset am WPM)",
        )
        self.assertEqual(result["message_count"], 2.0)
        self.assertEqual(
            client.versions(),
            {
                "sw_version": "12.2.3",
                "hw_version": "WPM 449.11 · WP 445.3 · FES 502.6 · FET 501.3",
            },
        )

    def test_slow_pages_read_every_few_minutes(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb_running"])
        asyncio.run(client.async_fetch_all())
        client.requested.clear()
        result = asyncio.run(client.async_fetch_all())
        self.assertNotIn("/?s=2,7", client.requested)
        self.assertNotIn("/?s=1,8", client.requested)
        self.assertIn("can_status", result)  # kept from last read
        client._slow_read_at = -1e9
        client.requested.clear()
        asyncio.run(client.async_fetch_all())
        self.assertIn("/?s=2,7", client.requested)


class CanFaultTests(TestCase):
    """A CAN fault keeps the "on" icon, only the label says so."""

    def test_fault_is_detected(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_running"])
        device["pages"]["?s=2,7"][-1] = ["CAN Status", [["STÖRUNG", "IMG:on"]]]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertIs(result["can_status"], False)

    def test_french_heating_circuit_pump(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpla05_isgconnect_fr"])
        device["pages"]["?s=2,0"] = [
            ["ETAT INSTALLATION", [["CIRCULATEUR CHAUFF 1", "IMG:on"]]]
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertIs(result["heating_circuit_1_pump"], True)


class Wpm3iDhwTests(TestCase):
    """WPM 3i status items while heating DHW (labels from a WPF 16)."""

    def test_dhw_mode(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm3i_isgweb"])
        on = "IMG:on"
        device["pages"]["?s=2,0"] = [
            ["BETRIEBSSTATUS", [["HEIZKREIS 1 PUMPE", on], ["WARMWASSERBETRIEB", on]]],
            [
                "STATUS",
                [
                    ["VERDICHTER", on],
                    ["QUELLENPUMPE", on],
                    ["PUFFERLADEPUMPE", on],
                    ["WARMWASSERVENTIL", on],
                ],
            ],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        for key in (
            "dhw_mode",
            "dhw_valve",
            "compressor_status",
            "source_pump",
            "buffer_charging_pump_1",
            "heating_circuit_1_pump",
        ):
            self.assertIs(result[key], True, key)
        self.assertIs(result["heating_mode"], False)


class EnglishEnergyBalanceTests(TestCase):
    """The English energy balance writes its periods with an en dash."""

    def test_english(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_running"])
        device["_language"] = "ENGLISH"
        dash = "\u2013"
        device["pages"]["?s=1,8"] = [
            ["AMOUNT OF HEAT", [[f"HEATING 1{dash}12 M", "4,669MWh"]]],
            ["POWER CONSUMPTION", [[f"HEATING 1{dash}12 M", "0,463MWh"]]],
            ["EFFICIENCY", [[f"DHW 1{dash}24 h", "0,00"]]],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertEqual(result["heat_heating_12m"], 4669.0)
        self.assertEqual(result["consumption_heating_12m"], 463.0)
        self.assertEqual(result["efficiency_dhw_24h"], 0.0)


class Wpm3iTranslatedTests(TestCase):
    """WPM 3i (WPF 16) with Dutch and English pages."""

    def test_dutch(self) -> None:
        self._check(
            "wpm3i_isgweb_nl",
            flow=39.6,
            ret=44.7,
            dhw=44.1,
            sg_ready=False,
        )

    def test_english(self) -> None:
        self._check("wpm3i_isgweb_en", flow=39.4, ret=43.2, dhw=44.7, sg_ready=False)

    def test_french(self) -> None:
        self._check("wpm3i_isgweb_fr", flow=40.0, ret=45.4, dhw=44.2, sg_ready=False)

    def _check(
        self, name: str, flow: float, ret: float, dhw: float, *, sg_ready: bool
    ) -> None:
        result = asyncio.run(FakeClient(DEVICES[name]).async_fetch_all())
        expected = {
            "flow_temperature": flow,
            "target_flow_temperature": 45.2,
            "return_temperature_actual": ret,
            "dhw_temperature": dhw,
            "target_dhw_temperature": 46.4,
            "source_temperature": 7.5,
            "source_pressure": 1.17,
            "remaining_standstill": 0.0,
            "compressor_starts": 46899.0,
        }
        for key, value in expected.items():
            self.assertEqual(result.get(key), value, key)
        self.assertIs(result["sg_ready_state"], sg_ready)
        for key in (
            "compressor_status",
            "dhw_mode",
            "dhw_valve",
            "source_pump",
            "buffer_charging_pump_1",
            "heating_circuit_1_pump",
        ):
            self.assertIs(result.get(key), True, key)
        self.assertIs(result.get("can_status"), True)


class FrenchEnergyBalanceTests(TestCase):
    """French energy balance (WPE-I, ISG web)."""

    def test_french(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_running"])
        device["_language"] = "FRANÇAIS"
        device["pages"]["?s=1,8"] = [
            ["QUANTITE DE CHALEUR", [["CHAUFFAGE 1-12 M", "4,669MWh"]]],
            [
                "CONSOMMATION D\u2019ÉLECTRICITÉ",
                [["EAU CHAUDE SANITAIRE 13-24 M", "0,440MWh"]],
            ],
            ["EFFICACITÉ", [["CHAUFFAGE 1-24 h", "8,88"]]],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertEqual(result["heat_heating_12m"], 4669.0)
        self.assertEqual(result["consumption_dhw_prev_12m"], 440.0)
        self.assertEqual(result["efficiency_heating_24h"], 8.88)


class DutchEnergyBalanceTests(TestCase):
    """Dutch energy balance (WPE-I, ISG web)."""

    def test_dutch(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_running"])
        device["_language"] = "NEDERLANDS"
        device["pages"]["?s=1,8"] = [
            ["WARMTEHOEVEELHEID", [["VERWARMEN 1-12 M", "4,669MWh"]]],
            ["STROOMVERBRUIK", [["WARM WATER 13-24 M", "0,440MWh"]]],
            ["EFFICIËNTIE", [["VERWARMEN 1-24 h", "8,88"]]],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertEqual(result["heat_heating_12m"], 4669.0)
        self.assertEqual(result["consumption_dhw_prev_12m"], 440.0)
        self.assertEqual(result["efficiency_heating_24h"], 8.88)


class FrenchZeTests(TestCase):
    """French intermediate injection values (WPL 25, ISG connect)."""

    def test_french(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpla05_isgconnect_fr"])
        device["pages"]["?s=2,4"] = [
            [
                "ANALYSE PAC",
                [
                    ["CONS SURCH ASP C-INJ INT", "8,0K"],
                    ["SURCH REEL ASP. C-INJ INT", "31,4K"],
                    ["DEG. OUV. DET. INJ. INTER", "7,5%"],
                ],
            ]
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertEqual(result["superheat_ze_target"], 8.0)
        self.assertEqual(result["superheat_ze_actual"], 31.4)
        self.assertEqual(result["exv_ze_opening"], 7.5)


class DeferredSlowPageTests(TestCase):
    """Setup reads the slow pages with the second update."""

    def test_deferred(self) -> None:
        client = FakeClient(DEVICES["wpm4_wpe_i_isgweb_running"])
        client.defer_slow_pages(30)
        first = asyncio.run(client.async_fetch_all())
        self.assertNotIn("heat_heating_12m", first)
        client.defer_slow_pages(0)
        second = asyncio.run(client.async_fetch_all())
        self.assertIn("heat_heating_12m", second)


class SgReadyTests(TestCase):
    """SG Ready: off while the energy management table shows "Deaktiviert"."""

    def test_on(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm3i_isgweb"])
        page = device["pages"]["?s=1,0"]
        for table in page:
            if table[0] == "ENERGIEMANAGEMENT":
                table[1] = [["Betriebszustand 3", "IMG:on"]]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertIs(result["sg_ready_state"], True)


class Wpm4DhwTests(TestCase):
    """WPM 4 (WPE-I) while heating DHW."""

    def test_dhw(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_running"])
        device["pages"]["?s=2,0"] = [
            [
                "BETRIEBSSTATUS",
                [["HEIZKREIS 1 PUMPE", "IMG:on"], ["WARMWASSERBEREITUNG", "IMG:on"]],
            ],
            ["STATUS", [["WARMWASSERLADEPUMPE", "IMG:on"]]],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertIs(result["dhw_mode"], True)
        self.assertIs(result["dhw_charging_pump"], True)


class OvernightStatusTests(TestCase):
    """Status items seen during a night on four heat pumps."""

    def test_defrost_french_isg_connect(self) -> None:
        import copy  # noqa: PLC0415

        on = "IMG:on"
        device = copy.deepcopy(DEVICES["wpm4_wpla05_isgconnect_fr"])
        device["pages"]["?s=2,0"] = [
            ["BETRIEBSSTATUS", [["HEIZKREIS 1 PUMPE", on], ["HEIZEN", on]]],
        ]
        device["pages"]["?s=2,2"] = [
            [
                "ÉTAT PAC",
                [
                    ["CIRCULATEUR CHAUFF 1", on],
                    ["DEGIVRAGE", on],
                    ["COMPRESSEUR", on],
                    ["VANNE INVERS. CIRC. FRIGO", on],
                ],
            ],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        for key in (
            "defrost_status",
            "heating_mode",
            "compressor_status",
            "reversing_valve",
            "heating_circuit_1_pump",
        ):
            self.assertIs(result.get(key), True, key)

    def test_wpm3i_french_heating(self) -> None:
        import copy  # noqa: PLC0415

        on = "IMG:on"
        device = copy.deepcopy(DEVICES["wpm3i_isgweb_fr"])
        device["pages"]["?s=2,0"] = [
            [
                "ÉTAT DE FONCTIONNEMENT",
                [["CIRCULATEUR CIRC. CHAUFFAGE 1", on], ["CHAUFFAGE", on]],
            ],
            ["ÉTAT", [["CIRCULATEUR CHAUFF", on], ["CIRCULATEUR SOURCE", on]]],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertIs(result["heating_mode"], True)
        self.assertIs(result["heating_circuit_1_pump"], True)
        self.assertIs(result["source_pump"], True)
        self.assertIs(result["dhw_mode"], False)


class Wpm4EnglishDhwTests(TestCase):
    """WPM 4 (WPE-I) while heating DHW, English pages."""

    def test_dhw(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_en"])
        device["pages"]["?s=2,0"] = [
            [
                "OPERATING STATUS",
                [["HEATING CIRCUIT 1 PUMP", "IMG:on"], ["DHW HEATING", "IMG:on"]],
            ],
            ["STATUS", [["DHW CHARGING PUMP", "IMG:on"]]],
        ]
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertIs(result["dhw_mode"], True)
        self.assertIs(result["dhw_charging_pump"], True)


class LastMessageTests(TestCase):
    """The message text is known in German only."""

    def test_other_language_shows_the_number(self) -> None:
        import copy  # noqa: PLC0415

        device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_running"])
        device["_language"] = "ENGLISH"
        result = asyncio.run(FakeClient(device).async_fetch_all())
        self.assertEqual(result["last_message"], "16.04.2024 16:46 - 50003")


class CreateKeysTests(TestCase):
    """Status items created before they were on."""

    def _keys(self, name: str) -> list[str]:
        result = asyncio.run(FakeClient(DEVICES[name]).async_fetch_all())
        return result["_create"]

    def test_brine_heat_pump(self) -> None:
        keys = self._keys("wpm4_wpe_i_isgweb_running")
        for key in ("compressor_status", "heating_mode", "heating_circuit_1_pump"):
            self.assertIn(key, keys)
        self.assertIn("dhw_mode", keys)  # shows a DHW temperature
        self.assertNotIn("defrost_status", keys)  # brine: no defrost counters
        self.assertIn("fault", keys)

    def test_french_air_heat_pump(self) -> None:
        keys = self._keys("wpm4_wpla05_isgconnect_fr")
        self.assertIn("defrost_status", keys)
        self.assertIn("fault", keys)


class FaultTests(TestCase):
    """Fault on the heat pump status page (WPE-I, power section switched off)."""

    def test_fault(self) -> None:
        import copy  # noqa: PLC0415

        for language, fault in (
            ("DEUTSCH", "STÖRUNG"),
            ("ENGLISH", "FAULT"),
            ("NEDERLANDS", "STORING"),
        ):
            device = copy.deepcopy(DEVICES["wpm4_wpe_i_isgweb_running"])
            device["_language"] = language
            device["pages"]["?s=2,2"] = [["STATUS", [[fault, "IMG:on"]]]]
            result = asyncio.run(FakeClient(device).async_fetch_all())
            self.assertIs(result["fault"], True, language)
