"""Constants of the ISG web interface (from stiebel_eltron_http)."""

from logging import Logger, getLogger

LOGGER: Logger = getLogger(__package__)

HTTP_CONNECTION_TIMEOUT = 30  # seconds
# Pages not read within this time are left for the next poll.
HTTP_POLL_TIME_LIMIT = 90  # seconds

# Magic strings in the ISG web interface
EXPECTED_HTML_TITLE = "STIEBEL ELTRON Reglersteuerung"  # hardcoded title in all langs
EXPECTED_TECALOR_HTML_TITLE = "TECALOR Reglersteuerung"  # title for Tecalor branded ISG
ICON_ON_SRC = "ste-symbol_an-"  # icon src path start for "on" (as in on/off) icons
LANGUAGE_DIV_CLASS = "eingestelle_sprache"  # div class name containing current language

# URL subpaths
INFO_SYSTEM_PATH = "/?s=1,0"
INFO_HEATPUMP_PATH = "/?s=1,1"
DIAGNOSIS_SYSTEM_STATUS_PATH = "/?s=2,0"
DIAGNOSIS_HEAT_PUMP_STATUS_PATH = "/?s=2,2"
DIAGNOSIS_ANALYSIS_PATH = "/?s=2,4"

# Sensor keys
ROOM_TEMPERATURE_KEY = "room_temperature"
ROOM_HUMIDITY_KEY = "room_relative_humidity"
OUTSIDE_TEMPERATURE_KEY = "outside_temperature"
DHW_TEMPERATURE_KEY = "dhw_temperature"
TARGET_DHW_TEMPERATURE_KEY = "target_dhw_temperature"
TOTAL_HEATING_KEY = "total_heating_energy"
TOTAL_POWER_CONSUMPTION_KEY = "total_power_consumption"
TOTAL_POWER_CONSUMPTION_DHW_KEY = "total_power_consumption_dhw"
HEATING_KEY = "heating_energy"
POWER_CONSUMPTION_KEY = "power_consumption"
POWER_CONSUMPTION_DHW_KEY = "power_consumption_dhw"
FLOW_TEMPERATURE_KEY = "flow_temperature"
TARGET_FLOW_TEMPERATURE_KEY = "target_flow_temperature"
COMPRESSOR_STARTS_KEY = "compressor_starts"
COMPRESSOR_STATUS_KEY = "compressor_status"
AUXILIARY_HEATER_STATUS_KEY = "auxiliary_heater_status"
BOOSTER_HEATER_1_STATUS_KEY = "booster_heater_1_status"
BOOSTER_HEATER_2_STATUS_KEY = "booster_heater_2_status"
DEFROST_STATUS_KEY = "defrost_status"

# Other keys
# never read, but redacted from diagnostics should a page carry it
MAC_ADDRESS_KEY = "mac_address"
SW_VERSION_KEY = "sw_version"  # ISG software
# status items to create before they were on (see isg_values.extract_values)
CREATE_KEYS_KEY = "_create"
HW_VERSION_KEY = "hw_version"  # WPM, heat pump, FES and FET software
