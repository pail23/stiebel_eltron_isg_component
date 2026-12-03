"""Tests for the migration of legacy entity unique ids."""

from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
    label_registry as lr,
)
from pystiebeleltron import ControllerModel
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.stiebel_eltron_isg import migration, sensor
from custom_components.stiebel_eltron_isg.const import (
    CIRCULATION_PUMP,
    COMPRESSOR_HEATING,
    COMPRESSOR_HEATING_WATER,
    COOLING_RUNTIME,
    DOMAIN,
    PRODUCED_COOLING_TOTAL,
)
from custom_components.stiebel_eltron_isg.entity import build_unique_id

# The model the mock_get_controller_model fixture reports, and the display name
# the coordinator derives from it.
MODEL_NAME = "Stiebel Eltron WPM_3"

# A key that exists as a sensor for this model, so the entity is provided again
# after the migration.
KEY = "outdoor_temperature"


def _get_device_by_identifier(
    registry: dr.DeviceRegistry,
    identifier: tuple[str, str],
    config_entry_id: str,
) -> dr.DeviceEntry | None:
    """Look up the test device of one config entry by identifier."""
    return registry.async_get_device_by_identifier(identifier, config_entry_id)


@pytest.fixture
def config_entry_with_name() -> MockConfigEntry:
    """Return an entry as it was created before 2026.7, with a configured name."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: "1.1.1.1", CONF_PORT: 502, CONF_NAME: "My Heatpump"},
        entry_id="stiebel_eltron_002",
    )


@pytest.mark.parametrize(
    "legacy_unique_id",
    [
        "stiebel_eltron_001_consumed_cooling_total",
        "stiebel_eltron_isg_Stiebel Eltron_consumed_cooling_total",
    ],
)
async def test_lwz_cooling_total_key_migrates_without_changing_entity_id(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    legacy_unique_id: str,
) -> None:
    """The corrected thermal key keeps the existing entity and its history."""
    mock_config_entry.add_to_hass(hass)
    existing = _register(
        hass, mock_config_entry, legacy_unique_id, "consumed_cooling_total"
    )

    await migration.async_migrate_unique_ids(
        hass, mock_config_entry, ControllerModel.LWZ_x04_SOL
    )

    migrated = er.async_get(hass).async_get(existing.entity_id)
    assert migrated is not None
    assert migrated.unique_id == build_unique_id(
        mock_config_entry, PRODUCED_COOLING_TOTAL
    )
    assert migrated.entity_id == existing.entity_id


async def test_existing_correct_cooling_key_wins_duplicate_without_setup_failure(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A partial earlier migration must not collide with its target unique id."""
    mock_config_entry.add_to_hass(hass)
    old = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, "consumed_cooling_total"),
        "consumed_cooling_total",
    )
    current = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, PRODUCED_COOLING_TOTAL),
        "produced_cooling_total",
    )

    await migration.async_migrate_unique_ids(
        hass, mock_config_entry, ControllerModel.LWZ_x04_SOL
    )

    registry = er.async_get(hass)
    assert registry.async_get(current.entity_id) is not None
    assert registry.async_get(old.entity_id) is not None
    assert registry.async_get(old.entity_id).unique_id == build_unique_id(
        mock_config_entry, "consumed_cooling_total"
    )
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, migration.duplicate_entity_issue_id(mock_config_entry)
        )
        is not None
    )


def _register(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    unique_id: str,
    object_id: str,
    domain: str = "sensor",
) -> er.RegistryEntry:
    """Add an entity to the registry as an earlier release would have."""
    return er.async_get(hass).async_get_or_create(
        domain,
        DOMAIN,
        unique_id,
        config_entry=entry,
        suggested_object_id=object_id,
    )


def test_removes_obsolete_circulation_pump_switch(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The domain change must not leave the old switch in the registry."""
    mock_config_entry.add_to_hass(hass)
    obsolete = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, CIRCULATION_PUMP),
        "circulation_pump",
        domain="switch",
    )

    migration.async_remove_legacy_circulation_pump_switch(
        hass,
        mock_config_entry,
        ControllerModel.WPM_3,
    )

    assert er.async_get(hass).async_get(obsolete.entity_id) is None


def test_circulation_pump_cleanup_leaves_other_switches_untouched(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Only the obsolete entity with the exact unique id is removed."""
    mock_config_entry.add_to_hass(hass)
    other = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, "sg_ready_active"),
        "sg_ready_active",
        domain="switch",
    )

    migration.async_remove_legacy_circulation_pump_switch(
        hass,
        mock_config_entry,
        ControllerModel.WPM_3,
    )

    assert er.async_get(hass).async_get(other.entity_id) is not None


def test_circulation_pump_cleanup_requires_an_exact_legacy_id(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A coincidental key suffix must not make an unrelated switch removable."""
    mock_config_entry.add_to_hass(hass)
    unrelated = _register(
        hass,
        mock_config_entry,
        build_unique_id(
            mock_config_entry,
            f"unrelated_{CIRCULATION_PUMP}",
        ),
        "unrelated_circulation_pump",
        domain="switch",
    )

    migration.async_remove_legacy_circulation_pump_switch(
        hass,
        mock_config_entry,
        ControllerModel.WPM_3,
    )

    assert er.async_get(hass).async_get(unrelated.entity_id) is not None


def test_removes_legacy_duplicate_circulation_pump_switches(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A duplicate left on either historical unique-id scheme is removed."""
    mock_config_entry.add_to_hass(hass)
    current = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, CIRCULATION_PUMP),
        "circulation_pump",
        domain="switch",
    )
    legacy = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_Stiebel Eltron_{CIRCULATION_PUMP}",
        "legacy_circulation_pump",
        domain="switch",
    )
    model_legacy = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_{MODEL_NAME}_{CIRCULATION_PUMP}",
        "model_legacy_circulation_pump",
        domain="switch",
    )

    migration.async_remove_legacy_circulation_pump_switch(
        hass,
        mock_config_entry,
        ControllerModel.WPM_3,
    )

    registry = er.async_get(hass)
    assert registry.async_get(current.entity_id) is None
    assert registry.async_get(legacy.entity_id) is None
    assert registry.async_get(model_legacy.entity_id) is None


async def test_migrates_entities_of_the_configured_name_scheme(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """An installation that has not updated yet keeps every entity id."""
    config_entry_with_name.add_to_hass(hass)
    legacy = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_My Heatpump_{KEY}",
        "stiebel_eltron_isg_outdoor_temperature",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    migrated = er.async_get(hass).async_get(legacy.entity_id)
    assert migrated is not None
    assert migrated.entity_id == "sensor.stiebel_eltron_isg_outdoor_temperature"
    assert migrated.unique_id == f"{config_entry_with_name.entry_id}_{KEY}"


async def test_migrates_entities_of_the_model_name_scheme(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Entities created by 2026.7 itself are migrated as well.

    Their unique id was derived from the detected model, so it is just as
    fragile as the one before it, and migrating both at once means users need
    only a single migration.
    """
    mock_config_entry.add_to_hass(hass)
    legacy = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_{MODEL_NAME}_{KEY}",
        "stiebel_eltron_wpm_3_aussentemperatur",
    )

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    migrated = er.async_get(hass).async_get(legacy.entity_id)
    assert migrated is not None
    assert migrated.entity_id == "sensor.stiebel_eltron_wpm_3_aussentemperatur"
    assert migrated.unique_id == f"{mock_config_entry.entry_id}_{KEY}"


async def test_configured_name_wins_over_the_replacement_entity(
    hass: HomeAssistant,
    config_entry_with_name: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An installation that already updated holds both entities.

    Only one of them can take the new unique id. The older entity wins, because
    dashboards, automations and the recorded history refer to it. The
    replacement keeps its unique id, is no longer provided, and is reported so
    the duplicate does not go unnoticed.
    """
    config_entry_with_name.add_to_hass(hass)
    original = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_My Heatpump_{KEY}",
        "stiebel_eltron_isg_outdoor_temperature",
    )
    replacement = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_{MODEL_NAME}_{KEY}",
        "stiebel_eltron_wpm_3_aussentemperatur",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    assert (
        registry.async_get(original.entity_id).unique_id
        == f"{config_entry_with_name.entry_id}_{KEY}"
    )
    assert (
        registry.async_get(replacement.entity_id).unique_id
        == f"{DOMAIN}_{MODEL_NAME}_{KEY}"
    )
    assert replacement.entity_id in caplog.text
    assert "remain separate" in caplog.text
    assert "merged manually" not in caplog.text

    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"duplicate_entities_{config_entry_with_name.entry_id}"
    )
    assert issue is not None
    assert issue.is_fixable is True
    assert issue.is_persistent is True
    assert issue.issue_domain == DOMAIN
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == "duplicate_entities"
    assert issue.data == {
        "entry_id": config_entry_with_name.entry_id,
        "model_id": ControllerModel.WPM_3.value,
    }
    assert issue.translation_placeholders == {
        "count": "1",
        "entities": replacement.entity_id,
    }


async def test_reload_with_a_leftover_duplicate_does_not_fail(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """The duplicate must not claim a unique id that is already migrated.

    The first run leaves the replacement entity on its old unique id. On the
    next run it is the only entry still matching a legacy prefix, so without
    reserving the ids that are already in use it would try to take the one the
    original entity now holds, and the registry would refuse it with a
    ValueError that keeps the entry from loading.
    """
    config_entry_with_name.add_to_hass(hass)
    original = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_My Heatpump_{KEY}",
        "stiebel_eltron_isg_outdoor_temperature",
    )
    replacement = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_{MODEL_NAME}_{KEY}",
        "stiebel_eltron_wpm_3_aussentemperatur",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()
    await hass.config_entries.async_reload(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    assert config_entry_with_name.state is ConfigEntryState.LOADED
    registry = er.async_get(hass)
    assert (
        registry.async_get(original.entity_id).unique_id
        == f"{config_entry_with_name.entry_id}_{KEY}"
    )
    assert (
        registry.async_get(replacement.entity_id).unique_id
        == f"{DOMAIN}_{MODEL_NAME}_{KEY}"
    )
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"duplicate_entities_{config_entry_with_name.entry_id}"
        )
        is not None
    )


async def test_setup_clears_a_stale_duplicate_entity_repair(
    hass: HomeAssistant,
    config_entry_with_name: MockConfigEntry,
) -> None:
    """A Repair must disappear after every duplicate has been removed."""
    issue_id = f"duplicate_entities_{config_entry_with_name.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        data={
            "entry_id": config_entry_with_name.entry_id,
            "model_id": ControllerModel.WPM_3.value,
        },
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="duplicate_entities",
        translation_placeholders={"count": "1", "entities": "sensor.duplicate"},
    )
    config_entry_with_name.add_to_hass(hass)

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_migrates_the_title_of_an_entry_without_a_configured_name(
    hass: HomeAssistant,
) -> None:
    """An entry without CONF_NAME was named after its title.

    That is the fallback the setup code used before 2026.7, so the migration
    rebuilds the same name rather than assuming CONF_NAME is always there.
    """
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Waermepumpe",
        data={CONF_HOST: "1.1.1.1", CONF_PORT: 502},
        entry_id="stiebel_eltron_004",
    )
    config_entry.add_to_hass(hass)
    legacy = _register(
        hass,
        config_entry,
        f"{DOMAIN}_Waermepumpe_{KEY}",
        "stiebel_eltron_isg_outdoor_temperature",
    )

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    migrated = er.async_get(hass).async_get(legacy.entity_id)
    assert migrated.entity_id == "sensor.stiebel_eltron_isg_outdoor_temperature"
    assert migrated.unique_id == f"{config_entry.entry_id}_{KEY}"


@pytest.mark.parametrize(
    ("configured_name", "legacy_unique_id"),
    [
        # The configured name is a prefix of the model name, so an id of the
        # model scheme matches both and would lose the leading "3_" of its key.
        ("Stiebel Eltron WPM", f"{DOMAIN}_{MODEL_NAME}_{KEY}"),
        # The other way round: the model name is a prefix of the configured
        # name, and an id of the configured name scheme matches both.
        (f"{MODEL_NAME}_Haus", f"{DOMAIN}_{MODEL_NAME}_Haus_{KEY}"),
    ],
)
async def test_overlapping_names_do_not_cut_the_key_short(
    hass: HomeAssistant, configured_name: str, legacy_unique_id: str
) -> None:
    """The prefix the id was built from wins, not the first one that matches.

    Otherwise the key is taken from the wrong prefix, the entity migrates to an
    id no entity description produces, and it is orphaned all over again.
    """
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: "1.1.1.1", CONF_PORT: 502, CONF_NAME: configured_name},
        entry_id="stiebel_eltron_005",
    )
    config_entry.add_to_hass(hass)
    legacy = _register(
        hass, config_entry, legacy_unique_id, "stiebel_eltron_outdoor_temperature"
    )

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    migrated = er.async_get(hass).async_get(legacy.entity_id)
    assert migrated.unique_id == f"{config_entry.entry_id}_{KEY}"
    assert migrated.entity_id == "sensor.stiebel_eltron_outdoor_temperature"


async def test_the_renamed_heater_pressure_key_is_translated(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """The one key 2026.7 renamed has to be translated on the way.

    Keeping the old key would migrate the entity to an id that no entity
    description produces, so it would be orphaned for the second time.
    """
    config_entry_with_name.add_to_hass(hass)
    legacy = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_My Heatpump_heating_pressure",
        "stiebel_eltron_isg_heating_pressure",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    migrated = registry.async_get(legacy.entity_id)
    assert migrated.unique_id == f"{config_entry_with_name.entry_id}_heater_pressure"
    # The entity keeps its original entity id rather than being replaced.
    assert (
        registry.async_get_entity_id(
            "sensor", DOMAIN, f"{config_entry_with_name.entry_id}_heater_pressure"
        )
        == legacy.entity_id
    )


async def test_same_key_in_two_domains_is_not_a_conflict(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """A key shared by two entity domains migrates on both sides.

    The unique id carries no platform, so the same key can appear for a sensor
    and for a number without the two being duplicates of each other.
    """
    config_entry_with_name.add_to_hass(hass)
    legacy_unique_id = f"{DOMAIN}_My Heatpump_{KEY}"
    sensor = _register(
        hass, config_entry_with_name, legacy_unique_id, "outdoor_temperature"
    )
    number = _register(
        hass,
        config_entry_with_name,
        legacy_unique_id,
        "outdoor_temperature",
        domain="number",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    expected = f"{config_entry_with_name.entry_id}_{KEY}"
    assert registry.async_get(sensor.entity_id).unique_id == expected
    assert registry.async_get(number.entity_id).unique_id == expected


async def test_configured_name_equal_to_the_model_name_migrates_once(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A name that already equalled the model name yields a single entity."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: "1.1.1.1", CONF_PORT: 502, CONF_NAME: MODEL_NAME},
        entry_id="stiebel_eltron_003",
    )
    config_entry.add_to_hass(hass)
    legacy = _register(
        hass,
        config_entry,
        f"{DOMAIN}_{MODEL_NAME}_{KEY}",
        "stiebel_eltron_wpm_3_outdoor_temperature",
    )

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    migrated = er.async_get(hass).async_get(legacy.entity_id)
    assert migrated.unique_id == f"{config_entry.entry_id}_{KEY}"
    assert "keep their old unique id" not in caplog.text


async def test_no_identifier_is_derived_from_a_display_name(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """Guard against the mistake this migration exists to repair.

    Deriving an identifier from a name that is allowed to change is what
    orphaned every entity and replaced the device in 2026.7. This fails as soon
    as a name finds its way back into a unique id or a device identifier,
    whichever name it is, so the next rename cannot repeat it.
    """
    config_entry_with_name.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    names = ("My Heatpump", MODEL_NAME, "Stiebel Eltron", config_entry_with_name.title)
    entries = er.async_entries_for_config_entry(
        er.async_get(hass), config_entry_with_name.entry_id
    )
    assert entries
    for entry in entries:
        assert entry.unique_id.startswith(f"{config_entry_with_name.entry_id}_")
        assert not any(name in entry.unique_id for name in names)

    devices = dr.async_entries_for_config_entry(
        dr.async_get(hass), config_entry_with_name.entry_id
    )
    assert devices
    for device in devices:
        assert device.identifiers == {(DOMAIN, config_entry_with_name.entry_id)}


async def test_setup_without_legacy_entities_changes_nothing(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A fresh installation has nothing to migrate."""
    mock_config_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    entries = er.async_entries_for_config_entry(
        er.async_get(hass), mock_config_entry.entry_id
    )
    assert entries
    assert all(
        entry.unique_id.startswith(f"{mock_config_entry.entry_id}_")
        for entry in entries
    )


async def test_a_whole_installation_keeps_every_entity_id(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """A whole installation updating today comes through unchanged.

    This is the reported symptom rather than a single entity, so the whole
    registry is put back into the shape an installation that has not updated
    yet has: every entity of every platform on the legacy scheme, all of them
    on the legacy device, and next to them entries whose key the current
    release no longer produces at all, which is what a real installation
    accumulates over the years. Not one new registry entry may appear.
    """
    config_entry_with_name.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    provided = {
        entry.entity_id: entry.unique_id
        for entry in er.async_entries_for_config_entry(
            registry, config_entry_with_name.entry_id
        )
    }
    assert len(provided) > 50

    assert await hass.config_entries.async_unload(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    legacy_prefix = f"{DOMAIN}_My Heatpump_"
    target_prefix = f"{config_entry_with_name.entry_id}_"
    for entity_id, unique_id in provided.items():
        registry.async_update_entity(
            entity_id,
            new_unique_id=legacy_prefix + unique_id.removeprefix(target_prefix),
        )
    device = _get_device_by_identifier(
        device_registry,
        (DOMAIN, config_entry_with_name.entry_id),
        config_entry_with_name.entry_id,
    )
    device_registry.async_update_device(
        device.id, new_identifiers={(DOMAIN, "My Heatpump")}
    )

    # Entities of an earlier release whose key no longer exists. They cannot
    # become available again, but they must survive the migration untouched
    # rather than break it or collide with anything.
    stale = {
        _register(
            hass,
            config_entry_with_name,
            f"{legacy_prefix}{key}",
            f"stiebel_eltron_isg_{key}",
        ).entity_id: f"{target_prefix}{key}"
        for key in ("retired_sensor", "sensor_of_another_model")
    }

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    after = {
        entry.entity_id: entry.unique_id
        for entry in er.async_entries_for_config_entry(
            registry, config_entry_with_name.entry_id
        )
    }
    assert after == provided | stale
    assert (
        _get_device_by_identifier(
            device_registry,
            (DOMAIN, config_entry_with_name.entry_id),
            config_entry_with_name.entry_id,
        ).id
        == device.id
    )
    assert (
        len(
            dr.async_entries_for_config_entry(
                device_registry, config_entry_with_name.entry_id
            )
        )
        == 1
    )


async def test_the_device_is_renamed_rather_than_replaced(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """The device keeps its id, and with it its area and its automations.

    The device identifier was built from the same display name as the unique
    ids, so without migrating it the update leaves an empty predecessor behind
    and everything that referred to the device id points at it.
    """
    config_entry_with_name.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    device_registry.async_update_device(legacy.id, name_by_user="Waermepumpe Keller")

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    migrated = _get_device_by_identifier(
        device_registry,
        (DOMAIN, config_entry_with_name.entry_id),
        config_entry_with_name.entry_id,
    )
    assert migrated is not None
    assert migrated.id == legacy.id
    assert migrated.name_by_user == "Waermepumpe Keller"
    # No second device is left behind.
    assert (
        _get_device_by_identifier(
            device_registry, (DOMAIN, "My Heatpump"), config_entry_with_name.entry_id
        )
        is None
    )
    assert (
        len(
            dr.async_entries_for_config_entry(
                device_registry, config_entry_with_name.entry_id
            )
        )
        == 1
    )


async def test_a_device_of_another_entry_with_the_same_name_is_left_alone(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """Global identifiers before Home Assistant 2026.8 require an owner check.

    Two installations can carry the same configured name, and only one of them
    can own the device that name produced. Home Assistant sets up every config
    entry of the integration, so both migrations run, and the one that does not
    own the device must not take it over.
    """
    other_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Stiebel Eltron",
        data={CONF_HOST: "2.2.2.2", CONF_PORT: 502, CONF_NAME: "My Heatpump"},
        entry_id="stiebel_eltron_006",
    )
    other_entry.add_to_hass(hass)
    config_entry_with_name.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    foreign = device_registry.async_get_or_create(
        config_entry_id=other_entry.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    still_theirs = device_registry.async_get(foreign.id)
    assert still_theirs is not None
    assert still_theirs.config_entry_id == other_entry.entry_id
    assert (DOMAIN, config_entry_with_name.entry_id) not in still_theirs.identifiers
    # Our own entry got a device of its own rather than adopting theirs.
    ours = _get_device_by_identifier(
        device_registry,
        (DOMAIN, config_entry_with_name.entry_id),
        config_entry_with_name.entry_id,
    )
    assert ours is not None
    assert ours.id != foreign.id


async def test_an_installation_that_already_updated_gets_its_device_back(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """The replacement device is dissolved into the original one.

    Leaving both would keep the original empty, so the area, the name the user
    gave it and every automation that refers to it by device id stay broken
    even though the entities were migrated.
    """
    config_entry_with_name.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    device_registry.async_update_device(legacy.id, name_by_user="Waermepumpe Keller")
    replacement = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name=MODEL_NAME,
    )
    on_replacement = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_{MODEL_NAME}_{KEY}",
        "stiebel_eltron_wpm_3_aussentemperatur",
    )
    er.async_get(hass).async_update_entity(
        on_replacement.entity_id, device_id=replacement.id
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    devices = dr.async_entries_for_config_entry(
        device_registry, config_entry_with_name.entry_id
    )
    assert [device.id for device in devices] == [legacy.id]
    assert devices[0].identifiers == {(DOMAIN, config_entry_with_name.entry_id)}
    assert devices[0].name_by_user == "Waermepumpe Keller"
    # The entity of the dissolved device came along rather than being deleted.
    assert er.async_get(hass).async_get(on_replacement.entity_id).device_id == legacy.id


async def test_a_key_renamed_after_the_migration_is_followed(
    hass: HomeAssistant,
    config_entry_with_name: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A later rename has to reach ids that are already on the new scheme.

    Once an installation is migrated, every id starts with the config entry id.
    A key renamed after that would never be rewritten if only the legacy
    schemes were searched, so the entry in _RENAMED_KEYS would do nothing and
    the entity would be orphaned by the very mechanism meant to prevent it.
    """
    monkeypatch.setitem(migration._RENAMED_KEYS, "outdoor_temperature_of_old", KEY)
    config_entry_with_name.add_to_hass(hass)
    already_migrated = _register(
        hass,
        config_entry_with_name,
        f"{config_entry_with_name.entry_id}_outdoor_temperature_of_old",
        "stiebel_eltron_isg_outdoor_temperature",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    followed = er.async_get(hass).async_get(already_migrated.entity_id)
    assert followed.entity_id == "sensor.stiebel_eltron_isg_outdoor_temperature"
    assert followed.unique_id == f"{config_entry_with_name.entry_id}_{KEY}"


async def test_labels_of_the_replacement_device_are_kept(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """Labels are user intent, and the replacement is removed, so they merge."""
    config_entry_with_name.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    # Since 2026.12 the device registry refuses labels that do not exist.
    keller = lr.async_get(hass).async_create("keller").label_id
    waermepumpe = lr.async_get(hass).async_create("waermepumpe").label_id
    device_registry.async_update_device(legacy.id, labels={keller})
    replacement = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name=MODEL_NAME,
    )
    device_registry.async_update_device(replacement.id, labels={waermepumpe})

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    restored = _get_device_by_identifier(
        device_registry,
        (DOMAIN, config_entry_with_name.entry_id),
        config_entry_with_name.entry_id,
    )
    assert restored.id == legacy.id
    assert restored.labels == {keller, waermepumpe}


async def test_a_disabled_replacement_device_does_not_disable_the_original(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """Disabling the replacement is how one hides the duplicate.

    Adopting that would disable the restored device and every entity on it,
    which is the opposite of what the user meant by it.
    """
    config_entry_with_name.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    replacement = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name=MODEL_NAME,
    )
    device_registry.async_update_device(
        replacement.id, disabled_by=dr.DeviceEntryDisabler.USER
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    restored = _get_device_by_identifier(
        device_registry,
        (DOMAIN, config_entry_with_name.entry_id),
        config_entry_with_name.entry_id,
    )
    assert restored.id == legacy.id
    assert restored.disabled_by is None


async def test_another_entrys_device_with_the_same_identifier_is_left_alone(
    hass: HomeAssistant,
    config_entry_with_name: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only this entry's replacement device is replaced by the migration.

    Home Assistant stores one device per config entry, so another entry can
    hold a device with the same identifier. That device must remain untouched.
    """
    config_entry_with_name.add_to_hass(hass)
    stranger = MockConfigEntry(domain=DOMAIN, title="Something else")
    stranger.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    replacement = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name=MODEL_NAME,
    )
    stranger_replacement = device_registry.async_get_or_create(
        config_entry_id=stranger.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name=MODEL_NAME,
    )
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, config_entry_with_name.entry_id),
            config_entry_with_name.entry_id,
        )
        == replacement
    )
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, config_entry_with_name.entry_id), stranger.entry_id
        )
        == stranger_replacement
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    assert device_registry.async_get(stranger_replacement.id) is not None
    assert device_registry.async_get(legacy.id) is not None
    assert device_registry.async_get(replacement.id) is None
    assert "belongs to" not in caplog.text


async def test_a_disabled_or_customised_entity_keeps_everything(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """Migration touches the unique id and nothing else.

    A registry entry carries what the user did to it, and an installation of
    several years is full of that.
    """
    config_entry_with_name.add_to_hass(hass)
    registry = er.async_get(hass)
    legacy = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_My Heatpump_{KEY}",
        "stiebel_eltron_isg_outdoor_temperature",
    )
    registry.async_update_entity(
        legacy.entity_id,
        name="Temperatur draussen",
        icon="mdi:snowflake",
        disabled_by=er.RegistryEntryDisabler.USER,
        hidden_by=er.RegistryEntryHider.USER,
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    migrated = registry.async_get(legacy.entity_id)
    assert migrated.unique_id == f"{config_entry_with_name.entry_id}_{KEY}"
    assert migrated.name == "Temperatur draussen"
    assert migrated.icon == "mdi:snowflake"
    assert migrated.disabled_by is er.RegistryEntryDisabler.USER
    assert migrated.hidden_by is er.RegistryEntryHider.USER


async def test_an_area_set_after_the_update_is_carried_over(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """What the user set on the replacement is kept where the original is empty."""
    config_entry_with_name.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    replacement = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name=MODEL_NAME,
    )
    # Since 2026.12 the device registry refuses areas that do not exist.
    area = ar.async_get(hass).async_create("Heizungskeller")
    device_registry.async_update_device(
        replacement.id, area_id=area.id, name_by_user="Waermepumpe"
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    restored = _get_device_by_identifier(
        device_registry,
        (DOMAIN, config_entry_with_name.entry_id),
        config_entry_with_name.entry_id,
    )
    assert restored.id == legacy.id
    assert restored.area_id == area.id
    assert restored.name_by_user == "Waermepumpe"


async def test_a_stale_area_or_label_of_the_replacement_is_dropped(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """An area or label that no longer exists must not stop the migration.

    Since 2026.12 the device registry refuses them, and the replacement is
    already removed when its metadata reaches the original.
    """
    config_entry_with_name.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    replacement = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name=MODEL_NAME,
    )
    keller = lr.async_get(hass).async_create("keller").label_id
    on_replacement = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_{MODEL_NAME}_{KEY}",
        "stiebel_eltron_wpm_3_aussentemperatur",
    )
    er.async_get(hass).async_update_entity(
        on_replacement.entity_id, device_id=replacement.id
    )
    # A stored registry can still refer to an area or label that is gone; the
    # registry itself no longer lets one be set, so bypass its check.
    with patch("homeassistant.helpers.device_registry._validate_area_and_labels"):
        device_registry.async_update_device(
            replacement.id,
            area_id="geloeschter_raum",
            labels={keller, "geloeschtes_label"},
        )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    assert config_entry_with_name.state is ConfigEntryState.LOADED
    restored = _get_device_by_identifier(
        device_registry,
        (DOMAIN, config_entry_with_name.entry_id),
        config_entry_with_name.entry_id,
    )
    assert restored.id == legacy.id
    assert restored.area_id is None
    assert restored.labels == {keller}
    assert er.async_get(hass).async_get(on_replacement.entity_id).device_id == legacy.id


async def test_migration_is_idempotent(
    hass: HomeAssistant, config_entry_with_name: MockConfigEntry
) -> None:
    """Reloading an already migrated entry leaves the registry untouched."""
    config_entry_with_name.add_to_hass(hass)
    legacy = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_My Heatpump_{KEY}",
        "stiebel_eltron_isg_outdoor_temperature",
    )

    assert await hass.config_entries.async_setup(config_entry_with_name.entry_id)
    await hass.async_block_till_done()
    await hass.config_entries.async_reload(config_entry_with_name.entry_id)
    await hass.async_block_till_done()

    migrated = er.async_get(hass).async_get(legacy.entity_id)
    assert migrated.entity_id == "sensor.stiebel_eltron_isg_outdoor_temperature"
    assert migrated.unique_id == f"{config_entry_with_name.entry_id}_{KEY}"


def test_removes_unsupported_wpmsystem_runtime_sensors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A WPMsystem must not keep the three sensors it can never serve."""
    mock_config_entry.add_to_hass(hass)
    obsolete = [
        _register(
            hass,
            mock_config_entry,
            build_unique_id(mock_config_entry, key),
            key,
        )
        for key in (COMPRESSOR_HEATING, COMPRESSOR_HEATING_WATER, COOLING_RUNTIME)
    ]

    migration.async_remove_unsupported_wpmsystem_runtime_sensors(
        hass,
        mock_config_entry,
        ControllerModel.WPMsystem,
    )

    registry = er.async_get(hass)
    assert [registry.async_get(entry.entity_id) for entry in obsolete] == [None] * 3


def test_removes_unsupported_runtime_sensors_on_legacy_unique_ids(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """An entry left on either historical unique-id scheme is removed too."""
    mock_config_entry.add_to_hass(hass)
    legacy = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_Stiebel Eltron_{COMPRESSOR_HEATING}",
        "legacy_compressor_heating",
    )
    model_legacy = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_Stiebel Eltron WPMsystem_{COMPRESSOR_HEATING}",
        "model_legacy_compressor_heating",
    )

    migration.async_remove_unsupported_wpmsystem_runtime_sensors(
        hass,
        mock_config_entry,
        ControllerModel.WPMsystem,
    )

    registry = er.async_get(hass)
    assert registry.async_get(legacy.entity_id) is None
    assert registry.async_get(model_legacy.entity_id) is None


def test_runtime_sensor_cleanup_leaves_other_models_untouched(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A WPM 3i answers these registers, so its entities have to survive."""
    mock_config_entry.add_to_hass(hass)
    kept = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, COMPRESSOR_HEATING),
        COMPRESSOR_HEATING,
    )

    migration.async_remove_unsupported_wpmsystem_runtime_sensors(
        hass,
        mock_config_entry,
        ControllerModel.WPM_3i,
    )

    assert er.async_get(hass).async_get(kept.entity_id) is not None


def test_runtime_sensor_cleanup_leaves_unrelated_entities_untouched(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Neither another sensor nor a switch sharing the key may be removed."""
    mock_config_entry.add_to_hass(hass)
    other_sensor = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, KEY),
        KEY,
    )
    same_key_switch = _register(
        hass,
        mock_config_entry,
        build_unique_id(mock_config_entry, COMPRESSOR_HEATING),
        "compressor_heating_switch",
        domain="switch",
    )

    migration.async_remove_unsupported_wpmsystem_runtime_sensors(
        hass,
        mock_config_entry,
        ControllerModel.WPMsystem,
    )

    registry = er.async_get(hass)
    assert registry.async_get(other_sensor.entity_id) is not None
    assert registry.async_get(same_key_switch.entity_id) is not None


def test_removed_runtime_keys_match_the_sensors_wpmsystem_omits() -> None:
    """The cleanup must cover exactly the keys the sensor platform drops."""
    omitted = {description.key for description in sensor.WPM_SENSOR_TYPES} - {
        description.key for description in sensor.WPMSYSTEM_SENSOR_TYPES
    }

    assert set(migration._WPMSYSTEM_UNSUPPORTED_RUNTIME_KEYS) == omitted


def test_runtime_sensor_cleanup_covers_the_configured_name_scheme(
    hass: HomeAssistant,
    config_entry_with_name: MockConfigEntry,
) -> None:
    """The oldest ids were built from the name the user had configured."""
    config_entry_with_name.add_to_hass(hass)
    legacy = _register(
        hass,
        config_entry_with_name,
        f"{DOMAIN}_My Heatpump_{COOLING_RUNTIME}",
        "legacy_cooling_runtime",
    )

    migration.async_remove_unsupported_wpmsystem_runtime_sensors(
        hass,
        config_entry_with_name,
        ControllerModel.WPMsystem,
    )

    assert er.async_get(hass).async_get(legacy.entity_id) is None


def test_runtime_sensor_cleanup_covers_a_previously_detected_model(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A controller swapped for a WPMsystem left ids naming the old model."""
    mock_config_entry.add_to_hass(hass)
    previous_model = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_Stiebel Eltron WPM_3i_{COMPRESSOR_HEATING}",
        "wpm_3i_compressor_heating",
    )

    migration.async_remove_unsupported_wpmsystem_runtime_sensors(
        hass,
        mock_config_entry,
        ControllerModel.WPMsystem,
    )

    assert er.async_get(hass).async_get(previous_model.entity_id) is None


async def test_a_historical_model_id_migrates_without_changing_the_entity_id(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A controller detected as another model before the update is migrated."""
    mock_config_entry.add_to_hass(hass)
    existing = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_Stiebel Eltron WPM_3i_{KEY}",
        "wpm_3i_outdoor_temperature",
    )

    await migration.async_migrate_unique_ids(
        hass, mock_config_entry, ControllerModel.WPMsystem
    )

    migrated = er.async_get(hass).async_get(existing.entity_id)
    assert migrated is not None
    assert migrated.unique_id == f"{mock_config_entry.entry_id}_{KEY}"
    assert migrated.entity_id == existing.entity_id


async def test_current_model_id_wins_over_a_historical_model_id(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The current model outranks an earlier one and the loser is reported."""
    mock_config_entry.add_to_hass(hass)
    historical = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_Stiebel Eltron WPM_3i_{KEY}",
        "wpm_3i_outdoor_temperature",
    )
    current = _register(
        hass,
        mock_config_entry,
        f"{DOMAIN}_Stiebel Eltron WPMsystem_{KEY}",
        "wpmsystem_outdoor_temperature",
    )

    losers = migration.async_get_duplicate_entities(
        hass, mock_config_entry, ControllerModel.WPMsystem
    )
    assert [loser.entity_id for loser in losers] == [historical.entity_id]

    await migration.async_migrate_unique_ids(
        hass, mock_config_entry, ControllerModel.WPMsystem
    )

    registry = er.async_get(hass)
    assert (
        registry.async_get(current.entity_id).unique_id
        == f"{mock_config_entry.entry_id}_{KEY}"
    )
    assert (
        registry.async_get(historical.entity_id).unique_id
        == f"{DOMAIN}_Stiebel Eltron WPM_3i_{KEY}"
    )
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"duplicate_entities_{mock_config_entry.entry_id}"
    )
    assert issue is not None
    assert issue.translation_placeholders == {
        "count": "1",
        "entities": historical.entity_id,
    }


def test_plan_ignores_an_entry_of_no_known_scheme() -> None:
    """A unique id that starts with none of the prefixes is not planned."""
    entry = SimpleNamespace(
        id="1", unique_id="other_outdoor_temperature", domain="sensor"
    )

    planned, losers = migration._plan_migration([entry], ["legacy_"], "target_")

    assert planned == {}
    assert losers == []


async def test_a_replacement_device_of_another_entry_stops_the_migration(
    hass: HomeAssistant,
    config_entry_with_name: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """If the scoped lookup ever returns a foreign device, both stay as they are."""
    config_entry_with_name.add_to_hass(hass)
    stranger = MockConfigEntry(domain=DOMAIN, title="Something else")
    stranger.add_to_hass(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=config_entry_with_name.entry_id,
        identifiers={(DOMAIN, "My Heatpump")},
        name="My Heatpump",
    )
    foreign = device_registry.async_get_or_create(
        config_entry_id=stranger.entry_id,
        identifiers={(DOMAIN, config_entry_with_name.entry_id)},
        name="Theirs",
    )
    monkeypatch.setattr(
        migration,
        "_async_get_device_by_identifier",
        lambda _registry, identifier, _entry_id: (
            legacy if identifier == (DOMAIN, "My Heatpump") else foreign
        ),
    )

    migration.async_migrate_device_identifier(hass, config_entry_with_name)

    assert "belongs to another config entry" in caplog.text
    kept = device_registry.async_get(legacy.id)
    assert kept is not None
    assert kept.identifiers == {(DOMAIN, "My Heatpump")}
    assert kept.config_entry_id == config_entry_with_name.entry_id
    theirs = device_registry.async_get(foreign.id)
    assert theirs is not None
    assert theirs.identifiers == {(DOMAIN, config_entry_with_name.entry_id)}
    assert theirs.config_entry_id == stranger.entry_id
