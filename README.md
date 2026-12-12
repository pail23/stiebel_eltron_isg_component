> **WPM-2 development branch:** [register corrections, scope and validation](#wpm-2--wpl-18-cool-development-support). The upstream release badges below do not describe this branch.

# Stiebel Eltron ISG integration

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![Github Downloads](https://img.shields.io/github/downloads/pail23/stiebel_eltron_isg_component/total)](https://github.com/pail23/stiebel_eltron_isg_component) [![Github Downloads](https://img.shields.io/github/downloads/pail23/stiebel_eltron_isg_component/latest/total)](https://github.com/pail23/stiebel_eltron_isg_component)
[![License][license-shield]](LICENSE)

[![hacs][hacsbadge]][hacs]
![Project Maintenance][maintenance-shield]
[![BuyMeCoffee][buymecoffeebadge]][buymecoffee]

[![Community Forum][forum-shield]][forum]

## What this integration does

This custom integration connects Home Assistant directly to an ISG over the
local Modbus TCP interface. It does not require the Stiebel Eltron cloud or a
Web-Monitoring subscription.

Supported controller families include WPM 3, WPM 3i, WPMsystem, LWZ, LWZ x04
SOL and LWZ R290. The exact entities depend on the controller and the registers
it exposes. They can include temperatures, operating states, energy values,
climate controls, setpoints, operating modes and SG Ready inputs.

Although the integration was created for Stiebel Eltron devices, it can also be
used with compatible Tecalor devices.

For read-only values available on the local Servicewelt pages but not through
Modbus, the separate [Stiebel Eltron HTTP integration](https://github.com/pmq/stiebel-eltron-http)
may provide additional sensors. It reads the local web pages and does not
control the heat pump; available values depend on the ISG page layout.

For a register this integration does not read, you can add your own sensor with
the [Modbus integration](https://www.home-assistant.io/integrations/modbus/)
of Home Assistant. It opens its own connection to the ISG. In a read-only test
on a WPM 3i, two additional Modbus clients read without errors while this
integration kept working; other controllers and older ISG firmware are
untested. Use unit ID 1 and the address one lower than the one in the Stiebel
Eltron Modbus manual, for example `address: 1500` for the WPM operating mode
listed at 1501. Prefer read-only sensors there, because writes through it bypass
the range checks of this integration.

Registers that only exist after editing the ISG's SD card are not supported by
this integration.

## Prerequisites

You need:

1. An ISG connected to the heat pump and the same local network as Home
   Assistant.
2. Modbus TCP enabled on the ISG.
3. The IP address or hostname of the ISG. A DHCP reservation is recommended.

For connecting the ISG device to your heat pump refer to the corresponding Stiebel Eltron documentation or ask your installer.
There is no need to buy the "STIEBEL ELTRON Web-Monitoring" subscription.

If you are using the ISG with the [STIEBEL ELTRON EMI extension](https://www.stiebel-eltron.de/de/home/service/smart-home/energy-management-interface-emi.html) make sure that your ISG Firmware is current because this Integration is using Modbus, older versions of ISG Software are not able to do Modbus and EMI at the same time. (ISG Software Version `v12.1.2` was tested by [@northalpha](https://github.com/northalpha) using this integration to be working).
An update may be triggered via Stiebel Eltron Support (Kundendienst).

## Installation

### Using HACS

This is the preferred installation option:

1. Open the repository in HACS: [![Open your Home Assistant instance and show
   the HACS repository.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=pail23&repository=stiebel_eltron_isg_component&category=integration)
2. Download _Stiebel Eltron ISG_ and restart Home Assistant.
3. Go to **Settings → Devices & services**, select **Add integration**, and
   search for _Stiebel Eltron ISG_.

### Manual installation

1. Using the tool of choice open the directory (folder) for your HA configuration (where you find `configuration.yaml`).
2. If you do not have a `custom_components` directory (folder) there, you need to create it.
3. In the `custom_components` directory (folder) create a new folder called `stiebel_eltron_isg`.
4. Download _all_ the files from the `custom_components/stiebel_eltron_isg/` directory (folder) in this repository.
5. Place the files you downloaded in the new directory (folder) you created.
6. Restart Home Assistant
7. Go to **Settings → Devices & services**, select **Add integration**, and
   search for _Stiebel Eltron ISG_.

## Configuration

Configuration is entirely UI based. Enter the ISG host and Modbus TCP port
(normally `502`). When the ISG advertises itself through DHCP, Home Assistant
may discover it automatically.

To change the address later, open **Settings → Devices & services**, select the
three-dot menu on the integration entry, and choose **Reconfigure**. Existing
entity IDs and history are retained.

## Energy and long-term statistics

For the Energy Dashboard and other long-term statistics, use the cumulative
consumed or produced energy sensor whose source combines the current day with
the historical total (`day_and_total`). These sensors are marked as
`total_increasing`, so Home Assistant can derive clean hourly and daily deltas
from them.

Sensors whose names end in **Today** expose the raw ISG day registers. They are
useful on dashboards for the device's current-day value, but deliberately do
not generate long-term sums. At midnight the ISG transfers only whole kWh to
the total register and retains the fractional remainder in the day register.
Treating that remainder as a reset to zero would count part of the energy
twice.

A WPMsystem has been seen to add the day value to the total register one
poll before it resets the day register. Since
[ThyMYthOS/python-stiebel-eltron#108](https://github.com/ThyMYthOS/python-stiebel-eltron/pull/108)
the cumulative counter holds such a rise of the total back until the day
register resets, so the day is counted once. Before that fix the counter ran
ahead by up to the previous day's value until the current day caught up, and
on the first restart with the fix it starts from the registers again, lower by
that amount, as a restart did before while the counter was ahead. Home
Assistant subtracts a drop of up to 10 % from that hour's statistics, which
removes the extra energy, and treats a larger drop as a counter reset, which
adds the entire new value to that hour.
Restarting in the evening, once today's consumption exceeds yesterday's,
avoids the drop. Wrong hours can be corrected under **Developer Tools →
Statistics → Adjust sum**.

The separate **Total** sensors remain cumulative alternatives. Which energy
entities are available depends on the connected controller.

According to the LWZ register map, the cooling total comes from the thermal
heat-meter block, not electrical consumption. Its entity key is now
`produced_cooling_total`. Existing installations keep their entity IDs and
recorder history, including any custom entity ID. Check any Energy Dashboard
mapping of this entity: it must not count as electrical cooling consumption.
If you rename the entity ID manually, update your dashboards and automations.

For WPMsystem, the three heating efficiency sensors are calculated as heat
divided by electricity from the matching Servicewelt window (**Last 24 hours**,
**Last 12 months**, or **Previous 12 months**). A missing value or zero
electricity leaves the sensor unavailable. These are window ratios, not an
instantaneous COP; they may differ from the device efficiency readings.
The 24-hour values are both Wh;
the 12-month values are both kWh. These windows differ from calendar-day
counters. WPMsystem and LWZ R290 heat-window sensors require the extended
energy registers and have no state class, so they create no long-term
statistics. The same applies to the power-consumption windows of WPMsystem,
WPM 3 and LWZ R290 (**Consumed heating/cooling/water heating last 24 h, 12 m,
previous 12 m**): a rolling window fits no state class, since a long-term sum
would track the net change of the window, not consumption. Installations that
recorded statistics for them under the earlier `total` state class may see a
fixable `state_class_removed` issue under **Developer Tools → Statistics**;
deleting that statistic removes the misleading long-term sum, not the entity's
state history. The nine WPMsystem efficiency ratios do record statistics as
measurements; the mean of a window ratio is a trend indicator, not a COP
recomputed over the whole period.

For WPMsystem, the three cooling efficiency sensors are calculated the same
way from the matching cooling windows. A window without cooling reads zero
heat and zero electricity, so its sensor stays unavailable while the ISG
shows 0.00. The three water heating efficiency sensors follow the same rule
with the water heating windows.

WPMsystem also offers runtime counters: **Compressor Heating Heat Pump 1**,
**Compressor Heating Water Heat Pump 1**, **Cooling Runtime Heat Pump 1**, and
**NHZ 1 Runtime**, **NHZ 2 Runtime** and **NHZ 1/2 Runtime** for the electric
reheating stages. On a cascade, the first three count heat pump 1 only. An
installation that heats its hot water with a separate DHW heat pump does not
serve the hot water counter, so that sensor stays unavailable there.

## Automation example

Use the [heat pump fault notification blueprint](blueprints/automation/heat_pump_fault.yaml)
to receive a notification when the ISG **Error Status** binary sensor changes
to **On**. In Home Assistant, go to **Settings → Automations & scenes → Blueprints**,
choose **Import blueprint**, and paste the GitHub URL of the linked YAML file.
Create an automation from it and select your heat pump's Error Status entity.

The default action creates a persistent notification in Home Assistant. You can
replace it with your preferred notification action, such as a phone notification.
It does not change heat pump settings or periodically repeat alerts. An existing
fault is reported only when the entity next changes to On; unknown and unavailable
states do not trigger an alert. This is a convenience notification, not a substitute
for the heat pump's own fault display.

## Optional estimated instantaneous inverter COP

WPMsystem offers two **experimental, disabled-by-default** diagnostic sensors:
**Estimated water/inverter COP heating HP1** and **Estimated water/inverter COP
hot water HP1**. Enable them only for a single-unit system using water in the
heat-pump circuit. Glycol mixtures and cascades are not validated. The sensors
may change or be removed in future releases if they prove unreliable.

They estimate `0.06977 * flow_L_per_min * (supply_C - return_C) / inverter_kW`
from existing HP1 temperatures and flow, IWS1 inverter input, and operating
status. No additional Modbus reads or control writes are added. They require
the compressor and exactly the requested heating/hot-water mode. Cooling,
defrost, booster operation, invalid input, inverter power below 0.2 kW, and
temperature differences at or below 0.2 K make the estimate unavailable. The
difference is rounded to the registers' 0.1 K resolution before that check.
Residual heat circulation with the compressor stopped is not assigned a COP.

These thresholds avoid division near zero; they do not establish accuracy.
The coefficient approximates liquid-water properties; temperatures and flow
are not calibrated by this integration. Inverter input has 0.1 kW resolution,
limiting accuracy at low power. Firmware fields can lag internally, producing
transient estimates at starts and mode changes. External circulation-pump
energy is not added. The inverter reading's boundary for internal auxiliaries,
such as drain and oil-sump heaters, has not been independently verified.
These sensors are **not a whole-system COP**.

They complement the Servicewelt energy-window ratios for heating and hot
water. They do not generate long-term statistics or change energy counters.
No COP range is silently clipped. An energy-period COP requires corresponding
heat and electricity integrals with defrost and gaps handled explicitly;
averaging these instantaneous estimates is not an energy-period COP.

## Removing the integration

1. Open **Settings → Devices & services**.
2. Select the three-dot menu on the Stiebel Eltron ISG entry and choose
   **Delete**.
3. To remove the code as well, uninstall the repository in HACS and restart
   Home Assistant.

Removing the entry stops polling and removes its devices and entities. Recorder
history is retained by Home Assistant until it is deleted separately.

## Troubleshooting

- Verify that Home Assistant can reach the ISG on the configured host and port.
- Confirm that Modbus TCP is enabled and that no firewall or VLAN rule blocks
  the connection.
- Reserve the ISG address in DHCP, or use **Reconfigure** after an address
  change.
- If the integration fails to start with _Unsupported controller model_,
  include the controller ID from that error and the relevant Home Assistant log
  in a GitHub issue.
- For an entry that loads successfully, include a diagnostics download with the
  issue. Diagnostics redact the configured host.
- A register that is not exposed by a controller remains unavailable. This is
  preferable to reporting a plausible but stale value.

The integration polls locally every 30 seconds. A failed update marks entities
unavailable; it does not keep presenting cached values as current.
Write errors are returned to the Home Assistant action that initiated them.

The integration cannot update ISG firmware. Firmware updates are handled
through Stiebel Eltron support. It also cannot make a register writable when
the connected controller or firmware exposes it as read-only.

## Upgrading to 2026.12

Release 2026.12 requires Home Assistant 2026.12.0 or newer.
No reconfiguration is needed for a normal installation.

This release uses pystiebeleltron 0.11.0, the same library version Home Assistant 2026.12 ships for its built-in Stiebel Eltron integration.
On WPMsystem, heating circuits 4 and 5 get sensors for their actual and target temperature. They are only created once the controller returns at least one valid value from the new optional register block, so a controller without these circuits gets none of them. Circuit 5 stays disabled by default.
On LWZ, the library now reports the compressor speed in whole Hz, so the integration no longer applies its own correction.

## Upgrading to 2026.11

Release 2026.11 requires Home Assistant 2026.11.0 or newer.
No reconfiguration is needed for a normal installation.
Before updating, read [Energy and long-term statistics](#energy-and-long-term-statistics): the cumulative energy counters can drop once on the first restart with this release, and the power-consumption windows of WPMsystem, WPM 3 and LWZ R290 no longer have a state class.

This release uses pystiebeleltron 0.10.1, which reads the heating circuit 3 registers as an optional block and books the midnight transfer of the cumulative energy counters once.
If a WPM controller or an LWZ R290 rejects the start of a block, the library retries once from a lower address the controller answered in the same poll, as long as the combined read stays within one Modbus request.
Controllers that still reject this block complete setup instead of failing, and the heating circuit 3 temperature sensors stay unavailable.
If a block that was read successfully is later rejected, even after the retry, polls fail and all entities of the integration are unavailable until the controller answers the block again. Reload the integration if this persists.

## Upgrading to 2026.9

Release 2026.9 requires Home Assistant 2026.9.0 or newer.
No reconfiguration is needed for a normal installation.

This release uses pystiebeleltron 0.8.x for compatibility with Home Assistant 2026.9.
Library 0.9 requires a newer shared Modbus backend and is excluded from the runtime range.
The optional HK3 register handling from library 0.9.0 is therefore not included; controllers that reject the required HK3 register block can still fail setup.

The integration now obtains its Modbus unit from Home Assistant's shared Modbus connection service instead of opening and owning a separate connection.
Integrations using the same endpoint and compatible link settings therefore share one serialized connection.
A lost network link is re-established by the shared backend on the next poll, so manually reloading the integration is normally unnecessary.

If another integration already uses the same Modbus endpoint with incompatible link settings, setup stops and reports that conflict instead of opening a second managed connection.
Align the connection settings or remove the conflicting configuration before trying again.

On WPMsystem, the sensors **Compressor Heating**, **Compressor Heating Water** and **Cooling Runtime** are removed.
Their registers did not return values on the installations reported in #612, so the entities stayed unavailable.
Existing registry entries are cleaned up automatically; recorder history and long-term statistics are kept.
Remove these entities from dashboards and automations that still refer to them.

The LWZ cooling total now represents thermal cooling energy.
Its entity ID, register and scaling are unchanged, but an existing Energy Dashboard assignment is not corrected automatically.
See [Energy and long-term statistics](#energy-and-long-term-statistics) and check that the cooling total is not counted as electrical consumption.

Debug logging now comes from `modbus_connection`, `tmodbus`, and `pystiebeleltron` rather than `pymodbus`.

## Upgrading to 2026.8

Release 2026.8 needs no reconfiguration of the integration entry, but six things change for an existing installation.
Three of them can ask something of you: an automation, a dashboard or an Energy dashboard source.
The rest is metadata.

Writable temperature entities now carry the range the library accepts.
They used to offer a wider one, so a value outside the library's range was accepted by the interface and refused further down, with a `ValueError` in the log and no useful message in the interface.

| Entities | Offered before | Offered now | Library accepts |
|---|---|---|---|
| Climate on WPM, WPM 3i and LWZ R290 | 7 to 35 °C | 5 to 30 °C | 5 to 30 °C |
| Climate on the other LWZ controllers | 7 to 35 °C | 10 to 30 °C | 10 to 30 °C |
| The four room temperature settings, same controllers | from 5 °C | from 10 °C | from 10 °C |
| The two hot water settings, same controllers | up to 60 °C | up to 55 °C | up to 55 °C |

LWZ R290 is served by the WPM entity set on both platforms, so it follows the first row rather than the LWZ ones.

A write outside the range failed before this release as well, so no automation that used to succeed starts failing.
What changes is where it fails: Home Assistant now rejects a `climate.set_temperature` outside `min_temp` and `max_temp` with a `ServiceValidationError` that names the allowed range, instead of the write travelling as far as the library.
On WPM the lower end also moves down, so 5 to 7 °C can be set for the first time.

The hot water maximum follows the range the library documents for the whole LWZ family.
Individual controllers document a higher one, and correcting that belongs in the library rather than in the entity description.

The domestic hot water circulation pump is a read-only operating status on
WPMsystem and LWZ R290. It is therefore exposed as
`binary_sensor.<device>_circulation_pump`, not as a switch. Existing
automations and dashboards that reference the former switch entity need to use
the binary sensor instead; switch actions must be removed because the register
was never writable.

Raw energy entities whose names end in `Today` are disabled by default for new installations.
Their ISG registers reset at midnight to a non-zero fractional remainder.
Treating that value as `TOTAL_INCREASING` makes Home Assistant interpret the reset incorrectly and causes long-term sums to drift.
Existing registry entries stay enabled after the update, but no longer expose a state class.

If a `Today` entity is configured in the Energy dashboard, replace it with the corresponding enabled cumulative entity.
For example, replace **Produced Heating Today** with **Produced Heating**.
This preferred `day_and_total` counter includes the current day's fractional energy while remaining cumulative.
**Produced Heating Total** is also cumulative but is the whole-kWh lifetime counter that is updated when the day value is transferred.
The same naming pattern applies to consumed and water-heating energy.
Entity IDs depend on the installation and language, so select by the entity name under **Settings → Devices & services → Entities**.
Statistics already stored under the old `Today` entity are not transferred to the replacement.

Home Assistant may offer a fixable `state_class_removed` issue under **Developer Tools → Statistics** for a `Today` entity that previously generated statistics.
Deleting that invalid statistic removes its long-term statistics, not the entity's ordinary state history.
To derive a daily value, create a Home Assistant `utility_meter` helper with a daily cycle from the cumulative source.
Users who still need the raw operational `Today` value can enable it manually under **Settings → Devices & services → Entities**.

Flow-rate sensors now use Home Assistant's canonical `L/min` unit and volume-flow device class instead of the legacy `l/min` string.
To the recorder those two spellings are different units, so it reports a `units_changed` issue for an existing long-term statistic and stops extending it until the issue is resolved.
Open **Developer Tools → Statistics** and apply the offered fix.
Choose the option that updates the stored unit, which keeps the entire history; the other one deletes the statistic.
No values change either way, `L/min` and `l/min` are the same quantity.

Pressure sensors now use Home Assistant's pressure device class. On US customary
installations, Home Assistant therefore displays their native `bar` values as
`psi`. Ventilation flow-rate sensors keep their native `m³/h` values.

Writable number entities are now grouped under **Configuration** on the device
page. Existing entity IDs and manually configured dashboards or automations are not
changed. These settings may no longer appear in automatically generated dashboards
or default voice-assistant exposure.

## Upgrading to 2026.7

Release 2026.7 is a significant refactoring of the integration.

For users:

1. Update the integration and restart Home Assistant.
2. If entities show as unavailable, reload the integration once from the UI.
3. Some installations briefly created replacement entities during the unique-ID transition.
   If Home Assistant reports unavailable duplicates, open the Repair and review the exact entity IDs before confirming their removal.
   If the Repair is not available, remove only an unavailable leftover that has a working counterpart and is no longer referenced by a dashboard or automation.
   Removing and adding the integration again is not the preferred cleanup because it can change entity IDs and require references to be updated.

A note on history, because it is easy to get wrong in both directions. Removing an
entity does not delete its recorded history: the long term statistics stay behind
under the old entity id and show up in Developer Tools, Statistics as no longer
provided, where you can delete them deliberately.
Home Assistant does not merge that separate series into the working entity automatically.
Renaming an entity inside Home Assistant is the one path that carries its statistics along, because the recorder migrates the statistic id on a rename but has no hook for a removal.

To change the IP address or port of the ISG, use **Reconfigure** in the three-dot
menu of the integration entry. It leaves the entities untouched, so nothing has to be
matched up afterwards.

For contributors, the transition the earlier migration notes described is complete.
The compatibility shims are gone, along with `probe.py` and `client_bridge.py`:

1. Platform code reads through `coordinator.get_value` and writes through
   `coordinator.write_component_value`.
2. Entity descriptions address library fields directly, for example
   `modbus_register=lambda api: api.system_parameters.comfort_temperature_hk_1`.
3. The minimum `pystiebeleltron` version is declared in
   `custom_components/stiebel_eltron_isg/manifest.json`. The test environment
   pins the version in `pyproject.toml` and `uv.lock`.

Note that the library uses wire addresses, which are one below the addresses in the
Stiebel Eltron Modbus documentation. Documented register 1514 is `1513` in the
library.

## Contributions are welcome!

If you want to contribute to this please read the [Contribution guidelines](CONTRIBUTING.md)

***

[stiebel_eltron_isg]: https://github.com/pail23/stiebel_eltron_isg_component
[buymecoffee]: https://www.buymeacoffee.com/pail23
[buymecoffeebadge]: https://img.shields.io/badge/buy%20me%20a%20coffee-donate-yellow.svg
[commits-shield]: https://img.shields.io/github/commit-activity/y/pail23/stiebel_eltron_isg_component
[commits]: https://github.com/pail23/stiebel_eltron_isg_component/commits/main
[hacs]: https://github.com/hacs
[hacsbadge]: https://img.shields.io/badge/HACS-Default-orange
[forum-shield]: https://img.shields.io/badge/community-forum-brightgreen
[forum]: https://community.home-assistant.io/
[license-shield]: https://img.shields.io/github/license/pail23/stiebel_eltron_isg_component
[maintenance-shield]: https://img.shields.io/badge/maintainer-Paul%20Frank-green
[releases-shield]: https://img.shields.io/github/v/release/pail23/stiebel_eltron_isg_component
[releases]: https://github.com/pail23/stiebel_eltron_isg_component/releases

## WPM-2 / WPL 18 cool development support

**Reviewer summary: recognize model 165, select its dedicated library profile,
and expose WPM-2-specific entities instead of assuming generic WPM semantics.**
The companion library changes register addresses and decoding; this repository
connects that profile to Home Assistant and defines entity/action behavior.

### Register-reading changes delivered through the companion library

All addresses below are **zero-based Modbus INPUT/PDU addresses**, not
one-based manual labels. These are model-specific overrides, not corrections
to the maps used by other supported controllers. Upstream previously rejected
model 165; the generic column shows what merely allowing that model through
the generic WPM client would select.

| Reading | Generic WPM mapping | WPM-2 / model 165 mapping |
|---|---|---|
| HC1 actual temperature | 507, x0.1 °C | **515, x0.1 °C** |
| Heat-pump return temperature | 515, x0.1 °C | **541, x0.1 °C**; 515 is HC1 on this controller |
| Hot-gas temperature | 538, x0.1 °C | **543, x0.1 °C** |
| High pressure | 539, x0.1 bar | **546, x0.01 bar** |
| Low pressure | 540, x0.1 bar | **544, x0.01 bar** |
| CAN bus status | 2504, unsigned | **2504, signed**; 0xFFFF becomes -1, not 65535 |
| Produced heat, heating: day / total | 3500 / 3501–3502 | **3522 / 3523–3524** |
| Produced heat, DHW: day / total | 3503 / 3504–3505 | **3525 / 3526–3527** |
| Booster heat, heating / DHW totals | 3506–3507 / 3508–3509 | **3528–3529 / 3530–3531** |
| Consumed electricity, heating: day / total | 3510 / 3511–3512 | **3532 / 3533–3534** |
| Consumed electricity, DHW: day / total | 3513 / 3514–3515 | **3535 / 3536–3537** |
| Compressor runtime: heating / DHW / cooling | 3516 / 3517 / 3518 | **3539 / 3542 / 3544** |
| Booster runtime: stage 1 / stage 2 / combined | 3519 / 3520 / 3521 | **3545 / 3546 / 3547** |

Energy totals retain the existing `first word + 1000 * second word` kWh
decoding. Daily energy is in whole kWh; runtime is in hours. The change binds
the common API fields to the existing **heat-pump 1 block** and preserves the
existing day/total handling. The unavailable marker 0x8000 still decodes to
`None`, never a fabricated zero.

These overrides are implemented in the [matching Python library](https://github.com/fredmoro/python-stiebel-eltron/tree/codex/wpm2-165/pystiebeleltron/wpm2.py),
not duplicated in HA's Modbus transport. The library also polls optional SG
physical inputs 5002/5003 and omits the generic optional WPMsystem/ventilation
groups for WPM-2. The existing illegal-address retry mechanism is reused;
it is not a new fix introduced by this integration branch.

### Home Assistant behavior changed here

- Route detected model 165 to `Wpm2StiebelEltronAPI`; other models keep their
  existing routing.
- Use WPM base/compressor/daily-energy entities plus WPM-2 diagnostics and
  booster runtimes. Their common library fields now read the HP1 counters above.
- Decode **status 2502 bit 0 = compressor, bit 6 = buffer pump, bits 12/13 =
  booster stages 1/2**. Expose fault status and physical SG inputs separately.
- Replace the generic binary-sensor list for this model. In particular, do
  not offer an unverified generic **Power Off (EVU)** boolean. The experimental
  raw EVU word is not a confirmed replacement boolean.
- Expose raw operating status and signed CAN status for diagnostics.
- Omit the generic reset button and reject that reset action for WPM-2.
- Provide translation keys and icons for new entities. New labels use English
  fallback text in the supported language files and need native review.

Existing common entity keys are retained; new WPM-2 statuses have their own
keys. There is no migration from every earlier private build and no automatic
registry cleanup, so obsolete entities from such builds may remain unavailable.

### Installation and upstream dependency

This HA source branch requires the [matching modified library](https://github.com/fredmoro/python-stiebel-eltron/tree/codex/wpm2-165).
**Do not install only this HA source branch with the unmodified PyPI 0.11.0
library:** it lacks the WPM-2 API imported here. Use a bundled beta built with
the matching library; the beta package includes it. The regular manifest has
not been pointed at an invented/unpublished package version. An upstream
library release and adoption of that dependency are needed for a regular
release. Coordinated draft PRs can be reviewed before that release exists.

The base `codex/wpm2-165` branch neither probes custom 9000-series registers
nor adds clock synchronization. It does not enable ISG Modbus or install firmware.

### Register sources and provenance

Sources reviewed on 7 December 2026:

1. [EasyModbus: Stiebel Eltron ISG / WPM register map](https://easymodbus.com/modbus-register-maps/stiebel-eltron/isg-modbus-wpm-heat-pumps)
   was the public comparison reference supplied during development. It lists
   WPMsystem, WPM 3 and WPM 3i, **not WPM-2**. It is a secondary transcription,
   not proof that all listed registers or meanings apply to model 165.
2. [STIEBEL ELTRON: Software extension for Internet Service Gateway — Modbus TCP/IP](https://www.heizungsdiscount24.de/pdf/Stiebel-Eltron-Internet-Service-Gateway-ISG-Connect-Software-Dokumentation.pdf),
   the manufacturer-authored document linked by that map (hosted here as a
   third-party copy). Sections 4–6 describe types, addressing and WPM registers;
   section 8 covers shared registers. The document uses one-based numbering;
   the code and comparison table here use zero-based PDU addresses. The PDF
   is a reference for the standard interface, not a WPM-2 certification.
3. **Local ISG 12.2.3 firmware analysis** supplied the model-specific evidence:
   `rel_a/etc/config/WPM-isg-modbus.csv`, object databases
   `WPM_2_IWS_EEV_isg_objects.db`, `IWS_2_EEV_isg_objects.db`,
   `isg_core_objects.db`, `EXT_SGReady_isg_objects.db`, and menu definition
   `WPM_2_IWS_EEV_1_config.json.template` under the configuration tree.
   Register-to-object mappings were compared with the WPM-2/IWS object types
   and meanings, local ISG display values and read-only Modbus observations.
   The offline image already contained local modifications; it is not an
   authenticated pristine manufacturer image. These files are not redistributed.

| Claim in this change | Provenance / limit |
|---|---|
| Generic WPM column and standard energy layout | Existing upstream library, compared with the public map and manufacturer document |
| Model 165 identification; WPM-2 temperature/pressure overrides, HP1 selection, status/CAN interpretation and SG inputs | Local firmware/object analysis and observations on one installation; not established by the public WPM 3 map alone |
| Input 9000–9021 and holding 9000–9005 | Addresses allocated for this project's local firmware extension; **not manufacturer-standard registers** |
| Calendar helpers, HA timezone selection and write guards | Implementation decisions in the library/integration, not behavior specified by the public register map |

Synthetic tests make the selected mappings reproducible, but are not an
independent source or proof of hardware behavior. The sources above have
different scopes; where local mappings differ from the public map, the WPM-2
choice remains a model-specific compatibility finding requiring wider validation.

### Evidence and limits

Development observations came from one WPL 18 cool with WPM-2 firmware 28,
IWS-2-EEV firmware 9 and ISG 12.2.3. That installation also used a locally
modified ISG image. The base profile uses standard-map addresses and needs
no 9000-series extension, but this is **not independent validation on pristine
factory firmware or every WPM-2 model**. Unsupported readings remain unavailable.
The upstream-based branches have not been deployed to that live device.
No vendor firmware, object database, credentials or private diagnostics are
distributed in these repositories.

### Validation

The base branch passed **1655 HA tests** on Ubuntu; the experimental branch
passed **1682 HA tests**, with Ruff and mypy also successful. The corresponding
library suites passed 227 and 229 tests. The HA development workflow checks out
the same-named library branch. Tests cover routing, WPM-2 status descriptions,
reset suppression, entity/API compatibility, stable keys, icons and translations.
These results describe the tested development revisions, not live-device
certification. Full HA tests require Linux because the test stack imports `fcntl`.
