# Stiebel Eltron ISG integration

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![Github Downloads](https://img.shields.io/github/downloads/pail23/stiebel_eltron_isg_component/total)](https://github.com/pail23/stiebel_eltron_isg_component) [![Github Downloads](https://img.shields.io/github/downloads/pail23/stiebel_eltron_isg_component/latest/total)](https://github.com/pail23/stiebel_eltron_isg_component)
[![License][license-shield]](LICENSE)

[![hacs][hacsbadge]][hacs]
![Project Maintenance][maintenance-shield]
[![BuyMeCoffee][buymecoffeebadge]][buymecoffee]

[![Community Forum][forum-shield]][forum]

This custom integration connects Home Assistant to a Stiebel Eltron / Tecalor
ISG over **both** local interfaces of the ISG, with one config entry per ISG:

- **Modbus TCP** – fast, and the only interface that can *control* the heat
  pump (setpoints, operating modes, SG Ready, climate entities).
- **ISG web interface (Servicewelt)** – read-only, but it shows values Modbus
  does not provide (pressures, compressor speed, source pump, last message,
  efficiency, software versions, …) and it is the only interface on older ISGs
  without Modbus.

Modbus is read first; the web interface only fills the gaps. Nothing goes
through the Stiebel Eltron cloud, and no Web-Monitoring subscription is needed.

The web interface part is based on
[pmq/stiebel-eltron-http](https://github.com/pmq/stiebel-eltron-http).

**Contents:** [Quick start](#quick-start) ·
[Names and entity IDs](#names-and-entity-ids) ·
[How values are chosen](#how-values-are-chosen) ·
[Supported devices](#supported-devices) · [Installation](#installation) ·
[Configuration](#configuration) · [Migrating](#migrating) ·
[Diagnostics](#diagnostics-and-register-scan) ·
[Energy and long-term statistics](#energy-and-long-term-statistics) ·
[Troubleshooting](#troubleshooting) · [Release notes](#upgrading-to-202612)

## Quick start

1. Install the integration (see [Installation](#installation)) and restart
   Home Assistant.
2. **Settings → Devices & services → Add integration → Stiebel Eltron ISG**.
3. Enter the IP address of the ISG. Keep the name `ISG`, or give each ISG a
   short name of its own (`HS13`, `Garage`). Add the web login only if the
   Servicewelt asks for one.
4. The setup checks Modbus and the web interface and uses whatever answers.

## Names and entity IDs

### The name field: short names, short entity IDs

Home Assistant builds an entity ID from the **device name** and the **entity
name**. The name you enter during setup becomes the device name, so it is the
first part of every entity ID of that ISG:

| Name entered | Example entity ID |
|---|---|
| `ISG` (default) | `sensor.isg_aussentemperatur` |
| `HS13` | `sensor.hs13_aussentemperatur` |
| a long name such as `Stiebel Eltron WPMsystem` | `sensor.stiebel_eltron_wpmsystem_aussentemperatur` |

The default is therefore the short `ISG`. With several ISGs, give each one a
short name of its own; an empty name also falls back to `ISG`.

- Renaming the entry later renames the device on the next reload. Existing
  entity IDs stay as they are; only entities added afterwards use the new name.
- Entries created by earlier releases under the title "Stiebel Eltron" keep the
  controller model as their device name, so nothing changes for them.

### Entity names follow the ISG web interface

Where a Modbus value is also shown on the Servicewelt pages, the entity is
named with the **wording of the ISG web interface** in that language: for
example *Heizungsdruck* rather than *Heizdruck*, *Puffer-Isttemperatur* rather
than *Ist-Temperatur Puffer*. What you see in Home Assistant then matches what
you see on the ISG and in the Stiebel Eltron manuals. German, English, Dutch,
French, Italian and Czech follow the ISG's own labels. The ISG has no
Portuguese or Slovak interface, so in those languages the web values without
a Modbus counterpart show their English names.

- On a single heat pump the heat pump 1 values carry the suffix **WP1**
  (*Hochdruck WP1*) so they cannot be mistaken for system values.
- A few LWZ values keep their earlier names where the web wording would give
  two entities the same name.
- This changes displayed names only. Entity IDs of existing entities do not
  change; new entities get IDs from the new names.

## How values are chosen

For every value the integration decides which interface reads it:

1. **Modbus first.** If Modbus serves a value, the Modbus entity is used and
   the web interface does not create a second entity for it.
2. **Web for the rest.** Values that exist only on the web pages become web
   entities of the same device.
3. **Web stands in.** If a value is paired with a Modbus register that stays
   empty on this controller (no entity, or the entity is unavailable/unknown),
   the web entity is created instead. A web entity that later becomes
   redundant because Modbus starts serving the value is removed again.
4. **Daily energy counters come from the web.** The web pages show the
   counters of the current day with decimals; the Modbus day registers only
   carry the residue the controller keeps after moving whole kWh to its total
   register. The Modbus "today" entities therefore show the web value whenever
   the web interface delivers one and fall back to Modbus otherwise.
5. **Web only.** On an ISG without Modbus (or with Modbus switched off), every
   value is read from the web interface. If Modbus is configured but not
   reachable at startup, the entry starts web-only, raises a repair issue and
   retries Modbus every 5 minutes.

Empty registers are not turned into entities: a Modbus entity is created once
its register has held a value. Disabled entities whose register is empty, or
that the controller does not offer at all (left over from earlier releases),
are removed from the entity registry at startup and come back by themselves
once a value arrives. Enabled entities are never removed.

**The web interface decides which sensors start enabled.** With both
interfaces configured, a new Modbus sensor or binary sensor whose value the
web pages of this ISG show is created enabled and read via Modbus. Modbus
sensors the web pages do not show (registers the controller family declares
but this installation hardly uses) are created disabled and can be enabled in
Home Assistant when needed. The error state is always enabled, and values the
web pages show in another form count as shown: the energy counters (web total)
and, with a single heat pump, the system values that replace heat pump 1.
"NHZ stages running" and "summer mode" always start enabled. Cooling states
(cooling mode, cooling circuit setpoint) start enabled only on a plant that has a
cooling setpoint (area, fan coil or cooling circuit), and the hot water energy
counters only on a plant with a hot water setpoint; elsewhere they would only
ever show off or zero. High pressure, low pressure and hot
gas temperature start enabled when their register holds a plausible value
(0.5–60 bar, −30–150 °C), even where the web pages do not show them. On the first
start the integration waits for the first answer of the web interface to make
this choice; without the web interface every valued sensor starts enabled.
Existing entities keep their enabled/disabled state.

Refrigerant-circuit values (high and low pressure WP1/WP2, evaporator and
condenser temperature) are in the **Diagnostic** category.

On an installation with a single heat pump, the heat pump 1 values that repeat
a system value (heat pump 1 on, flow and return temperature WP1, volume stream
WP1) are created disabled, as long as the system value holds one. On a cascade
they stay enabled, since they tell the heat pumps apart. Stiebel Eltron's
"not available" markers (`32764`–`32768`, also scaled as `-3276.4` or
`-327.64`) are treated as missing values, not as measurements.

The pairing table lives in
[`value_sources.py`](custom_components/stiebel_eltron_isg/value_sources.py).

## Supported devices

Modbus: WPM 3, WPM 3i, WPMsystem, LWZ, LWZ x04 SOL and LWZ R290 (via
[pystiebeleltron](https://github.com/pail23/pystiebeleltron)). The exact
entities depend on the controller and the registers it exposes.

Web interface: any ISG whose Servicewelt pages are shown in one of the ISG's
languages: German, English, French, Dutch, Italian, Swedish, Polish, Czech,
Hungarian, Spanish, Finnish or Danish. Labels the integration does not know
yet are listed as `unknown_labels` in the diagnostics; please open an issue
with that list.

Compatible Tecalor devices work as well.

For a register this integration does not read, you can add your own sensor with
the [Modbus integration](https://www.home-assistant.io/integrations/modbus/)
of Home Assistant. Use unit ID 1 and the address one lower than the one in the
Stiebel Eltron Modbus manual, for example `address: 1500` for the WPM operating
mode listed at 1501. Prefer read-only sensors there, because writes through it
bypass the range checks of this integration.

## Prerequisites

1. An ISG connected to the heat pump and the same local network as Home
   Assistant. A DHCP reservation for the ISG is recommended.
2. For Modbus: Modbus TCP enabled on the ISG (port `502`).
3. For the web interface: the Servicewelt reachable over HTTP. If it asks for a
   login, have the user name and password at hand.

If you are using the ISG with the [STIEBEL ELTRON EMI extension](https://www.stiebel-eltron.de/de/home/service/smart-home/energy-management-interface-emi.html),
make sure the ISG firmware is current: older ISG software cannot serve Modbus
and EMI at the same time (`v12.1.2` is known to work). Firmware updates are
handled by Stiebel Eltron support.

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

Go to **Settings → Devices & services → Add integration** and search for
_Stiebel Eltron ISG_. When the ISG advertises itself through DHCP it is
discovered automatically.

| Field | Meaning |
|---|---|
| Host | IP address or host name of the ISG |
| Name | Optional, pre-filled with `ISG`. Names the device and so the entity IDs, see [Names and entity IDs](#names-and-entity-ids). |
| Port | Modbus TCP port, normally `502`. Leave it as it is on ISGs without Modbus. |
| Username / Password | Only if the ISG web interface asks for a login |

The setup checks both interfaces. Modbus and the web interface are enabled for
whatever answers; the entry is created as soon as at least one of them works.
A wrong web password is only reported when a user name was entered.

To change the address or the web login later, open the entry's ⋮ menu and
choose **Reconfigure**. Entity IDs and history are kept. If the web password
changes on the ISG, Home Assistant asks for it again (re-authentication).

Polling: Modbus every 30 seconds, the web interface once per minute.

## Migrating

### Adding the web interface to an existing entry

Open the entry's ⋮ menu → **Reconfigure** and submit it (with the web login, if
the ISG requires one). The web interface is detected and its entities are added
to the same device. Entity IDs and history of the Modbus entities are kept.

### From stiebel_eltron_http (web interface)

1. Install this integration and add the ISG (or reconfigure the existing
   Modbus entry as above).
2. Check the new entities and the diagnostics. Values that the old integration
   read from the web page are now either a Modbus entity or a web entity of the
   new device.
3. Point dashboards, automations and scripts at the new entity IDs.
4. Disable the old `stiebel_eltron_http` entry and, once you are happy, remove
   it.

The new entities have new IDs, so the history and long-term statistics of the
old web entities do not move over. Keep the old entry disabled rather than
deleted for as long as you want to look at that history.

## Diagnostics and register scan

### Seeing where each value comes from

Download the diagnostics of the entry (**Settings → Devices & services →
Stiebel Eltron ISG → ⋮ → Download diagnostics**). It contains:

- `value_sources` – every entity with its source (`modbus` or `http`), key,
  current state and whether it is disabled,
- `value_pairs` – for every value both interfaces know, the web value next to
  the Modbus state, so deviations are easy to spot,
- `modbus` / `http` – the raw data of both interfaces.

MAC addresses, serial numbers, the heat pump id and the configured credentials are
redacted.

### Scanning all Modbus registers (debugging)

To find out which Modbus register holds a value the web interface shows, or
to check a pairing on a real device, the integration can read every register
block of the controller once:

- **Action** `stiebel_eltron_isg.scan_registers` (Developer tools → Actions)
  with the entry and the mode `known` (the ranges the library reads) or `full`
  (also the gaps between them, to find undocumented registers). The result is
  returned as the action response.
- **Button** _Scan Modbus registers_ (diagnostic, disabled by default) runs a
  full scan.

The last result is part of the diagnostics download under `register_scan`:

- `registers` – every address read, with the address as in the Stiebel Eltron
  Modbus documentation (`address`) and on the wire (`wire`), the raw and signed
  value, the value at scale 0.1 and 0.01, whether it is the "not available"
  marker, and the library field that reads it,
- `not_read_by_library` – registers that hold a value no entity reads,
- `web_matches` – for every numeric web value, the registers holding the same
  number at scale 1, 0.1 or 0.01 (`exact` matches first), and the library
  fields whose decoded value equals it (this also finds totals spread over
  several registers),
- `failed_reads` – addresses the controller refused.

A scan only reads; it never writes. A full scan takes a few seconds and shares
the connection with the regular poll.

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
3. To remove the code as well, uninstall the repository in HACS / the Marketplace and restart
   Home Assistant.

Removing the entry stops polling and removes its devices and entities. Recorder
history is retained by Home Assistant until it is deleted separately.

## Troubleshooting

- Verify that Home Assistant can reach the ISG on the configured host and port.
- A repair issue _Modbus of … is not reachable_ means the entry runs on the web
  interface alone. Check that Modbus TCP is enabled on the ISG; the integration
  retries every 5 minutes and switches back on its own.
- If a web value is missing, look at `http.unknown_labels` in the diagnostics.
  Labels listed there are not known yet in the language of your ISG.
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

## Credits

The web interface part is based on
[stiebel-eltron-http](https://github.com/pmq/stiebel-eltron-http) by
[@pmq](https://github.com/pmq) (MIT license).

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
