#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    plugin.py
# Description: Universal Z-Wave Sensor - creates companion plugin devices
#              alongside existing Indigo Z-Wave devices, capturing sensor values
#              (temperature, humidity, contact, etc.) that Indigo does not expose
#              natively. Uses subscribeToIncoming() to receive ALL Z-Wave bytes.
# Author:      CliveS & Claude Opus 4.8, Claude Opus 5.5
# Date:        30-11-2026
# Version:     5.18.1
#
# v5.18 (01-11-2026): every report now sets a device's primary on/off state
# only when that kind of report is the device's job (PRIMARY_FAMILIES):
# door/barrier -> Contact, lock -> Lock, switch/dimmer -> Plug and Energy,
# scene -> Scene, alarms and mains power -> Generic only, tamper -> Generic
# only. Generic devices take everything, as before. Basic reports and
# general-purpose / untyped Sensor Binary reports still set every device's
# primary state: they carry no type and older sensors rely on them. 5.17 did
# this for Home Security events; this does the rest.
#
# v5.17 (01-11-2026): a Home Security "all clear" clears only what has ended.
# * An idle notification (event 0x00) names the event that ended in its first
#   event parameter. It used to clear motion AND tamper whatever it named, so
#   motion ending hid a tamper that was still active. Now a named idle clears
#   only that event (motion/intrusion/glass break -> motion, tamper -> tamper);
#   an idle naming nothing clears both, as before. Matches zwave-js 15.31.2
#   (CCHandlers/NotificationCC.js: "The target value is the first byte of the
#   event parameters", else "Reset all values to idle").
# * Home Security events drive the primary on/off state only on Motion and
#   Generic devices. A door contact on a node that also reports tamper or
#   motion used to have its primary state set by those events, so a tamper
#   clearing showed an open door as closed.
#
# v5.16 (01-11-2026): the two Z-Wave code tables now follow the Z-Wave standard
# (checked against the zwave-js project's definitions).
# * SENSOR_BINARY types: 0x06 is Water (was read as tamper), 0x08 is Tamper (was
#   motion), 0x04 is CO2 (was a water leak), and 0x09 Aux / 0x0B Tilt are no
#   longer read as motion. Types the plugin has no state for (CO2, heat, freeze,
#   aux, tilt, glass break) set only the primary on/off state, as an unknown
#   type always has.
# * SENSOR_MULTILEVEL types: right up to 0x09 before, but from 0x0B nearly every
#   entry named the wrong reading, e.g. Current (0x10) was written to watts and
#   CO2 (0x11) to UV index. Corrected, with velocity (0x06), loudness (0x1E),
#   target temperature (0x22), PM2.5 (0x23) and VOC (0x27) at their real codes.
#   Codes with no matching state (dew point, weight, tank capacity, angle,
#   seismic intensity, resistivity) are now reported as unknown instead of
#   being written to an unrelated state.
# * Each reading's unit follows the scale the sensor sends: millivolts and
#   milliamps are converted to V and A so the voltage and current states stay
#   in one unit, and a target temperature is converted like a temperature.
#
# v5.15 (27-09-2026): Online state set True when a device starts or reports,
# False only on the stale path; simulateReport example for "motion cleared"
# corrected; stale bundled manual removed (the guide site replaces it);
# Door Lock latch bit read per spec (bit 2 set = closed, was inverted);
# staleThresholdHours / lowBatteryPercent int() guarded with a fallback.
#
# v5.13 (21-07-2026): shared plugin_utils.py refreshed to v1.3 — the
# estate-wide propagation of the four Appliance Monitor deep-review fixes.
# * install_timestamp_filter() is idempotent — a second call used to stack a
#   second filter, so every log line came out with two timestamps.
# * `import indigo` is soft, so the module imports outside the Indigo host and
#   can be exercised by offline tests.
# * A malformed log call keeps its arguments in the log instead of dropping
#   them, so a %-placeholder mismatch is visible.
# * New shared as_bool() — a pref re-serialised as the string "false" is
#   truthy, which is exactly the wrong answer.
#
# v5.12 (17-07-2026) — deep-review IMPROVEMENTS batch:
# - New "Run Parser Self-Test" menu item — replays 14 documented sample
#   reports through the real parsers against an in-memory capture device and
#   reports pass/fail. Validates the full decode chain with no hardware and
#   without touching the live Z-Wave network.
# - New "Show Status" menu item — one-glance table of every monitored device
#   (node, sensor type, online/stale, last update).
# - Low-battery warning threshold is now configurable (PluginConfig, default
#   20%) instead of hard-coded; batteryLow uses it.
# - Stale-threshold menu gains 7-day and 14-day options for infrequent
#   battery sensors.
# - Energy/Plug displayStatus now shows power (W) only, so interleaved
#   voltage/current/energy reports no longer make the status line flap.
# - +6 tests -> 182.
#
# v5.11 (17-07-2026) — deep-review TEST-BUILDOUT batch (no code change):
# Filled the review's high/medium test-gaps with 35 new tests — DOOR_LOCK
# decode + v2 door_condition bolt/latch bitmask, actionControlDevice plug
# on/off/toggle delegation + guards, node_to_device add/remove lifecycle +
# re-entry guard + int-keying, THERMOSTAT_SETPOINT decode/conversion,
# CENTRAL_SCENE key attributes + slow-refresh bit, lock-via-NOTIFICATION with
# user ids, the POWER_MGMT/HEAT/SYSTEM/SIREN/GAS/WATER_VALVE branches, triple-
# nested CRC-16>Multi-Channel>Supervision encapsulation, and the battery
# low-threshold + luminance scale=0 paths. Suite 140 -> 175.
#
# v5.10 (17-07-2026) — deep-review CODE-FIX batch:
# - runConcurrentThread now guards each 60s tick individually — one
#   exception in _check_stale_devices() logs-and-continues instead of
#   permanently killing stale detection for the plugin's lifetime.
# - zwaveCommandReceived snapshots the node's device-id list and wraps each
#   per-device _route_zwave_report in try/except: a parser error for one
#   device on a shared node no longer drops the report for the others, and
#   the check-then-index on the concurrently-mutated node_to_device map can
#   no longer race to a KeyError.
# - battery / batteryLow / wakeUpInterval writes routed through _safe_update
#   so a stray report to the mains-powered Plug/Relay type (which declares
#   none of them) cannot raise a client "illegal state key" error.
# - _extract_notif_user masks the NOTIFICATION properties byte with 0x1F —
#   the event-params length is bits [4:0]; a frame with the Sequence flag
#   set and zero params was misread as carrying a user id.
# - Unknown NOTIFICATION types now log once and capture rawLastReport
#   (return True) instead of falling through to the generic "Unhandled CC"
#   line and double-logging; each notification branch logs an unrecognised
#   event instead of silently swallowing it.
# - Turning stale detection off now restores any device left flagged
#   offline instead of stranding it showing "offline".
# - Incoming node_id is coerced to int before the int-keyed map lookup;
#   _handle_basic clamps reserved dim values 0x64-0xFE to 99; the Plug
#   Toggle decides from the native onOffState not the shadow switchState.
# - Retired the 12-line boot banner from __init__ (trimmed-boot convention)
#   — the full banner is on demand via Show Plugin Info; removed the now
#   unused `import platform`.
# - +13 regression tests -> 140.
#
# v5.7 (23-05-2026): Millisecond timestamp [HH:MM:SS.mmm] prefix on every
# log line via plugin_utils.install_timestamp_filter() — matches Device
# Activity Monitor convention. New "Toggle Timestamps in Log" menu item.
#
# v5.6 (10-05-2026):
# - Added SENSOR_MULTILEVEL types: power (0x04), atmospheric pressure (0x09),
#   target temperature (0x0E), PM2.5 (0x1F).
# - Added NOTIFICATION types: HEAT (0x04), SYSTEM (0x09), APPLIANCE (0x0C),
#   HOME_HEALTH (0x0D), SIREN (0x0E), WATER_VALVE (0x0F), WEATHER (0x10),
#   GAS (0x12).
# - Added CC handlers: HAIL (0x82), DEVICE_RESET_LOCALLY (0x5A),
#   SCENE_ACTIVATION (0x2B), THERMOSTAT_MODE (0x40),
#   THERMOSTAT_OPERATING_STATE (0x42), THERMOSTAT_SETPOINT (0x43),
#   VERSION_REPORT (0x86 cmd 0x12).
# - Generic device gains states: pm25, atmosphericPressure, gasLeak,
#   valveOpen, sirenActive, heatAlarm, thermostatMode, thermostatOpState,
#   thermostatSetpoint, targetTemperature, firmwareVersion.
# - Removed dead _update_display() method.
# - _handle_basic now mirrors switchState for relay/plug devices.

import indigo
import os as _os
import struct
import sys
from datetime import datetime, timedelta

sys.path.insert(0, _os.getcwd())
try:
    from plugin_utils import log_startup_banner
except ImportError:
    log_startup_banner = None
try:
    from plugin_utils import install_timestamp_filter
except ImportError:
    install_timestamp_filter = None


# ==============================================================================
# Z-Wave Command Class constants
# ==============================================================================

CC_BASIC                = 0x20
CC_SWITCH_BINARY        = 0x25
CC_SWITCH_MULTILEVEL    = 0x26
CC_SCENE_ACTIVATION     = 0x2B   # legacy scene reporter (paired with CENTRAL_SCENE on newer kit)
CC_SENSOR_BINARY        = 0x30
CC_SENSOR_MULTILEVEL    = 0x31
CC_METER                = 0x32
CC_THERMOSTAT_MODE      = 0x40
CC_THERMOSTAT_OP_STATE  = 0x42
CC_THERMOSTAT_SETPOINT  = 0x43
CC_CRC16                = 0x56   # CRC-16 encapsulation (older FLiRS/sensor kit)
CC_DEVICE_RESET_LOCAL   = 0x5A   # device performed a factory reset / removed from network
CC_CENTRAL_SCENE        = 0x5B   # central scene notifications (buttons, remotes)
CC_MULTI_CHANNEL        = 0x60   # multi-channel / endpoint encapsulation
CC_DOOR_LOCK            = 0x62
CC_BARRIER_OPERATOR     = 0x66   # garage doors / gates (GoControl GD00Z etc.)
CC_SUPERVISION          = 0x6C   # supervision encapsulation (S2-era devices wrap reports in this)
CC_NOTIFICATION         = 0x71   # replaces ALARM (0x9C) in v4+
CC_BATTERY              = 0x80
CC_HAIL                 = 0x82   # legacy "I have an update" hint
CC_WAKE_UP              = 0x84
CC_VERSION              = 0x86   # firmware/app version reports

# Command function codes (second byte in report)
CMD_BASIC_SET                   = 0x01   # sent to association groups on state change
CMD_BASIC_REPORT                = 0x03
CMD_SWITCH_BINARY_SET           = 0x01   # some devices send SET (not REPORT) via direct association
CMD_CRC16_ENCAP                 = 0x01
CMD_BARRIER_OPERATOR_REPORT     = 0x03
CMD_SUPERVISION_GET             = 0x01   # carries the encapsulated report
CMD_SWITCH_BINARY_REPORT        = 0x03
CMD_SWITCH_MULTILEVEL_REPORT    = 0x03
CMD_SCENE_ACTIVATION_SET        = 0x01
CMD_SENSOR_BINARY_REPORT        = 0x03
CMD_SENSOR_MULTILEVEL_REPORT    = 0x05
CMD_METER_REPORT                = 0x02
CMD_THERMOSTAT_MODE_REPORT      = 0x03
CMD_THERMOSTAT_OP_STATE_REPORT  = 0x03
CMD_THERMOSTAT_SETPOINT_REPORT  = 0x03
CMD_NOTIFICATION_REPORT         = 0x05
CMD_BATTERY_REPORT              = 0x03
CMD_WAKE_UP_NOTIFICATION        = 0x07
CMD_WAKE_UP_INTERVAL_REPORT     = 0x06
CMD_MULTI_CHANNEL_ENCAP         = 0x0D
CMD_CENTRAL_SCENE_NOTIFICATION  = 0x03   # same opcode value as other *_REPORT commands
CMD_DOOR_LOCK_REPORT            = 0x03   # same opcode value as other *_REPORT commands
CMD_VERSION_REPORT              = 0x12   # CC 0x86, "what firmware are you running?"

# ==============================================================================
# SENSOR_MULTILEVEL (0x31) sensor type lookup
# key  -> (state_id, default_unit)
# ==============================================================================
SENSOR_TYPES = {
    # Codes per the Z-Wave Sensor Multilevel command class (zwave-js
    # Sensors.ts, checked 01-11-2026). Before v5.16 the entries from 0x0B up
    # named the wrong reading. A code not listed here is logged as unknown.
    0x01: ("temperature",         "degC"),
    0x03: ("luminance",           "lux"),
    0x04: ("watts",               "W"),    # power
    0x05: ("humidity",            "%"),
    0x06: ("velocity",            "m/s"),
    0x08: ("pressure",            "kPa"),  # atmospheric pressure
    0x09: ("atmosphericPressure", "kPa"),  # barometric pressure; scale=1 -> inHg
    0x0F: ("voltage",             "V"),
    0x10: ("current",             "A"),
    0x11: ("co2Level",            "ppm"),
    0x12: ("airFlow",             "m3/h"),
    0x1B: ("uvIndex",             ""),
    0x1E: ("noise",               "dB"),   # loudness
    0x1F: ("soilMoisture",        "%"),    # moisture
    0x22: ("targetTemperature",   "degC"),
    0x23: ("pm25",                "ug/m3"),
    0x27: ("voc",                 "ppm"),
}

# Scales other than 0 for the codes above, as (unit, multiplier). The value is
# multiplied so a state keeps one unit whatever the sensor sends: millivolts and
# milliamps become V and A. A scale missing here keeps the default unit.
# (Temperature, target temperature and luminance are handled in the parser.)
SENSOR_SCALES = {
    0x06: {1: ("mph",   1.0)},
    0x0F: {1: ("V",     0.001)},          # millivolts
    0x10: {1: ("A",     0.001)},          # milliamps
    0x12: {1: ("cfm",   1.0)},
    0x1E: {1: ("dBA",   1.0)},
    0x1F: {1: ("m3/m3", 1.0), 2: ("kOhm", 1.0), 3: ("aw", 1.0)},
    0x23: {0: ("mol/m3", 1.0), 1: ("ug/m3", 1.0)},
    0x27: {0: ("mol/m3", 1.0), 1: ("ppm",   1.0)},
}
TEMPERATURE_TYPES = (0x01, 0x22)          # converted to the user's degC / degF

# ==============================================================================
# SENSOR_BINARY (0x30) sensor type lookup
# key  -> state_id
# ==============================================================================
# Codes per the Z-Wave Sensor Binary command class (zwave-js BinarySensorType,
# checked 01-11-2026): 0x01 general purpose, 0x02 smoke, 0x03 CO, 0x04 CO2,
# 0x05 heat, 0x06 water, 0x07 freeze, 0x08 tamper, 0x09 aux, 0x0A door/window,
# 0x0B tilt, 0x0C motion, 0x0D glass break. Before v5.16 several were wrong (a
# water report set "tamper", a tamper report set "motion"). Codes with no state
# of their own here fall back to onOffState in _handle_binary_sensor.
BINARY_SENSOR_TYPES = {
    0x01: "onOffState",    # general purpose
    0x02: "smoke",
    0x03: "coAlarm",       # CO (carbon monoxide)
    0x06: "waterLeak",     # water
    0x08: "tamper",
    0x0A: "contact",       # door / window
    0x0C: "motion",
}

# ==============================================================================
# NOTIFICATION (0x71) type and event constants
# ==============================================================================
NOTIF_SMOKE            = 0x01
NOTIF_CO               = 0x02
NOTIF_HEAT             = 0x04   # over-temperature, rapid temp rise, etc.
NOTIF_WATER            = 0x05
NOTIF_ACCESS_CONTROL   = 0x06
NOTIF_HOME_SECURITY    = 0x07
NOTIF_POWER_MANAGEMENT = 0x08
NOTIF_SYSTEM           = 0x09   # hardware/software failure, watchdog reset
NOTIF_APPLIANCE        = 0x0C   # fridge, washing machine, etc.
NOTIF_HOME_HEALTH      = 0x0D   # leaving bed, fall detection, posture
NOTIF_SIREN            = 0x0E   # active siren / silenced
NOTIF_WATER_VALVE      = 0x0F   # valve open / closed / jammed
NOTIF_WEATHER          = 0x10   # rain, frost, etc.
NOTIF_GAS              = 0x12   # natural gas / fuel-gas detector

# Friendly names for fall-through logging when a NOTIF type isn't fully decoded
NOTIF_TYPE_NAMES = {
    NOTIF_SMOKE:            "SMOKE",
    NOTIF_CO:               "CO",
    NOTIF_HEAT:             "HEAT",
    NOTIF_WATER:            "WATER",
    NOTIF_ACCESS_CONTROL:   "ACCESS_CONTROL",
    NOTIF_HOME_SECURITY:    "HOME_SECURITY",
    NOTIF_POWER_MANAGEMENT: "POWER_MANAGEMENT",
    NOTIF_SYSTEM:           "SYSTEM",
    NOTIF_APPLIANCE:        "APPLIANCE",
    NOTIF_HOME_HEALTH:      "HOME_HEALTH",
    NOTIF_SIREN:            "SIREN",
    NOTIF_WATER_VALVE:      "WATER_VALVE",
    NOTIF_WEATHER:          "WEATHER",
    NOTIF_GAS:              "GAS",
}

# HOME_SECURITY events
HS_IDLE                = 0x00   # No event / all clear
HS_INTRUSION           = 0x01   # Intrusion, location provided
HS_INTRUSION_NL        = 0x02   # Intrusion, unknown location
HS_TAMPER              = 0x03   # Tampering — product covering removed
HS_GLASS_BREAK         = 0x05   # Glass break, location provided
HS_GLASS_BREAK_NL      = 0x06   # Glass break, unknown location
HS_MOTION_DETECTED     = 0x07   # Motion Detection, location provided
HS_MOTION_DETECTED_NL  = 0x08   # Motion Detection, unknown location
HS_TAMPER_ALT          = 0x09   # Tampering — product moved / alternate code
# Events this plugin records in the "motion" state, so an idle naming any of
# them clears motion (5.17).
HS_MOTION_FAMILY       = (0x01, 0x02, 0x05, 0x06, 0x07, 0x08)

# ACCESS_CONTROL events — door/window open/close
AC_DOOR_OPEN           = 0x16
AC_DOOR_CLOSED         = 0x17
# ACCESS_CONTROL events — lock operations (fired by smart locks via NOTIFICATION)
AC_MANUAL_LOCK         = 0x01
AC_MANUAL_UNLOCK       = 0x02
AC_RF_LOCK             = 0x03
AC_RF_UNLOCK           = 0x04
AC_KEYPAD_LOCK         = 0x05
AC_KEYPAD_UNLOCK       = 0x06
AC_AUTO_LOCK           = 0x09
AC_LOCK_JAMMED         = 0x0B

# ==============================================================================
# METER (0x32) electric scale lookup
# key -> (state_id, unit)
# ==============================================================================
METER_ELECTRIC         = 0x01
METER_GAS              = 0x02
METER_WATER            = 0x03

METER_ELECTRIC_SCALES = {
    0: ("kwh",     "kWh"),
    1: ("kwh",     "kVAh"),
    2: ("watts",   "W"),
    # scale=3: pulse count (no useful state to write)
    # scale=4/5/6 use METER_REPORT v3 — Scale2 bit in byte 2 combines with 2-bit scale in byte 3
    4: ("voltage", "V"),
    5: ("current", "A"),
}

METER_GAS_SCALES = {
    0: ("gasCubicMeters", "m3"),
    1: ("gasCubicMeters", "ft3"),
    2: ("gasCubicMeters", "ccf"),
}

METER_WATER_SCALES = {
    0: ("waterCubicMeters", "m3"),
    1: ("waterCubicMeters", "gal"),
    2: ("waterCubicMeters", "ft3"),
}

# ==============================================================================
# NOTIFICATION (0x71) — POWER_MANAGEMENT event constants (type = NOTIF_POWER_MANAGEMENT)
# ==============================================================================
PM_POWER_APPLIED       = 0x01   # power has been applied
PM_AC_DISCONNECTED     = 0x02   # AC mains disconnected
PM_AC_RECONNECTED      = 0x03   # AC mains reconnected
PM_SURGE               = 0x04   # surge detected
PM_OVER_CURRENT        = 0x06   # over-current detected
PM_REPLACE_BATTERY     = 0x0A   # replace battery soon
PM_REPLACE_BATTERY_NOW = 0x0B   # replace battery now
PM_BATTERY_CHARGING    = 0x0C   # battery is charging
PM_BATTERY_CHARGED     = 0x0D   # battery is fully charged

# ==============================================================================
# CENTRAL_SCENE (0x5B) key attribute constants
# ==============================================================================
CS_KEY_PRESSED_1X  = 0x00   # single press
CS_KEY_RELEASED    = 0x01   # key released (after held)
CS_KEY_HELD_DOWN   = 0x02   # key held down (fires repeatedly)
CS_KEY_PRESSED_2X  = 0x03   # double press
CS_KEY_PRESSED_3X  = 0x04   # triple press
CS_KEY_PRESSED_4X  = 0x05   # quad press
CS_KEY_PRESSED_5X  = 0x06   # quint press

CENTRAL_SCENE_KEY_ACTIONS = {
    CS_KEY_PRESSED_1X: "pressed",
    CS_KEY_RELEASED:   "released",
    CS_KEY_HELD_DOWN:  "held",
    CS_KEY_PRESSED_2X: "double",
    CS_KEY_PRESSED_3X: "triple",
    CS_KEY_PRESSED_4X: "quad",
    CS_KEY_PRESSED_5X: "quint",
}

# ==============================================================================
# THERMOSTAT (CC 0x40 / 0x42 / 0x43) lookup tables
# ==============================================================================
THERMOSTAT_MODES = {
    0x00: "off",     0x01: "heat",          0x02: "cool",        0x03: "auto",
    0x04: "aux",     0x05: "resume",        0x06: "fan",         0x07: "furnace",
    0x08: "dry",     0x09: "moist",         0x0A: "auto changeover",
    0x0B: "energy save heat", 0x0C: "energy save cool",
    0x0D: "away",    0x0F: "full power",
}
THERMOSTAT_OP_STATES = {
    0x00: "idle",    0x01: "heating",       0x02: "cooling",     0x03: "fan only",
    0x04: "pending heat", 0x05: "pending cool", 0x06: "vent / economiser",
}
THERMOSTAT_SETPOINT_TYPES = {
    0x01: "heat",    0x02: "cool",          0x07: "furnace",     0x08: "dry",
    0x09: "moist",   0x0A: "auto changeover",
    0x0B: "energy save heat", 0x0C: "energy save cool",
    0x0D: "away heat", 0x0E: "away cool",   0x0F: "full power",
}

# ==============================================================================
# Device type ID -> sensor type string mapping
# New typed device types (v5.1+) use deviceTypeId; legacy zwaveSensor type
# reads from pluginProps["sensorType"] via _sensor_type() fallback.
# ==============================================================================
# Which reports may set a device's primary on/off state (onOffState), by the
# device's sensor type (5.18). A report belongs to a family; the primary state
# changes only when the device's type lists that family, or the device is
# Generic. Before 5.18 every report set every device's primary state, so a
# door contact sharing a node with a motion sensor, a siren or a mains-power
# monitor was switched by those. Basic reports and general-purpose / untyped
# Sensor Binary reports carry no type, mean "the sensor's main thing", and
# still set every device's primary state (they bypass this table).
# Alarms (water, smoke, CO, gas, siren) and mains power belong to Generic,
# which is where docs/devices.md puts them.
PRIMARY_FAMILIES = {
    "motion":  ("motion",),
    "contact": ("contact",),
    "lock":    ("lock",),
    "plug":    ("switch",),
    "energy":  ("switch",),
    "scene":   ("scene",),
}
BINARY_PRIMARY_FAMILY = {
    "motion":    "motion",
    "contact":   "contact",
    "smoke":     "alarm",
    "coAlarm":   "alarm",
    "waterLeak": "alarm",
    "tamper":    "tamper",
}

DEVICE_TYPE_SENSOR_TYPE = {
    "zwaveSensorMotion":      "motion",
    "zwaveSensorContact":     "contact",
    "zwaveSensorTemperature": "temperature",
    "zwaveSensorHumidity":    "humidity",
    "zwaveSensorLuminance":   "luminance",
    "zwaveSensorEnergy":      "energy",
    "zwaveSensorPlug":        "plug",
    "zwaveSensorBattery":     "battery",
    "zwaveSensorLock":        "lock",
    "zwaveSensorScene":       "scene",
    "zwaveSensorGeneric":     "generic",
}


# ==============================================================================
# Plugin class
# ==============================================================================

class Plugin(indigo.PluginBase):

    def __init__(self, plugin_id, display_name, version, prefs):
        super().__init__(plugin_id, display_name, version, prefs)
        self.timestamp_enabled = bool(prefs.get("timestampEnabled", True))
        if install_timestamp_filter:
            self._ts_filter = install_timestamp_filter(self, enabled=self.timestamp_enabled)
        else:
            self._ts_filter = None

        self.debug          = prefs.get("showDebugInfo",         False)
        self.log_unknown    = prefs.get("logUnknownReports",     True)
        self.temp_unit      = prefs.get("tempUnit",              "degC")
        self.stale_enabled  = prefs.get("enableStaleDetection",  True)
        self.stale_hours    = self._pref_int(prefs, "staleThresholdHours", 24)
        self.low_batt_pct   = self._pref_int(prefs, "lowBatteryPercent",  20)
        # Maps Z-Wave node_id (int) -> list of Indigo device_ids (int)
        # One physical Z-Wave node can back multiple plugin devices (motion, temp, lux...)
        self.node_to_device:   dict[int, list[int]] = {}
        # Set of device IDs currently flagged as stale (avoids repeated log warnings)
        self.stale_device_ids: set[int] = set()
        # Re-entry guard: stateListOrDisplayStateIdChanged() can cause Indigo to call
        # deviceStartComm again before the first call returns — this prevents that loop
        self._devices_starting: set[int] = set()

        # Trimmed-boot convention (Jay, 25-May-2026): no verbose banner at boot —
        # Indigo already logs its own "Starting plugin" line and startup() logs
        # the monitored-node count. The full diagnostic banner is available on
        # demand via Plugins > Universal Z-Wave Sensor > Show Plugin Info.

    def _pref_int(self, prefs, key, default):
        """int() of a pref with the house fallback: a blank or non-numeric
        value logs a WARNING naming the field and uses the default."""
        raw = prefs.get(key, default)
        try:
            return int(raw)
        except (TypeError, ValueError):
            self.logger.warning(
                f"Setting '{key}' has an unusable value {raw!r} — using {default}"
            )
            return default

    # ==========================================================================
    # Plugin lifecycle
    # ==========================================================================

    def startup(self):
        indigo.zwave.subscribeToIncoming()   # receive ALL Z-Wave bytes, including nodes with native Indigo devices
        self._rebuild_node_map()
        nodes = sorted(self.node_to_device.keys())
        self.logger.info(f"  Monitoring {len(nodes)} node(s): {nodes}")
        if self.debug:
            self.logger.debug("  Debug logging ENABLED")

    def shutdown(self):
        self.logger.info("Universal Z-Wave Sensor plugin stopping")

    def runConcurrentThread(self):
        """60-second tick — checks all plugin devices for stale (silent) condition.

        The tick body is individually guarded so one bad iteration (e.g. a
        device deleted mid-scan, a transient state error) logs-and-continues
        instead of permanently killing stale detection for the plugin's lifetime.
        """
        try:
            while True:
                try:
                    self._check_stale_devices()
                except self.StopThread:
                    raise
                except Exception as e:
                    self.logger.error(f"Stale-check tick failed: {e}", exc_info=True)
                self.sleep(60)
        except self.StopThread:
            pass

    def closedPrefsConfigUi(self, values_dict, user_cancelled):
        if not user_cancelled:
            self.debug         = values_dict.get("showDebugInfo",        False)
            self.log_unknown   = values_dict.get("logUnknownReports",    True)
            self.temp_unit     = values_dict.get("tempUnit",             "degC")
            self.stale_enabled = values_dict.get("enableStaleDetection", True)
            self.stale_hours   = self._pref_int(values_dict, "staleThresholdHours", 24)
            self.low_batt_pct  = self._pref_int(values_dict, "lowBatteryPercent",  20)
            self.logger.info(
                f"Prefs updated: debug={self.debug} log_unknown={self.log_unknown} "
                f"temp_unit={self.temp_unit} stale={self.stale_enabled}/{self.stale_hours}h "
                f"low_batt={self.low_batt_pct}%"
            )

    # ==========================================================================
    # Device lifecycle
    # ==========================================================================

    def _sensor_type(self, device) -> str:
        """Return the sensor type string for a device.
        New typed devices (v5.1+) use deviceTypeId; legacy zwaveSensor reads pluginProps."""
        if device.deviceTypeId in DEVICE_TYPE_SENSOR_TYPE:
            return DEVICE_TYPE_SENSOR_TYPE[device.deviceTypeId]
        return device.pluginProps.get("sensorType", "generic")

    def _set_primary(self, device, family, value):
        """Write onOffState only if a report of this family is this device's job.
        See PRIMARY_FAMILIES. Generic devices take every family."""
        dev_type = self._sensor_type(device)
        if dev_type == "generic" or family in PRIMARY_FAMILIES.get(dev_type, ()):
            device.updateStateOnServer("onOffState", value=value)

    def _safe_update(self, device, state_id, **kwargs):
        """Update a device state only if that state exists on the device type.
        Silently skips states not in the device's state list — allows handlers to
        fan out to states that only exist on specific device types."""
        if state_id in device.states:
            device.updateStateOnServer(state_id, **kwargs)

    def _sync_plug_state(self, device):
        """At startup, mirror the native source device's on/off state into the plug
        device so it shows the correct state immediately without waiting for a report."""
        if self._sensor_type(device) != "plug":
            return
        source_id_str = device.pluginProps.get("sourceDeviceId", "").strip()
        if not source_id_str or not source_id_str.isdigit():
            return
        source_id = int(source_id_str)
        if source_id not in indigo.devices:
            return
        source = indigo.devices[source_id]
        on_state = getattr(source, "onState", None)
        if on_state is not None:
            device.updateStateOnServer("onOffState", value=on_state)
            self.logger.info(f"  Synced '{device.name}' state from source: {'on' if on_state else 'off'}")

    def _ensure_states_visible(self, device):
        """Force-write states that stateListOrDisplayStateIdChanged() may have added
        retroactively but that Indigo hides until written at least once."""
        if "battery" in device.states:
            current = device.states.get("battery", 0)
            device.updateStateOnServer("battery", value=current)

    def _init_display_status(self, device):
        """Set displayStatus from existing state values at startup / reload.

        Prevents stale displayStatus after a plugin reload — e.g. a Temperature
        device that was incorrectly showing "detected" because a motion event
        set it before v3.5 fixed the displayStatus guards.
        """
        dev_type = self._sensor_type(device)
        states   = device.states

        if dev_type == "temperature":
            val = states.get("temperature")
            if val not in (None, ""):
                unit = self.temp_unit
                self._safe_update(device, "displayStatus", value=f"{val} {unit}")

        elif dev_type == "humidity":
            val = states.get("humidity")
            if val not in (None, ""):
                self._safe_update(device, "displayStatus", value=f"{val} %")

        elif dev_type == "luminance":
            val = states.get("luminance")
            if val not in (None, ""):
                self._safe_update(device, "displayStatus", value=f"{val} lux")

        elif dev_type == "motion":
            motion = states.get("motion")
            if motion is not None:
                device.updateStateOnServer(
                    "displayStatus", value="detected" if motion else "clear"
                )

        elif dev_type == "contact":
            contact = states.get("contact")
            if contact is not None:
                device.updateStateOnServer(
                    "displayStatus", value="open" if contact else "closed"
                )

        elif dev_type == "energy":
            watts = states.get("watts")
            if watts not in (None, ""):
                self._safe_update(device, "displayStatus", value=f"{watts} W")

        elif dev_type == "plug":
            pass   # relay type: onOffState is native, no displayStatus to set

        elif dev_type == "battery":
            val = states.get("battery")
            if val is not None:
                low = states.get("batteryLow", False)
                self._safe_update(device, "displayStatus", value="LOW" if low else f"{val}%")

        elif dev_type == "lock":
            locked = states.get("lockState")
            if locked is not None:
                device.updateStateOnServer(
                    "displayStatus", value="locked" if locked else "unlocked"
                )

        elif dev_type == "scene":
            scene = states.get("lastScene")
            if scene is not None:
                action = states.get("lastSceneAction", "")
                device.updateStateOnServer(
                    "displayStatus", value=f"S{scene} {action}".strip()
                )

        # generic: leave displayStatus as-is (onOffState drives it at runtime)

    def deviceStartComm(self, device):
        if device.id in self._devices_starting:
            return
        self._devices_starting.add(device.id)
        try:
            self.logger.info(f"Starting: '{device.name}'")
            device.stateListOrDisplayStateIdChanged()
            # Re-fetch device after state list refresh — local object may be stale
            device = indigo.devices[device.id]
            self._ensure_states_visible(device)
            self._sync_plug_state(device)
            self._init_display_status(device)
            self._init_online_state(device)
            node_id = self._get_node_id(device)
            if node_id:
                if node_id not in self.node_to_device:
                    self.node_to_device[node_id] = []
                if device.id not in self.node_to_device[node_id]:
                    self.node_to_device[node_id].append(device.id)
                self.logger.info(f"  Now listening on Z-Wave Node {node_id}")
            else:
                self.logger.error(
                    f"  No valid Node ID configured for '{device.name}' — edit device and set it"
                )
        finally:
            self._devices_starting.discard(device.id)

    def deviceStopComm(self, device):
        node_id = self._get_node_id(device)
        if node_id and node_id in self.node_to_device:
            try:
                self.node_to_device[node_id].remove(device.id)
            except ValueError:
                pass
            if not self.node_to_device[node_id]:
                del self.node_to_device[node_id]
            self.logger.info(f"Stopped listening on Node {node_id}")

    @staticmethod
    def didDeviceCommPropertyChange(oldDevice, newDevice):
        """Restart comm only when the device's source-binding changes.

        sourceDeviceId identifies which native Z-Wave device this companion
        listens to; endpointId selects a sub-channel for multi-endpoint
        devices; sensorType (on the generic zwaveSensor type) defines which
        logic branch runs. Any of these changing means the comm pairing is
        different and the node_to_device mapping must be rebuilt.
        """
        keys = ("sourceDeviceId", "endpointId", "sensorType")
        return any(oldDevice.pluginProps.get(k) != newDevice.pluginProps.get(k) for k in keys)

    def actionControlDevice(self, action, device):
        """Handle on/off/toggle actions for Plug/Relay devices.
        Delegates to the native Z-Wave source device so Indigo sends the real
        Z-Wave command; the plug's SWITCH_BINARY_REPORT then updates our states."""
        if self._sensor_type(device) != "plug":
            self.logger.warning(f"actionControlDevice called on non-plug device '{device.name}'")
            return

        source_id_str = device.pluginProps.get("sourceDeviceId", "").strip()
        if not source_id_str or not source_id_str.isdigit():
            self.logger.error(f"'{device.name}': no source device configured — cannot control")
            return
        source_id = int(source_id_str)
        if source_id not in indigo.devices:
            self.logger.error(f"'{device.name}': source device {source_id} not found")
            return

        cmd = action.deviceAction
        if cmd == indigo.kDeviceAction.TurnOn:
            indigo.device.turnOn(source_id)
        elif cmd == indigo.kDeviceAction.TurnOff:
            indigo.device.turnOff(source_id)
        elif cmd == indigo.kDeviceAction.Toggle:
            # Decide from the native onOffState (the relay's real state) rather
            # than the shadow switchState mirror, which can lag or be absent.
            if device.onState:
                indigo.device.turnOff(source_id)
            else:
                indigo.device.turnOn(source_id)
        else:
            self.logger.debug(f"'{device.name}': unhandled action {cmd}")

    def validateDeviceConfigUi(self, values_dict, type_id, device_id):
        errors = indigo.Dict()

        # Read node ID from the selected native Indigo Z-Wave device
        native_id_str = values_dict.get("sourceDeviceId", "").strip()
        if not native_id_str or native_id_str == "none":
            errors["sourceDeviceId"] = "Select the native Indigo Z-Wave device for this sensor"
        else:
            try:
                native_dev = indigo.devices[int(native_id_str)]
                node_str   = str(native_dev.ownerProps.get("address", "")).strip()
                if not node_str.isdigit() or not (1 <= int(node_str) <= 232):
                    errors["sourceDeviceId"] = (
                        f"Could not read a valid Z-Wave node ID from '{native_dev.name}' "
                        f"(address='{node_str}')"
                    )
                else:
                    values_dict["nodeId"]  = node_str
                    values_dict["address"] = node_str
                    self.logger.info(
                        f"Device configured: node {node_str} from '{native_dev.name}'"
                    )
            except (KeyError, ValueError) as e:
                errors["sourceDeviceId"] = f"Could not read node ID from selected device: {e}"

        # Validate optional endpoint ID
        ep_str = values_dict.get("endpointId", "").strip()
        if ep_str and (not ep_str.isdigit() or not (0 <= int(ep_str) <= 255)):
            errors["endpointId"] = "Endpoint must be blank (all endpoints) or a number 0-255"

        return (len(errors) == 0), values_dict, errors

    def get_native_zwave_devices(self, filter="", values_dict=None, type_id="", target_id=0):
        """
        ConfigUI callback — returns all non-plugin Indigo Z-Wave devices for the parallel mode picker.
        Only includes devices with a numeric address (Z-Wave node ID).
        """
        result = []
        for dev in indigo.devices:
            if dev.pluginId == self.pluginId:
                continue   # skip our own plugin devices
            if dev.protocol != indigo.kProtocol.ZWave:
                continue   # Z-Wave devices only
            node_str = str(getattr(dev, "address", "")).strip()
            if node_str.isdigit() and 1 <= int(node_str) <= 232:
                result.append((str(dev.id), f"{dev.name}  (Node {node_str})"))
        result.sort(key=lambda x: x[1])
        return result if result else [("none", "-- No native Z-Wave devices found --")]

    # ==========================================================================
    # Z-Wave report handler — receives ALL Z-Wave commands via subscribeToIncoming()
    # NOTE: Fires for ALL nodes, including those with native Indigo devices.
    #       Filtered below to only route to our registered plugin devices.
    # ==========================================================================

    def zwaveCommandReceived(self, cmd):
        """
        Called by Indigo for every incoming Z-Wave command directed at the
        controller. Receives reports from ALL nodes — we filter to our own.

        A single node can back multiple plugin devices (motion, temp, lux...);
        we iterate over all of them and route the report to each.
        """
        if self.debug:
            self.logger.debug(f"zwaveCommandReceived raw cmd: {dict(cmd)}")

        node_id, raw = self._extract_node_and_bytes(cmd)

        if node_id is None or len(raw) < 2:
            return

        # Snapshot the device-id list up front — node_to_device is mutated by
        # deviceStartComm/StopComm on another thread, so a check-then-index on
        # the live dict can race (KeyError / list shrinking mid-iteration).
        device_ids = list(self.node_to_device.get(node_id, ()))
        if not device_ids:
            return   # not one of our monitored nodes

        cmd_class = raw[0]
        cmd_func  = raw[1]
        hex_str   = " ".join(f"{b:02X}" for b in raw)

        for device_id in device_ids:
            try:
                device = indigo.devices[device_id]
            except KeyError:
                self.logger.error(
                    f"Node {node_id} mapped to device_id {device_id} but device not found"
                )
                continue

            if self.debug:
                self.logger.debug(
                    f"{device.name} [Node {node_id}]: "
                    f"CC=0x{cmd_class:02X} func=0x{cmd_func:02X} [{hex_str}]"
                )

            # Per-device isolation: a parser exception for one device on a
            # shared node must not drop the report for the other devices.
            try:
                self._route_zwave_report(device, node_id, cmd_class, cmd_func, raw, hex_str)
            except Exception as e:
                self.logger.error(
                    f"{device.name} [Node {node_id}]: report handler failed: {e}",
                    exc_info=True,
                )

    def _route_zwave_report(self, device, node_id, cmd_class, cmd_func, raw, hex_str):
        """Dispatch one Z-Wave report to the correct parser for a single plugin device."""

        # ------------------------------------------------------------------
        # Encapsulation unwrapping — peel transport layers to reach the report.
        # Spec nesting order (outer -> inner): CRC-16 > Multi Channel >
        # Supervision > application CC, so a loop handles any combination:
        #   CRC-16       (0x56 0x01)  [0x56, 0x01, inner..., crc_hi, crc_lo]
        #   Multi Channel(0x60 0x0D)  [0x60, 0x0D, src_ep, dst_ep, inner...]
        #   Supervision  (0x6C 0x01)  [0x6C, 0x01, session, len, inner...]
        # On unsolicited incoming reports the originating endpoint is src_ep
        # (dst_ep is the controller side, almost always 0 or 1), so the
        # per-device endpoint filter matches either.
        # ------------------------------------------------------------------
        for _ in range(3):   # real frames nest at most two encapsulation layers
            if cmd_class == CC_CRC16 and cmd_func == CMD_CRC16_ENCAP:
                if len(raw) < 6:
                    return
                raw = raw[2:-2]            # strip encap header + 2 CRC bytes

            elif cmd_class == CC_MULTI_CHANNEL and cmd_func == CMD_MULTI_CHANNEL_ENCAP:
                if len(raw) < 6:
                    return
                src_ep = raw[2]
                dst_ep = raw[3]
                raw    = raw[4:]           # inner frame: [cc, func, payload...]

                # Per-device endpoint filter — blank or "0" means accept all
                ep_str = device.pluginProps.get("endpointId", "").strip()
                if ep_str and ep_str != "0":
                    try:
                        if int(ep_str) not in (src_ep, dst_ep):
                            if self.debug:
                                self.logger.debug(
                                    f"{device.name}: MC src_ep={src_ep} dst_ep={dst_ep} "
                                    f"(want ep {ep_str}) — skipped"
                                )
                            return
                    except ValueError:
                        pass

                if self.debug:
                    self.logger.debug(
                        f"{device.name}: Multi-channel src_ep={src_ep} dst_ep={dst_ep} "
                        f"-> CC=0x{raw[0]:02X}"
                    )

            elif cmd_class == CC_SUPERVISION and cmd_func == CMD_SUPERVISION_GET:
                if len(raw) < 6:
                    return
                raw = raw[4:]              # strip [0x6C, 0x01, session, len]
                if self.debug:
                    self.logger.debug(
                        f"{device.name}: Supervision-encapsulated -> CC=0x{raw[0]:02X}"
                    )

            else:
                break                      # reached the application-level CC

            if len(raw) < 2:
                return
            cmd_class = raw[0]
            cmd_func  = raw[1]
            hex_str   = " ".join(f"{b:02X}" for b in raw)

        # ------------------------------------------------------------------
        # Dispatch to parser
        # ------------------------------------------------------------------
        handled = False

        if   cmd_class == CC_SENSOR_MULTILEVEL  and cmd_func == CMD_SENSOR_MULTILEVEL_REPORT:
            handled = self._handle_multilevel(device, raw)

        elif cmd_class == CC_SENSOR_BINARY      and cmd_func == CMD_SENSOR_BINARY_REPORT:
            handled = self._handle_binary_sensor(device, raw)

        elif cmd_class == CC_NOTIFICATION       and cmd_func == CMD_NOTIFICATION_REPORT:
            handled = self._handle_notification(device, raw)

        elif cmd_class == CC_BATTERY            and cmd_func == CMD_BATTERY_REPORT:
            handled = self._handle_battery(device, raw)

        elif cmd_class == CC_METER              and cmd_func == CMD_METER_REPORT:
            handled = self._handle_meter(device, raw)

        elif cmd_class == CC_SWITCH_BINARY      and cmd_func in (CMD_SWITCH_BINARY_REPORT,
                                                                 CMD_SWITCH_BINARY_SET):
            handled = self._handle_switch_binary(device, raw)

        elif cmd_class == CC_SWITCH_MULTILEVEL  and cmd_func == CMD_SWITCH_MULTILEVEL_REPORT:
            handled = self._handle_switch_multilevel(device, raw)

        elif cmd_class == CC_BASIC              and cmd_func in (CMD_BASIC_REPORT,
                                                                 CMD_BASIC_SET):
            handled = self._handle_basic(device, raw)

        elif cmd_class == CC_BARRIER_OPERATOR   and cmd_func == CMD_BARRIER_OPERATOR_REPORT:
            handled = self._handle_barrier(device, raw)

        elif cmd_class == CC_CENTRAL_SCENE     and cmd_func == CMD_CENTRAL_SCENE_NOTIFICATION:
            handled = self._handle_central_scene(device, raw)

        elif cmd_class == CC_DOOR_LOCK         and cmd_func == CMD_DOOR_LOCK_REPORT:
            handled = self._handle_door_lock(device, raw)

        elif cmd_class == CC_WAKE_UP:
            handled = self._handle_wake_up(device, cmd_func, raw)

        elif cmd_class == CC_SCENE_ACTIVATION   and cmd_func == CMD_SCENE_ACTIVATION_SET:
            handled = self._handle_scene_activation(device, raw)

        elif cmd_class == CC_THERMOSTAT_MODE    and cmd_func == CMD_THERMOSTAT_MODE_REPORT:
            handled = self._handle_thermostat_mode(device, raw)

        elif cmd_class == CC_THERMOSTAT_OP_STATE and cmd_func == CMD_THERMOSTAT_OP_STATE_REPORT:
            handled = self._handle_thermostat_op_state(device, raw)

        elif cmd_class == CC_THERMOSTAT_SETPOINT and cmd_func == CMD_THERMOSTAT_SETPOINT_REPORT:
            handled = self._handle_thermostat_setpoint(device, raw)

        elif cmd_class == CC_VERSION            and cmd_func == CMD_VERSION_REPORT:
            handled = self._handle_version(device, raw)

        elif cmd_class == CC_HAIL:
            # Hail is just "I have an update for you" — no payload to parse.
            self.logger.debug(f"{device.name}: HAIL received")
            self._touch(device)
            handled = True

        elif cmd_class == CC_DEVICE_RESET_LOCAL:
            self.logger.warning(
                f"{device.name} [Node {node_id}]: DEVICE_RESET_LOCALLY — "
                f"node has been factory reset / removed from network"
            )
            self._safe_update(device, "displayStatus", value="reset locally")
            device.updateStateOnServer("deviceOnline", value=False, uiValue="reset")
            handled = True

        if not handled and self.log_unknown:
            self.logger.info(
                f"{device.name} [Node {node_id}]: "
                f"Unhandled CC=0x{cmd_class:02X} func=0x{cmd_func:02X} [{hex_str}]"
            )
            device.updateStateOnServer("rawLastReport", value=hex_str)

    # ==========================================================================
    # Report parsers
    # ==========================================================================

    def _handle_multilevel(self, device, raw) -> bool:
        """
        SENSOR_MULTILEVEL_REPORT (CC=0x31, cmd=0x05)
        Byte layout:
          [0x31, 0x05, sensor_type, prec_scale_size, value_bytes...]
          prec_scale_size:  bits [7:5]=precision  [4:3]=scale  [2:0]=size
          value_bytes:      signed big-endian, 1/2/4 bytes
          actual_value = raw_int / 10^precision
        Temperature is converted to the user's preferred unit (degC/degF).
        """
        if len(raw) < 5:
            return False

        sensor_type     = raw[2]
        prec_scale_size = raw[3]
        size            = prec_scale_size & 0x07
        scale           = (prec_scale_size >> 3) & 0x03
        precision       = (prec_scale_size >> 5) & 0x07

        if len(raw) < 4 + size:
            return False

        value_bytes = raw[4:4 + size]
        try:
            if   size == 1: raw_val = struct.unpack(">b", bytes(value_bytes))[0]
            elif size == 2: raw_val = struct.unpack(">h", bytes(value_bytes))[0]
            elif size == 4: raw_val = struct.unpack(">i", bytes(value_bytes))[0]
            else:           return False
        except struct.error as e:
            self.logger.error(f"{device.name}: SENSOR_MULTILEVEL parse error: {e}")
            return False

        value = raw_val / (10 ** precision)

        if sensor_type not in SENSOR_TYPES:
            self.logger.info(
                f"{device.name}: Unknown sensor type 0x{sensor_type:02X} "
                f"value={value} scale={scale} — add to SENSOR_TYPES to handle"
            )
            return False

        state_key, default_unit = SENSOR_TYPES[sensor_type]

        # Resolve unit; apply temperature unit preference with conversion if needed
        if sensor_type in TEMPERATURE_TYPES:   # temperature, target temperature
            reported_unit = "degC" if scale == 0 else "degF"
            if reported_unit != self.temp_unit:
                if self.temp_unit == "degF":
                    value = value * 9.0 / 5.0 + 32.0
                else:   # degC
                    value = (value - 32.0) * 5.0 / 9.0
                precision = max(precision, 1)   # ensure at least 1dp after conversion
            unit = self.temp_unit
        elif sensor_type == 0x03:  # luminance
            unit = "%" if scale == 0 else "lux"
        elif scale in SENSOR_SCALES.get(sensor_type, {}):
            unit, factor = SENSOR_SCALES[sensor_type][scale]
            if factor != 1.0:
                value = value * factor
                precision += 3            # mV -> V keeps its resolution
        else:
            unit = default_unit

        dp     = max(0, precision)
        ui_str = f"{value:.{dp}f} {unit}".strip()

        # Only log at INFO when this report matches the device's primary sensor type;
        # secondary values (e.g. temperature on a Lux device) log at DEBUG only.
        dev_sensor_type = self._sensor_type(device)
        _log = self.logger.info if dev_sensor_type == state_key else self.logger.debug
        _log(f"{device.name}: {state_key} = {ui_str}")
        self._safe_update(device, state_key, value=round(value, dp), uiValue=ui_str)

        if dev_sensor_type == state_key:
            self._safe_update(device, "displayStatus", value=ui_str)
            _zw_icon_map = {
                "temperature": indigo.kStateImageSel.TemperatureSensor,
                "humidity":    indigo.kStateImageSel.HumiditySensor,
                "luminance":   indigo.kStateImageSel.LightSensor,
            }
            device.updateStateImageOnServer(
                _zw_icon_map.get(state_key, indigo.kStateImageSel.SensorOn)
            )

        self._touch(device)
        return True

    def _handle_binary_sensor(self, device, raw) -> bool:
        """
        SENSOR_BINARY_REPORT (CC=0x30, cmd=0x03)
        v1: [0x30, 0x03, value]
        v2: [0x30, 0x03, value, sensor_type]
        value: 0xFF=active/triggered  0x00=idle/clear
        """
        if len(raw) < 3:
            return False

        is_active   = (raw[2] == 0xFF)
        sensor_type = raw[3] if len(raw) >= 4 else 0x01
        state_key   = BINARY_SENSOR_TYPES.get(sensor_type, "onOffState")

        labels = {
            "contact":   ("open",     "closed"),
            "motion":    ("detected", "clear"),
            "waterLeak": ("leak",     "clear"),
            "smoke":     ("smoke",    "clear"),
            "coAlarm":   ("alarm",    "clear"),
            "tamper":    ("tamper",   "clear"),
        }
        on_label, off_label = labels.get(state_key, ("active", "idle"))
        label = on_label if is_active else off_label

        # SENSOR_BINARY is the older CC 0x30 format; sensors that also send NOTIFICATION
        # (CC 0x71) will produce a duplicate INFO line. Always log SENSOR_BINARY at DEBUG
        # to keep the event log clean — NOTIFICATION provides the primary INFO message.
        dev_type   = self._sensor_type(device)
        is_primary = (dev_type == "generic"
                      or (state_key == "motion"  and dev_type == "motion")
                      or (state_key == "contact" and dev_type == "contact"))
        self.logger.debug(f"{device.name}: {state_key} = {label}")
        self._safe_update(device, state_key,    value=is_active, uiValue=label)
        # A general-purpose or untyped report means "this sensor's main thing",
        # so it sets every device's primary state, as before. A typed one sets
        # it only where that type is the device's job (5.18).
        family = BINARY_PRIMARY_FAMILY.get(state_key)
        if family is None:
            device.updateStateOnServer("onOffState", value=is_active)
        else:
            self._set_primary(device, family, is_active)
        if is_primary:
            self._safe_update(device, "displayStatus", value=label)
        self._touch(device)
        return True

    def _handle_notification(self, device, raw) -> bool:
        """
        NOTIFICATION_REPORT v4+ (CC=0x71, cmd=0x05)
        Z-Wave spec byte layout:
          [0x71, 0x05, v1_type, v1_level, reserved,
           notif_status (0xFF/0x00), notif_type, notif_event,
           event_params_len, event_params...]
        Some older devices reverse notif_status and notif_type.
        Auto-detected: notif_status is always 0x00 or 0xFF; notif_type is 0x01..0x1F.
        """
        if len(raw) < 8:
            return False

        # Auto-detect byte order: Status byte is only ever 0x00 or 0xFF
        if raw[5] in (0x00, 0xFF):
            notif_status = raw[5]   # spec order (standard hardware)
            notif_type   = raw[6]
        else:
            notif_type   = raw[5]   # reversed order (some older devices)
            notif_status = raw[6]
        notif_event  = raw[7]

        if notif_type == NOTIF_HOME_SECURITY:
            _dt           = self._sensor_type(device)
            _motion_disp  = _dt in ("motion", "generic")
            _log          = self.logger.info if _motion_disp else self.logger.debug
            # The primary on/off state follows Home Security only where motion
            # IS the device's job (5.17). On a contact or lock device it means
            # something else, and a tamper or motion report from the same node
            # must not change it.
            if notif_event in (HS_MOTION_DETECTED, HS_MOTION_DETECTED_NL):
                _log(f"{device.name}: Motion DETECTED")
                self._safe_update(device, "motion",     value=True,  uiValue="detected")
                if _motion_disp:
                    device.updateStateOnServer("onOffState", value=True)
                    self._safe_update(device, "displayStatus", value="detected")
            elif notif_event in (HS_TAMPER, HS_TAMPER_ALT):
                _log(f"{device.name}: Tamper DETECTED")
                self._safe_update(device, "tamper",     value=True,  uiValue="tamper")
                if _motion_disp:
                    self._safe_update(device, "displayStatus", value="tamper")
            elif notif_event in (HS_INTRUSION, HS_INTRUSION_NL):
                _log(f"{device.name}: Intrusion DETECTED")
                self._safe_update(device, "motion",     value=True,  uiValue="intrusion")
                if _motion_disp:
                    device.updateStateOnServer("onOffState", value=True)
                    self._safe_update(device, "displayStatus", value="intrusion")
            elif notif_event in (HS_GLASS_BREAK, HS_GLASS_BREAK_NL):
                _log(f"{device.name}: Glass break DETECTED")
                self._safe_update(device, "motion",     value=True,  uiValue="glass break")
                if _motion_disp:
                    device.updateStateOnServer("onOffState", value=True)
                    self._safe_update(device, "displayStatus", value="glass break")
            elif notif_event == HS_IDLE:
                self._handle_home_security_idle(device, raw, _motion_disp)
            else:
                self.logger.info(
                    f"{device.name}: HOME_SECURITY event=0x{notif_event:02X} "
                    f"status=0x{notif_status:02X} (unhandled)"
                )
            self._touch(device)
            return True

        elif notif_type == NOTIF_ACCESS_CONTROL:
            _dt            = self._sensor_type(device)
            _contact_disp  = _dt in ("contact", "generic")
            _lock_disp     = _dt in ("lock", "generic")
            _log_c         = self.logger.info if _contact_disp else self.logger.debug
            _log_l         = self.logger.info if _lock_disp    else self.logger.debug
            if notif_event == AC_DOOR_OPEN:
                _log_c(f"{device.name}: Door/Window OPEN")
                self._safe_update(device, "contact",    value=True,  uiValue="open")
                self._set_primary(device, "contact", True)
                if _contact_disp:
                    self._safe_update(device, "displayStatus", value="open")
            elif notif_event == AC_DOOR_CLOSED:
                _log_c(f"{device.name}: Door/Window CLOSED")
                self._safe_update(device, "contact",    value=False, uiValue="closed")
                self._set_primary(device, "contact", False)
                if _contact_disp:
                    self._safe_update(device, "displayStatus", value="closed")
            elif notif_event in (AC_MANUAL_LOCK, AC_RF_LOCK, AC_KEYPAD_LOCK, AC_AUTO_LOCK):
                user_id = self._extract_notif_user(raw)
                user_str = f" user={user_id}" if user_id else ""
                _log_l(f"{device.name}: Lock LOCKED (event=0x{notif_event:02X}){user_str}")
                self._safe_update(device, "lockState",  value=True,  uiValue="locked")
                self._set_primary(device, "lock", True)
                if user_id is not None:
                    self._safe_update(device, "lastUser", value=user_id)
                if _lock_disp:
                    self._safe_update(device, "displayStatus", value="locked")
            elif notif_event in (AC_MANUAL_UNLOCK, AC_RF_UNLOCK, AC_KEYPAD_UNLOCK):
                user_id = self._extract_notif_user(raw)
                user_str = f" user={user_id}" if user_id else ""
                _log_l(f"{device.name}: Lock UNLOCKED (event=0x{notif_event:02X}){user_str}")
                self._safe_update(device, "lockState",  value=False, uiValue="unlocked")
                self._set_primary(device, "lock", False)
                if user_id is not None:
                    self._safe_update(device, "lastUser", value=user_id)
                if _lock_disp:
                    self._safe_update(device, "displayStatus", value="unlocked")
            elif notif_event == AC_LOCK_JAMMED:
                self.logger.warning(f"{device.name}: Lock JAMMED")
                if _lock_disp:
                    self._safe_update(device, "displayStatus", value="jammed")
            else:
                self.logger.info(
                    f"{device.name}: ACCESS_CONTROL event=0x{notif_event:02X} (unhandled)"
                )
            self._touch(device)
            return True

        elif notif_type == NOTIF_WATER:
            if notif_event in (0x01, 0x02):
                self.logger.info(f"{device.name}: Water LEAK detected")
                self._safe_update(device, "waterLeak",     value=True,  uiValue="leak")
                self._set_primary(device, "alarm", True)
                self._safe_update(device, "displayStatus", value="leak")
            elif notif_event == 0x00 or notif_status == 0x00:
                self.logger.info(f"{device.name}: Water leak CLEARED")
                self._safe_update(device, "waterLeak",     value=False, uiValue="clear")
                self._set_primary(device, "alarm", False)
                self._safe_update(device, "displayStatus", value="clear")
            else:
                self.logger.info(f"{device.name}: WATER event=0x{notif_event:02X} (no state mapping)")
            self._touch(device)
            return True

        elif notif_type == NOTIF_SMOKE:
            if notif_event in (0x01, 0x02):
                self.logger.info(f"{device.name}: Smoke DETECTED")
                self._safe_update(device, "smoke",         value=True,  uiValue="smoke")
                self._set_primary(device, "alarm", True)
                self._safe_update(device, "displayStatus", value="smoke")
            elif notif_event == 0x00:
                self.logger.info(f"{device.name}: Smoke CLEARED")
                self._safe_update(device, "smoke",         value=False, uiValue="clear")
                self._set_primary(device, "alarm", False)
                self._safe_update(device, "displayStatus", value="clear")
            else:
                self.logger.info(f"{device.name}: SMOKE event=0x{notif_event:02X} (no state mapping)")
            self._touch(device)
            return True

        elif notif_type == NOTIF_CO:
            if notif_event in (0x01, 0x02):
                self.logger.info(f"{device.name}: CO ALARM")
                self._safe_update(device, "coAlarm",       value=True,  uiValue="alarm")
                self._set_primary(device, "alarm", True)
                self._safe_update(device, "displayStatus", value="alarm")
            elif notif_event == 0x00:
                self.logger.info(f"{device.name}: CO alarm CLEARED")
                self._safe_update(device, "coAlarm",       value=False, uiValue="clear")
                self._set_primary(device, "alarm", False)
                self._safe_update(device, "displayStatus", value="clear")
            else:
                self.logger.info(f"{device.name}: CO event=0x{notif_event:02X} (no state mapping)")
            self._touch(device)
            return True

        elif notif_type == NOTIF_POWER_MANAGEMENT:
            if notif_event in (PM_REPLACE_BATTERY, PM_REPLACE_BATTERY_NOW):
                urgency = "now" if notif_event == PM_REPLACE_BATTERY_NOW else "soon"
                self.logger.warning(f"{device.name}: Battery — replace {urgency}")
                self._safe_update(device, "batteryLow", value=True)
            elif notif_event == PM_AC_DISCONNECTED:
                self.logger.warning(f"{device.name}: AC mains DISCONNECTED")
                self._set_primary(device, "power", False)
                self._safe_update(device, "displayStatus", value="AC off")
            elif notif_event == PM_AC_RECONNECTED:
                self.logger.info(f"{device.name}: AC mains RECONNECTED")
                self._set_primary(device, "power", True)
                self._safe_update(device, "displayStatus", value="AC on")
            elif notif_event == PM_OVER_CURRENT:
                self.logger.warning(f"{device.name}: Over-current DETECTED")
                self._safe_update(device, "displayStatus", value="over-current")
            elif notif_event == PM_BATTERY_CHARGING:
                self.logger.info(f"{device.name}: Battery charging")
                self._safe_update(device, "displayStatus", value="charging")
            elif notif_event == PM_BATTERY_CHARGED:
                self.logger.info(f"{device.name}: Battery fully charged")
                self._safe_update(device, "displayStatus", value="charged")
            else:
                self.logger.info(
                    f"{device.name}: POWER_MANAGEMENT event=0x{notif_event:02X} "
                    f"status=0x{notif_status:02X} (unhandled)"
                )
            self._touch(device)
            return True

        elif notif_type == NOTIF_HEAT:
            # 0x01 over-temp / heat detected, 0x02 over-temp (location provided),
            # 0x05 under-temp, 0x06 under-temp (location), 0x00 idle
            if notif_event in (0x01, 0x02):
                self.logger.warning(f"{device.name}: HEAT alarm — over-temperature")
                self._safe_update(device, "heatAlarm",     value=True,  uiValue="hot")
                self._safe_update(device, "displayStatus", value="hot")
            elif notif_event in (0x05, 0x06):
                self.logger.warning(f"{device.name}: HEAT alarm — under-temperature")
                self._safe_update(device, "heatAlarm",     value=True,  uiValue="cold")
                self._safe_update(device, "displayStatus", value="cold")
            elif notif_event == 0x00:
                self.logger.info(f"{device.name}: HEAT alarm CLEARED")
                self._safe_update(device, "heatAlarm",     value=False, uiValue="clear")
                self._safe_update(device, "displayStatus", value="clear")
            else:
                self.logger.info(
                    f"{device.name}: HEAT event=0x{notif_event:02X} (unhandled)"
                )
            self._touch(device)
            return True

        elif notif_type == NOTIF_SYSTEM:
            # 0x01 hardware failure, 0x02 software failure, 0x03 hw fail (mfgr code),
            # 0x04 sw fail (mfgr code), 0x05 heartbeat, 0x06 tampering
            labels = {0x01: "hardware failure", 0x02: "software failure",
                      0x03: "hardware failure", 0x04: "software failure",
                      0x05: "heartbeat",        0x06: "tampering"}
            label = labels.get(notif_event, f"event=0x{notif_event:02X}")
            if notif_event == 0x05:
                self.logger.debug(f"{device.name}: SYSTEM heartbeat")
            elif notif_event == 0x00:
                self.logger.info(f"{device.name}: SYSTEM event idle")
            else:
                self.logger.warning(f"{device.name}: SYSTEM {label}")
                self._safe_update(device, "displayStatus", value=label)
            self._touch(device)
            return True

        elif notif_type == NOTIF_SIREN:
            if notif_event == 0x01:
                self.logger.warning(f"{device.name}: Siren ACTIVE")
                self._safe_update(device, "sirenActive",   value=True,  uiValue="active")
                self._set_primary(device, "alarm", True)
                self._safe_update(device, "displayStatus", value="active")
            elif notif_event == 0x00:
                self.logger.info(f"{device.name}: Siren silenced")
                self._safe_update(device, "sirenActive",   value=False, uiValue="silent")
                self._set_primary(device, "alarm", False)
                self._safe_update(device, "displayStatus", value="silent")
            else:
                self.logger.info(f"{device.name}: SIREN event=0x{notif_event:02X} (no state mapping)")
            self._touch(device)
            return True

        elif notif_type == NOTIF_WATER_VALVE:
            # 0x01 = valve operation, 0x02 = master valve operation,
            # 0x03 = short circuit, 0x04 = current alarm, 0x05 = master current alarm
            if notif_event in (0x01, 0x02):
                self.logger.info(f"{device.name}: Water valve operating")
                self._safe_update(device, "valveOpen",     value=True,  uiValue="operating")
                self._safe_update(device, "displayStatus", value="valve operating")
            elif notif_event in (0x03, 0x04, 0x05):
                self.logger.warning(f"{device.name}: Water valve fault (event=0x{notif_event:02X})")
                self._safe_update(device, "displayStatus", value="valve fault")
            elif notif_event == 0x00:
                self.logger.info(f"{device.name}: Water valve idle")
                self._safe_update(device, "valveOpen",     value=False, uiValue="idle")
                self._safe_update(device, "displayStatus", value="valve idle")
            else:
                self.logger.info(f"{device.name}: WATER_VALVE event=0x{notif_event:02X} (no state mapping)")
            self._touch(device)
            return True

        elif notif_type == NOTIF_GAS:
            if notif_event in (0x01, 0x02, 0x03, 0x04):
                self.logger.warning(f"{device.name}: GAS leak detected")
                self._safe_update(device, "gasLeak",       value=True,  uiValue="leak")
                self._set_primary(device, "alarm", True)
                self._safe_update(device, "displayStatus", value="gas leak")
            elif notif_event == 0x00:
                self.logger.info(f"{device.name}: Gas alarm CLEARED")
                self._safe_update(device, "gasLeak",       value=False, uiValue="clear")
                self._set_primary(device, "alarm", False)
                self._safe_update(device, "displayStatus", value="clear")
            else:
                self.logger.info(f"{device.name}: GAS event=0x{notif_event:02X} (no state mapping)")
            self._touch(device)
            return True

        elif notif_type in (NOTIF_APPLIANCE, NOTIF_HOME_HEALTH, NOTIF_WEATHER):
            # No dedicated state column; surface via displayStatus + log line so users
            # who care can still trigger on the message string. event=0 always = idle.
            type_name = NOTIF_TYPE_NAMES.get(notif_type, f"0x{notif_type:02X}")
            if notif_event == 0x00:
                self.logger.debug(f"{device.name}: {type_name} idle")
                self._safe_update(device, "displayStatus", value="clear")
            else:
                self.logger.info(
                    f"{device.name}: {type_name} event=0x{notif_event:02X}"
                )
                self._safe_update(
                    device, "displayStatus",
                    value=f"{type_name.lower()} 0x{notif_event:02X}",
                )
            self._touch(device)
            return True

        # Unknown notification type — log for investigation. Capture the raw
        # bytes here and return True: the specific line above is more useful
        # than the generic "Unhandled CC" fallback, which would otherwise log
        # a second, near-duplicate line for the same report.
        type_name = NOTIF_TYPE_NAMES.get(notif_type, f"0x{notif_type:02X}")
        self.logger.info(
            f"{device.name}: NOTIFICATION {type_name} "
            f"status=0x{notif_status:02X} event=0x{notif_event:02X} (unhandled)"
        )
        self._safe_update(device, "rawLastReport",
                          value=" ".join(f"{b:02X}" for b in raw))
        self._touch(device)
        return True

    def _handle_home_security_idle(self, device, raw, motion_is_primary):
        """A Home Security "idle" (event 0x00): something has ended.

        The first event parameter names WHICH event ended, so only that one is
        cleared: motion, intrusion or glass break clear "motion", a tamper
        clears "tamper". An idle with no parameter (older devices) clears both.
        This is the same rule zwave-js uses. Before 5.17 every idle cleared
        both, so motion ending hid a tamper that was still active.

        Only cleared events are written. The local device object's states are
        not refreshed by updateStateOnServer, so what is still active is read
        from the states as they were before this report, minus what it cleared.
        """
        named = self._extract_idle_event(raw)
        if named is None:
            clear_motion, clear_tamper = True, True
        else:
            clear_motion = named in HS_MOTION_FAMILY
            clear_tamper = named in (HS_TAMPER, HS_TAMPER_ALT)
            if not (clear_motion or clear_tamper):
                self.logger.debug(
                    f"{device.name}: Home security idle for event 0x{named:02X} "
                    f"(no state of its own here)")
                return

        what = ("all clear" if named is None
                else f"event 0x{named:02X} ended")
        self.logger.debug(f"{device.name}: Home security idle ({what})")

        if clear_motion:
            self._safe_update(device, "motion", value=False, uiValue="clear")
            if motion_is_primary:
                device.updateStateOnServer("onOffState", value=False)
        if clear_tamper:
            self._safe_update(device, "tamper", value=False, uiValue="clear")

        if motion_is_primary:
            motion_left = not clear_motion and bool(device.states.get("motion"))
            tamper_left = not clear_tamper and bool(device.states.get("tamper"))
            status = "detected" if motion_left else "tamper" if tamper_left else "clear"
            self._safe_update(device, "displayStatus", value=status)

    @staticmethod
    def _extract_idle_event(raw) -> int | None:
        """The event an idle notification says has ended, or None if it names
        none. Same layout as _extract_notif_user: raw[8] holds the event
        parameter length in its low 5 bits, raw[9] is the first parameter."""
        if len(raw) >= 10 and (raw[8] & 0x1F) >= 1:
            return raw[9]
        return None

    def _handle_battery(self, device, raw) -> bool:
        """
        BATTERY_REPORT (CC=0x80, cmd=0x03)
        [0x80, 0x03, level]
        level: 0-100 = battery %   0xFF = battery low warning from device
        batteryLow is set True when level is 0xFF sentinel or <= 20%.
        For sensorType=battery devices, displayStatus and onOffState are also updated.
        """
        if len(raw) < 3:
            return False

        raw_level = raw[2]
        if raw_level == 0xFF:
            level  = 1
            is_low = True
            ui_str = "LOW"
            self.logger.warning(f"{device.name}: Battery LOW warning received from device")
        else:
            level  = raw_level
            is_low = level <= getattr(self, "low_batt_pct", 20)
            ui_str = f"{level}%"
            self.logger.info(f"{device.name}: Battery = {level}%")

        # _safe_update: the Plug/Relay type does not declare battery/batteryLow
        # (mains-powered), so a stray BATTERY report to a plug would otherwise
        # raise a client "illegal state key" error.
        self._safe_update(device, "battery", value=level, uiValue=ui_str)
        self._safe_update(device, "batteryLow", value=is_low)

        dev_type = self._sensor_type(device)
        if dev_type == "battery":
            self._safe_update(device, "displayStatus", value=ui_str)
            device.updateStateOnServer("onOffState",    value=not is_low)
            device.updateStateImageOnServer(
                indigo.kStateImageSel.SensorTripped if is_low
                else indigo.kStateImageSel.SensorOn
            )

        self._touch(device)
        return True

    def _handle_meter(self, device, raw) -> bool:
        """
        METER_REPORT v2/v3 (CC=0x32, cmd=0x02)
        Byte layout:
          [0x32, 0x02, meter_type_rate, prec_scale_size, value_bytes...]
          meter_type_rate: bit [7]=Scale2  bits [6:5]=rate_type  [4:0]=meter_type
          prec_scale_size: bits [7:5]=precision  [4:3]=scale_lsb  [2:0]=size
          v3 full scale (3-bit): Scale2 << 2 | scale_lsb
            0=kWh  1=kVAh  2=W  3=pulse  4=V  5=A
        """
        if len(raw) < 6:
            return False

        meter_type_rate = raw[2]
        prec_scale_size = raw[3]
        meter_type      = meter_type_rate & 0x1F
        size            = prec_scale_size & 0x07
        scale_lsb       = (prec_scale_size >> 3) & 0x03
        scale2_bit      = (meter_type_rate   >> 7) & 0x01   # v3 MSB of scale
        scale           = (scale2_bit << 2) | scale_lsb
        precision       = (prec_scale_size >> 5) & 0x07

        if len(raw) < 4 + size:
            return False

        value_bytes = raw[4:4 + size]
        try:
            if   size == 1: raw_val = struct.unpack(">b", bytes(value_bytes))[0]
            elif size == 2: raw_val = struct.unpack(">h", bytes(value_bytes))[0]
            elif size == 4: raw_val = struct.unpack(">i", bytes(value_bytes))[0]
            else:           return False
        except struct.error as e:
            self.logger.error(f"{device.name}: METER parse error: {e}")
            return False

        value = raw_val / (10 ** precision)

        if meter_type == METER_ELECTRIC:
            scale_info = METER_ELECTRIC_SCALES.get(scale)
            if scale_info:
                state_key, unit = scale_info
                ui_str = f"{value:.3f} {unit}"
                self.logger.info(f"{device.name}: {state_key} = {ui_str}")
                self._safe_update(device, state_key,       value=round(value, 3), uiValue=ui_str)
                # Energy/Plug devices report W, V, A and kWh in turn — letting
                # each drive displayStatus makes it flap. Show power only for
                # those types; other types show whatever they just reported.
                dev_type = self._sensor_type(device)
                if dev_type not in ("energy", "plug") or state_key == "watts":
                    self._safe_update(device, "displayStatus", value=ui_str)
                self._touch(device)
                return True

        elif meter_type == METER_GAS:
            scale_info = METER_GAS_SCALES.get(scale)
            if scale_info:
                state_key, unit = scale_info
                ui_str = f"{value:.3f} {unit}"
                self.logger.info(f"{device.name}: gas = {ui_str}")
                self._safe_update(device, state_key,       value=round(value, 3), uiValue=ui_str)
                self._safe_update(device, "displayStatus", value=ui_str)
                self._touch(device)
                return True

        elif meter_type == METER_WATER:
            scale_info = METER_WATER_SCALES.get(scale)
            if scale_info:
                state_key, unit = scale_info
                ui_str = f"{value:.3f} {unit}"
                self.logger.info(f"{device.name}: water = {ui_str}")
                self._safe_update(device, state_key,       value=round(value, 3), uiValue=ui_str)
                self._safe_update(device, "displayStatus", value=ui_str)
                self._touch(device)
                return True

        self.logger.info(
            f"{device.name}: METER type=0x{meter_type:02X} scale={scale} "
            f"value={value} (unhandled meter type or scale)"
        )
        return False

    def _handle_switch_binary(self, device, raw) -> bool:
        """
        SWITCH_BINARY_REPORT (CC=0x25, cmd=0x03)
        v1: [0x25, 0x03, value]
        v2: [0x25, 0x03, value, target_value, duration]
        value: 0x00=off  0xFF=on
        """
        if len(raw) < 3:
            return False

        is_on = (raw[2] != 0x00)
        label = "on" if is_on else "off"
        self.logger.info(f"{device.name}: Switch = {label}")
        self._safe_update(device, "switchState",   value=is_on, uiValue=label)
        self._set_primary(device, "switch", is_on)
        self._safe_update(device, "displayStatus", value=label)
        self._touch(device)
        return True

    def _handle_switch_multilevel(self, device, raw) -> bool:
        """
        SWITCH_MULTILEVEL_REPORT (CC=0x26, cmd=0x03)
        [0x26, 0x03, value]
        value: 0-99=dim level  0xFF=restore last non-zero level
        """
        if len(raw) < 3:
            return False

        raw_val     = raw[2]
        level       = 99 if raw_val == 0xFF else min(raw_val, 99)
        is_on       = level > 0
        display_str = f"{level}%" if is_on else "off"
        self.logger.info(f"{device.name}: Dim level = {level}%")
        self._safe_update(device, "dimLevel",      value=level, uiValue=f"{level}%")
        self._safe_update(device, "switchState",   value=is_on)
        self._set_primary(device, "switch", is_on)
        self._safe_update(device, "displayStatus", value=display_str)
        self._touch(device)
        return True

    def _handle_basic(self, device, raw) -> bool:
        """
        BASIC_REPORT (CC=0x20, cmd=0x03) and BASIC_SET (cmd=0x01)
        [0x20, cmd, value]
        value: 0=off  1-99=on/dim  0xFF=on (full)
        Legacy catch-all on older devices; BASIC_SET is also what many relays
        (Zooz ZEN5x family etc.) send to association groups on input change.
        """
        if len(raw) < 3:
            return False

        raw_val = raw[2]
        # 0x00 = off, 0x01-0x63 = level, 0xFF = on(full). 0x64-0xFE are
        # reserved — clamp to 99 like the SWITCH_MULTILEVEL handler rather
        # than storing an out-of-range dim level.
        level   = 99 if raw_val == 0xFF else min(raw_val, 99)
        is_on   = level > 0
        label   = "on" if is_on else "off"
        verb    = "set" if raw[1] == CMD_BASIC_SET else "report"
        self.logger.info(f"{device.name}: Basic {verb} = {level} ({label})")
        self._safe_update(device, "dimLevel",    value=level, uiValue=str(level))
        self._safe_update(device, "switchState", value=is_on, uiValue=label)
        device.updateStateOnServer("onOffState", value=is_on)
        self._touch(device)
        return True

    def _handle_barrier(self, device, raw) -> bool:
        """
        BARRIER_OPERATOR_REPORT (CC=0x66, cmd=0x03)
        [0x66, 0x03, state]
        state: 0x00=closed  0x01-0x63=open %  0xFC=closing  0xFD=stopped
               0xFE=opening  0xFF=open
        Garage doors / gates (GoControl GD00Z and similar). Read-only here —
        door commands stay with whatever natively controls the node.
        """
        if len(raw) < 3:
            return False

        state = raw[2]
        if state == 0x00:
            label, is_open = "closed", False
        elif state == 0xFC:
            label, is_open = "closing", True
        elif state == 0xFD:
            label, is_open = "stopped", True
        elif state == 0xFE:
            label, is_open = "opening", True
        elif state == 0xFF:
            label, is_open = "open", True
        else:
            label, is_open = f"open {min(state, 99)}%", True

        self.logger.info(f"{device.name}: Barrier = {label}")
        self._safe_update(device, "contact", value=is_open,
                          uiValue="open" if is_open else "closed")
        self._set_primary(device, "contact", is_open)
        self._safe_update(device, "displayStatus", value=label)
        self._touch(device)
        return True

    def _handle_wake_up(self, device, cmd_func, raw) -> bool:
        """
        WAKE_UP command class (CC=0x84)
        CMD 0x07  WAKE_UP_NOTIFICATION      [0x84, 0x07]
                  Device woke up and is ready to receive queued commands.
        CMD 0x06  WAKE_UP_INTERVAL_REPORT   [0x84, 0x06, b1, b2, b3, node_id]
                  interval_s = (b1 << 16) | (b2 << 8) | b3
        """
        if cmd_func == CMD_WAKE_UP_NOTIFICATION:
            self.logger.debug(f"{device.name}: Wake-up notification (device is awake)")
            self._touch(device)
            return True

        if cmd_func == CMD_WAKE_UP_INTERVAL_REPORT:
            if len(raw) < 5:
                return False
            interval = (raw[2] << 16) | (raw[3] << 8) | raw[4]
            minutes  = interval // 60
            seconds  = interval % 60
            ui_str   = f"{minutes}m {seconds}s" if minutes else f"{interval}s"
            self.logger.info(f"{device.name}: Wake-up interval = {interval}s ({ui_str})")
            # _safe_update: Plug/Relay type does not declare wakeUpInterval.
            self._safe_update(device, "wakeUpInterval", value=interval, uiValue=ui_str)
            self._touch(device)
            return True

        return False

    def _handle_central_scene(self, device, raw) -> bool:
        """
        CENTRAL_SCENE_NOTIFICATION (CC=0x5B, cmd=0x03)
        v1/v2: [0x5B, 0x03, seq_no, key_attributes, scene_number]
        key_attributes bits [2:0]: action (0=pressed, 1=released, 2=held, 3=double, ...)
        bit 7 of key_attributes = slow_refresh flag (ignore for our purposes)
        Fires whenever a button on a scene controller (WallMote, remote, etc.) is used.
        """
        if len(raw) < 5:
            return False

        seq_no        = raw[2]
        key_attr_byte = raw[3]
        scene_number  = raw[4]
        action_code   = key_attr_byte & 0x07   # strip slow_refresh bit

        action_str = CENTRAL_SCENE_KEY_ACTIONS.get(action_code, f"action_{action_code}")
        ts         = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        disp_str   = f"S{scene_number} {action_str}"

        self.logger.info(
            f"{device.name}: Scene {scene_number} — {action_str} (seq={seq_no})"
        )
        self._safe_update(device, "lastScene",       value=scene_number)
        self._safe_update(device, "lastSceneAction", value=action_str)
        self._safe_update(device, "sceneTimestamp",  value=ts)
        self._safe_update(device, "displayStatus",    value=disp_str)
        # onOffState: True on press/held/double, False on release
        self._set_primary(device, "scene", (action_code != CS_KEY_RELEASED))
        self._touch(device)
        return True

    @staticmethod
    def _decode_door_condition(door_condition) -> tuple[bool, bool, bool]:
        """Return (door_closed, bolt_locked, latch_closed) from the Door Lock
        Operation Report door-condition byte (SDS13781): bit 0 Door 1=closed,
        bit 1 Bolt 0=locked, bit 2 Latch 1=closed."""
        door_closed  = bool(door_condition & 0x01)
        bolt_locked  = not bool((door_condition >> 1) & 0x01)
        latch_closed = bool((door_condition >> 2) & 0x01)
        return door_closed, bolt_locked, latch_closed

    def _handle_door_lock(self, device, raw) -> bool:
        """
        DOOR_LOCK_OPERATION_REPORT (CC=0x62, cmd=0x03)
        v1:  [0x62, 0x03, mode]
        v2+: [0x62, 0x03, mode, handles_mode, door_condition, timeout_min, timeout_sec]
        mode: 0x00=unsecured  0x01=unsecured+timeout  0x10=inside-handle  0xFF=secured

        door_condition byte (raw[4], v2+ only), per the Door Lock CC spec
        (SDS13781) — decoded by _decode_door_condition():
          bit 0 Door:  0 = open,   1 = closed
          bit 1 Bolt:  0 = locked, 1 = unlocked
          bit 2 Latch: 0 = open,   1 = closed
        Before v5.15 the latch bit was read the wrong way round.
        """
        if len(raw) < 3:
            return False

        mode      = raw[2]
        is_locked = (mode == 0xFF)
        label     = "locked" if is_locked else "unlocked"

        self.logger.info(f"{device.name}: Lock {label} (mode=0x{mode:02X})")
        self._safe_update(device, "lockState",     value=is_locked, uiValue=label)
        self._safe_update(device, "lockMode",      value=mode)
        self._set_primary(device, "lock", is_locked)
        self._safe_update(device, "displayStatus", value=label)
        device.updateStateImageOnServer(
            indigo.kStateImageSel.SensorTripped if is_locked
            else indigo.kStateImageSel.SensorOff
        )

        # v2+ door condition bitmask
        if len(raw) >= 5:
            door_condition = raw[4]
            door_closed, bolt_locked, latch_closed = \
                self._decode_door_condition(door_condition)
            self.logger.debug(
                f"{device.name}: door_condition=0x{door_condition:02X} "
                f"door={'closed' if door_closed else 'open'} "
                f"bolt={'locked' if bolt_locked else 'unlocked'} "
                f"latch={'closed' if latch_closed else 'open'}"
            )
            self._safe_update(
                device, "boltState",  value=bolt_locked,
                uiValue="locked" if bolt_locked else "unlocked"
            )
            self._safe_update(
                device, "latchState", value=latch_closed,
                uiValue="closed" if latch_closed else "open"
            )

        self._touch(device)
        return True

    def _handle_scene_activation(self, device, raw) -> bool:
        """
        SCENE_ACTIVATION_SET (CC=0x2B, cmd=0x01)
        [0x2B, 0x01, scene_id, dimming_duration]
        Older scene CC; sent by some controllers as well as / instead of CENTRAL_SCENE.
        Treated as a single-press of `scene_id`.
        """
        if len(raw) < 3:
            return False
        scene_id = raw[2]
        ts       = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.logger.info(f"{device.name}: SceneActivation Set scene={scene_id}")
        self._safe_update(device, "lastScene",       value=scene_id)
        self._safe_update(device, "lastSceneAction", value="activated")
        self._safe_update(device, "sceneTimestamp",  value=ts)
        self._safe_update(device, "displayStatus",    value=f"S{scene_id} activated")
        self._set_primary(device, "scene", True)
        self._touch(device)
        return True

    def _handle_thermostat_mode(self, device, raw) -> bool:
        """
        THERMOSTAT_MODE_REPORT (CC=0x40, cmd=0x03)
        [0x40, 0x03, mode_byte (and optional manufacturer-specific data byte/s)]
        bits[4:0] of mode_byte = mode value
        """
        if len(raw) < 3:
            return False
        mode  = raw[2] & 0x1F
        label = THERMOSTAT_MODES.get(mode, f"mode_0x{mode:02X}")
        self.logger.info(f"{device.name}: Thermostat mode = {label}")
        self._safe_update(device, "thermostatMode",  value=label)
        self._safe_update(device, "displayStatus",   value=label)
        self._touch(device)
        return True

    def _handle_thermostat_op_state(self, device, raw) -> bool:
        """
        THERMOSTAT_OPERATING_STATE_REPORT (CC=0x42, cmd=0x03)
        [0x42, 0x03, state]
        """
        if len(raw) < 3:
            return False
        state = raw[2]
        label = THERMOSTAT_OP_STATES.get(state, f"state_0x{state:02X}")
        self.logger.info(f"{device.name}: Thermostat op state = {label}")
        self._safe_update(device, "thermostatOpState", value=label)
        self._safe_update(device, "displayStatus",     value=label)
        self._touch(device)
        return True

    def _handle_thermostat_setpoint(self, device, raw) -> bool:
        """
        THERMOSTAT_SETPOINT_REPORT (CC=0x43, cmd=0x03)
        [0x43, 0x03, setpoint_type, prec_scale_size, value_bytes...]
        Same prec_scale_size encoding as SENSOR_MULTILEVEL.
        scale: 0=degC  1=degF
        """
        if len(raw) < 5:
            return False
        sp_type         = raw[2] & 0x0F
        prec_scale_size = raw[3]
        size            = prec_scale_size & 0x07
        scale           = (prec_scale_size >> 3) & 0x03
        precision       = (prec_scale_size >> 5) & 0x07
        if len(raw) < 4 + size:
            return False

        value_bytes = raw[4:4 + size]
        try:
            if   size == 1: raw_val = struct.unpack(">b", bytes(value_bytes))[0]
            elif size == 2: raw_val = struct.unpack(">h", bytes(value_bytes))[0]
            elif size == 4: raw_val = struct.unpack(">i", bytes(value_bytes))[0]
            else:           return False
        except struct.error as e:
            self.logger.error(f"{device.name}: THERMOSTAT_SETPOINT parse error: {e}")
            return False

        value         = raw_val / (10 ** precision)
        reported_unit = "degC" if scale == 0 else "degF"
        # Convert to user's preferred unit if it differs
        if reported_unit != self.temp_unit:
            if self.temp_unit == "degF":
                value = value * 9.0 / 5.0 + 32.0
            else:
                value = (value - 32.0) * 5.0 / 9.0
            precision = max(precision, 1)
        unit  = self.temp_unit
        dp    = max(0, precision)
        ui    = f"{value:.{dp}f} {unit}"
        type_label = THERMOSTAT_SETPOINT_TYPES.get(sp_type, f"type_0x{sp_type:02X}")

        self.logger.info(f"{device.name}: Thermostat setpoint ({type_label}) = {ui}")
        self._safe_update(device, "thermostatSetpoint", value=round(value, dp), uiValue=ui)
        self._safe_update(device, "thermostatSetpointType", value=type_label)
        self._safe_update(device, "displayStatus",      value=ui)
        self._touch(device)
        return True

    def _handle_version(self, device, raw) -> bool:
        """
        VERSION_REPORT (CC=0x86, cmd=0x12)
        v1: [0x86, 0x12, library_type, protocol_ver, protocol_sub, app_ver, app_sub]
        v2: appends hw_version + n_firmware + per-firmware (ver, sub) pairs.
        We surface protocol and app version as a single "x.y / a.b" string for diagnostics.
        """
        if len(raw) < 7:
            return False
        proto_ver = f"{raw[3]}.{raw[4]:02d}"
        app_ver   = f"{raw[5]}.{raw[6]:02d}"
        ver_str   = f"app {app_ver} / proto {proto_ver}"
        self.logger.info(f"{device.name}: VERSION = {ver_str}")
        self._safe_update(device, "firmwareVersion", value=ver_str)
        self._touch(device)
        return True

    # ==========================================================================
    # Stale device detection
    # ==========================================================================

    def _check_stale_devices(self):
        """
        Called every 60 seconds by runConcurrentThread.
        A device is stale if lastUpdate is older than stale_hours.
        Logs a warning the first time each device goes stale and sets
        deviceOnline=False.  _touch() clears the stale flag and restores
        deviceOnline=True when any report arrives.
        """
        if not self.stale_enabled:
            # Detection turned off — clear any devices left flagged offline so
            # they aren't stranded showing "offline" forever.
            if self.stale_device_ids:
                for dev in indigo.devices.iter("self"):
                    if dev.id in self.stale_device_ids:
                        dev.updateStateOnServer("deviceOnline", value=True, uiValue="online")
                self.stale_device_ids.clear()
            return

        threshold = timedelta(hours=self.stale_hours)
        now       = datetime.now()

        for dev in indigo.devices.iter("self"):
            last_str = dev.states.get("lastUpdate", "")
            if not last_str:
                continue   # never had a report — cannot determine staleness

            try:
                last_dt = datetime.strptime(last_str, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue

            age      = now - last_dt
            is_stale = age > threshold

            if is_stale and dev.id not in self.stale_device_ids:
                # Newly stale — log once and mark offline
                self.stale_device_ids.add(dev.id)
                hours_ago = age.total_seconds() / 3600
                self.logger.warning(
                    f"{dev.name}: No report for {hours_ago:.1f}h "
                    f"(threshold {self.stale_hours}h) — may be offline or out of range"
                )
                dev.updateStateOnServer("deviceOnline", value=False, uiValue="offline")

            elif not is_stale and dev.id in self.stale_device_ids:
                # Threshold was raised while device was flagged — clear without logging
                self.stale_device_ids.discard(dev.id)
                dev.updateStateOnServer("deviceOnline", value=True, uiValue="online")

    # ==========================================================================
    # Menu: Simulate Z-Wave Report
    # ==========================================================================

    def get_sim_device_list(self, filter="", values_dict=None, type_id="", target_id=0):
        """ConfigUI callback — returns all plugin devices for the simulate dialog."""
        result = []
        for dev in indigo.devices.iter("self"):
            node_id = self._get_node_id(dev)
            if node_id:
                result.append((str(dev.id), f"{dev.name}  (Node {node_id})"))
        return result if result else [("none", "-- No plugin devices configured --")]

    def simulateReport(self, values_dict, type_id):
        """
        Menu: Simulate Z-Wave Report
        Feeds user-supplied hex bytes directly into _route_zwave_report() for
        the selected plugin device, exactly as if real hardware had sent them.
        Returns values_dict to keep the dialog open for further testing.

        Example byte sequences:
          Temperature 21.5 degC:      31 05 01 22 00 D7
          Humidity 35.1%:             31 05 05 22 01 5F
          Motion detected (NOTIF):    71 05 00 00 00 FF 07 07 00
          Motion cleared  (NOTIF):    71 05 00 00 00 FF 07 00 00
          Door open       (NOTIF):    71 05 00 00 00 FF 06 16 00
          Door closed     (NOTIF):    71 05 00 00 00 FF 06 17 00
          Lock locked     (CC 0x62):  62 03 FF
          Lock unlocked   (CC 0x62):  62 03 00
          Scene 1 pressed (WallMote): 5B 03 01 00 01
          Scene 2 double  (WallMote): 5B 03 02 03 02
          Battery 85%:                80 03 55
          Battery LOW sentinel:       80 03 FF
          Wake-up interval 5min:      84 06 00 01 2C 6F
          Wake-up notification:       84 07
        """
        try:
            dev_id_str = str(values_dict.get("deviceId", "")).strip()
            hex_input  = str(values_dict.get("hexBytes",  "")).strip()

            if not dev_id_str or dev_id_str == "none" or not hex_input:
                self.logger.error("Simulate: select a device and enter hex bytes")
                return values_dict

            try:
                device = indigo.devices[int(dev_id_str)]
            except (KeyError, ValueError):
                self.logger.error(f"Simulate: device id '{dev_id_str}' not found")
                return values_dict

            node_id = self._get_node_id(device)
            if not node_id:
                self.logger.error("Simulate: device has no valid node ID")
                return values_dict

            try:
                raw = [int(b, 16) for b in hex_input.split()]
            except ValueError as e:
                self.logger.error(
                    f"Simulate: invalid hex — {e}  "
                    f"(expected space-separated bytes, e.g. 31 05 01 22 00 D7)"
                )
                return values_dict

            if len(raw) < 2:
                self.logger.error("Simulate: need at least 2 bytes (command class + command)")
                return values_dict

            cmd_class = raw[0]
            cmd_func  = raw[1]
            hex_str   = " ".join(f"{b:02X}" for b in raw)

            self.logger.info(
                f"Simulate: -> '{device.name}' [Node {node_id}] "
                f"CC=0x{cmd_class:02X} func=0x{cmd_func:02X} [{hex_str}]"
            )
            self._route_zwave_report(device, node_id, cmd_class, cmd_func, raw, hex_str)

        except Exception as e:
            self.logger.error(f"Simulate: unexpected error — {e}", exc_info=True)

        return values_dict   # keeps the dialog open for further testing

    # ==========================================================================
    # Helpers
    # ==========================================================================

    def _extract_node_and_bytes(self, cmd) -> tuple[int | None, list[int]]:
        """
        Extract node_id and raw Z-Wave command bytes from cmd dict.

        When subscribeToIncoming() is active, Indigo delivers the full Z-Wave
        serial API frame rather than just the command payload.
        APPLICATION_COMMAND_HANDLER frames are detected and unwrapped:
          [01, LEN, 00, 04, rxStatus, srcNode, cmdLen, cmd_bytes..., checksum]
           ^SOF         ^FUNC=0x04    ^node    ^len    ^-- actual Z-Wave here

        For plugin-owned devices (without subscribeToIncoming), the bytes field
        already contains just the command payload — no unwrapping needed.
        """
        node_id = cmd.get("nodeId",
                  cmd.get("sourceNodeId",
                  cmd.get("node_id", None)))

        # node_to_device is int-keyed (from int(nodeId)); coerce here so a
        # node_id delivered as a string still matches the map instead of
        # silently dropping every report for that node.
        if node_id is not None:
            try:
                node_id = int(node_id)
            except (TypeError, ValueError):
                node_id = None

        raw = list(cmd.get("bytes",
               cmd.get("cmdBytes",
               cmd.get("rawBytes", []))))

        # Detect and unwrap Z-Wave serial API frame.
        # SOF=0x01 at byte 0, FUNC_ID_APPLICATION_COMMAND_HANDLER=0x04 at byte 3.
        # No valid Z-Wave command class uses 0x01, so this detection is safe.
        if len(raw) >= 8 and raw[0] == 0x01 and raw[3] == 0x04:
            cmd_len = raw[6]
            if len(raw) >= 7 + cmd_len:
                raw = raw[7:7 + cmd_len]

        return node_id, raw

    def _extract_notif_user(self, raw) -> int | None:
        """
        Extract user slot ID from a NOTIFICATION_REPORT event params field.
        Frame layout: [..., notif_event, properties, event_param_1, ...]
        raw[7]=event, raw[8]=properties, raw[9]=user_id (if params_len >= 1).
        The properties byte carries the event-params length in bits [4:0]; the
        upper bits are the Sequence Number flag + reserved and must be masked
        off before using it as a length.
        Returns None if no event params are present.
        User 0 = no user / unknown; 251 = master code; 1-250 = regular slots.
        """
        if len(raw) >= 10 and (raw[8] & 0x1F) >= 1:
            user_id = raw[9]
            return user_id if user_id > 0 else None
        return None

    def _get_node_id(self, device) -> int | None:
        node_str = device.pluginProps.get("nodeId", "").strip()
        return int(node_str) if node_str.isdigit() else None

    def _rebuild_node_map(self):
        """Rebuild node_id -> [device_id, ...] map from all plugin devices."""
        self.node_to_device = {}
        for device in indigo.devices.iter("self"):
            node_id = self._get_node_id(device)
            if node_id:
                self.node_to_device.setdefault(node_id, [])
                if device.id not in self.node_to_device[node_id]:
                    self.node_to_device[node_id].append(device.id)

    def _touch(self, device):
        """Update lastUpdate, mark device online, and clear any stale flag.

        Any report proves the sensor is alive, so deviceOnline goes True here
        whether or not the device was ever flagged stale. Before v5.15 it was
        only set on the way back from stale, so a device that had never gone
        quiet could sit at the state's default (False) and read as offline.
        """
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        device.updateStateOnServer("lastUpdate", value=ts)
        was_stale = device.id in self.stale_device_ids
        self.stale_device_ids.discard(device.id)
        self._mark_online(device, force=was_stale)
        if was_stale:
            self.logger.info(f"{device.name}: Back online (report received)")

    def _mark_online(self, device, force=False):
        """Set deviceOnline True, skipping the write when it already is True
        so every report does not add a history row. force=True always writes
        (the device's cached states may predate the stale path's False).
        Every device type declares deviceOnline in Devices.xml."""
        if force or device.states.get("deviceOnline") is not True:
            device.updateStateOnServer("deviceOnline", value=True, uiValue="online")

    def _init_online_state(self, device):
        """At device start, set deviceOnline True unless the device is already
        past the stale threshold — that one is left for _check_stale_devices,
        which marks it offline and logs the warning once. The quiet path is
        the only place a device is set offline."""
        if self.stale_enabled:
            last_str = device.states.get("lastUpdate", "") or ""
            try:
                last_dt = datetime.strptime(last_str, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                last_dt = None
            if last_dt is not None and \
                    datetime.now() - last_dt > timedelta(hours=self.stale_hours):
                return
        self._mark_online(device)

    # -------------------------------------------------------------------------
    # Menu handlers
    # -------------------------------------------------------------------------

    def get_support_device_list(self, filter="", values_dict=None, type_id="", target_id=0):
        """ConfigUI callback — all plugin devices for the support report dialog."""
        result = []
        for dev in indigo.devices.iter("self"):
            node_id = self._get_node_id(dev)
            if node_id:
                result.append((str(dev.id), f"{dev.name}  (Node {node_id})"))
        return result if result else [("none", "-- No plugin devices configured --")]

    def generateSupportReport(self, values_dict, type_id):
        """
        Menu: Generate Indigo Support Report
        Dumps all available Z-Wave device info to the Indigo log in a format
        ready to paste into an Indigo forum post for Matt and Jay to add native
        device support. Covers: plugin device states, native device properties,
        Z-Wave owner props (manufacturer ID, product type/ID, supported CCs),
        and native device states.
        """
        try:
            dev_id_str = str(values_dict.get("deviceId", "")).strip()
            if not dev_id_str or dev_id_str == "none":
                self.logger.error("Support Report: select a plugin device first")
                return values_dict

            try:
                plugin_dev = indigo.devices[int(dev_id_str)]
            except (KeyError, ValueError):
                self.logger.error(f"Support Report: device id '{dev_id_str}' not found")
                return values_dict

            w   = 90
            sep = "=" * w

            lines = [
                sep,
                "  Z-Wave Device Support Report".center(w),
                "  Paste into the Indigo forum to request native device support".center(w),
                sep,
                f"  Generated:       {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"  Plugin Version:  {self.pluginVersion}",
                f"  Indigo Version:  {indigo.server.version}",
                "",
                "--- Plugin Device ---",
                f"  Name:            {plugin_dev.name}",
                f"  Type ID:         {plugin_dev.deviceTypeId}",
                f"  Sensor Type:     {self._sensor_type(plugin_dev)}",
                f"  Node ID:         {self._get_node_id(plugin_dev)}",
                f"  Endpoint:        {plugin_dev.pluginProps.get('endpointId', '').strip() or '(none)'}",
                f"  Last Update:     {plugin_dev.states.get('lastUpdate', '(never)')}",
                f"  Raw Last Report: {plugin_dev.states.get('rawLastReport', '(none)')}",
                "",
                "--- Plugin Device States ---",
            ]
            for k, v in sorted(plugin_dev.states.items()):
                lines.append(f"  {k:<30} {v}")

            lines += ["", "--- Native Z-Wave Device ---"]

            source_id_str = plugin_dev.pluginProps.get("sourceDeviceId", "").strip()
            if source_id_str and source_id_str.isdigit() and int(source_id_str) in indigo.devices:
                src = indigo.devices[int(source_id_str)]
                lines += [
                    f"  Name:            {src.name}",
                    f"  Indigo ID:       {src.id}",
                    f"  Address/Node:    {getattr(src, 'address', '(unknown)')}",
                    f"  Model:           {getattr(src, 'model', '(unknown)')}",
                    f"  Sub-Model:       {getattr(src, 'subModel', '(unknown)')}",
                    f"  Description:     {src.description or '(none)'}",
                    f"  Protocol:        {src.protocol}",
                    f"  Plugin ID:       {src.pluginId}",
                    "",
                    "--- Native Device Z-Wave Properties (ownerProps) ---",
                    "  (contains: manufacturer ID, product type/ID, supported command classes)",
                ]
                try:
                    for k, v in sorted(dict(src.ownerProps).items()):
                        lines.append(f"  {k:<44} {v}")
                except Exception as e:
                    lines.append(f"  (could not read ownerProps: {e})")

                lines += ["", "--- Native Device States ---"]
                try:
                    for k, v in sorted(src.states.items()):
                        lines.append(f"  {k:<30} {v}")
                except Exception as e:
                    lines.append(f"  (could not read states: {e})")

                lines += ["", "--- Native Device Global Props (all plugin props) ---"]
                try:
                    for plugin_id_key, props in src.globalProps.items():
                        lines.append(f"  [{plugin_id_key}]")
                        for k, v in sorted(dict(props).items()):
                            lines.append(f"    {k:<42} {v}")
                except Exception as e:
                    lines.append(f"  (could not read globalProps: {e})")
            else:
                lines.append("  (no source device configured or device not found)")

            lines += ["", sep]

            for line in lines:
                self.logger.info(line)

            self.logger.info(
                f"Support report generated for '{plugin_dev.name}' — "
                f"scroll up in the Indigo log to see the full report"
            )

        except Exception as e:
            self.logger.error(f"Support Report: unexpected error — {e}", exc_info=True)

        return values_dict   # keeps dialog open

    def showStatus(self, valuesDict=None, typeId=None):
        """Menu: Show Status — one-glance health of every monitored device
        (node, last update, online/stale) written to the Indigo log."""
        rows = []
        for dev in indigo.devices.iter("self"):
            node_id = self._get_node_id(dev)
            last    = dev.states.get("lastUpdate", "") or "(never)"
            online  = dev.states.get("deviceOnline", True)
            flag    = "STALE" if dev.id in self.stale_device_ids else (
                      "online" if online else "offline")
            rows.append((dev.name, node_id, self._sensor_type(dev), last, flag))
        w   = 78
        self.logger.info("=" * w)
        self.logger.info("  Universal Z-Wave Sensor — Device Status".center(w))
        self.logger.info("=" * w)
        if not rows:
            self.logger.info("  No plugin devices configured.")
        for name, node, stype, last, flag in sorted(rows, key=lambda r: r[0].lower()):
            self.logger.info(
                f"  {name[:28]:<28} node {str(node):<4} {stype:<11} "
                f"{flag:<7} last: {last}"
            )
        self.logger.info("=" * w)

    def runSelfTest(self, valuesDict=None, typeId=None):
        """Menu: Run Parser Self-Test — replays a set of documented sample
        Z-Wave reports through the real parsers against an in-memory capture
        device and reports pass/fail. Validates the decode logic end-to-end
        with no hardware required (nothing on the real network is touched)."""

        class _CaptureStates(dict):
            def __contains__(self, key):
                return True   # permissive: every handler's _safe_update goes through

        class _CaptureDevice:
            def __init__(self):
                self.id = -1
                self.name = "SelfTest"
                self.states = _CaptureStates()
                self.pluginProps = {"sensorType": "generic", "endpointId": ""}
                self.deviceTypeId = "zwaveSensorGeneric"
                self.writes = {}
                self._on = False
            @property
            def onState(self):
                return self._on
            def updateStateOnServer(self, key, value=None, uiValue=None):
                self.states[key] = value
                self.writes[key] = value
            def updateStateImageOnServer(self, sel):
                pass

        # (label, hex bytes, state key expected to be written)
        cases = [
            ("Temperature 21.5C",  "31 05 01 22 00 D7", "temperature"),
            ("Humidity 35.1%",     "31 05 05 22 01 5F", "humidity"),
            ("Luminance 50%",      "31 05 03 01 32",    "luminance"),
            ("Motion detected",    "71 05 00 00 00 FF 07 07 00", "motion"),
            ("Door open",          "71 05 00 00 00 FF 06 16 00", "contact"),
            ("Water leak",         "71 05 00 00 00 FF 05 02 00", "waterLeak"),
            ("Lock locked",        "62 03 FF",          "lockState"),
            ("Scene 1 pressed",    "5B 03 01 00 01",    "lastScene"),
            ("Battery 85%",        "80 03 55",          "battery"),
            ("Switch on",          "25 03 FF",          "switchState"),
            ("Meter power 1500W",  "32 02 01 12 05 DC", "watts"),
            ("Barrier open",       "66 03 FF",          "contact"),
            ("Central scene 2x",   "5B 03 02 03 02",    "lastSceneAction"),
            ("Supervision+motion", "6C 01 2A 04 30 03 FF 0C", "motion"),
        ]

        w = 78
        self.logger.info("=" * w)
        self.logger.info("  Universal Z-Wave Sensor — Parser Self-Test".center(w))
        self.logger.info("=" * w)
        passed = failed = 0
        for label, hexs, expect in cases:
            dev = _CaptureDevice()
            try:
                raw = [int(b, 16) for b in hexs.split()]
                self._route_zwave_report(dev, 0, raw[0], raw[1], raw, hexs)
                ok = expect in dev.writes
            except Exception as e:
                ok = False
                self.logger.error(f"  [ERR ] {label}: {e}")
            if ok:
                passed += 1
                self.logger.info(f"  [PASS] {label:<22} -> {expect} = {dev.writes.get(expect)}")
            else:
                failed += 1
                self.logger.warning(f"  [FAIL] {label:<22} -> expected '{expect}', got {dict(dev.writes)}")
        self.logger.info("-" * w)
        self.logger.info(f"  Self-test complete: {passed} passed, {failed} failed")
        self.logger.info("=" * w)
        return valuesDict if valuesDict is not None else None

    def showPluginInfo(self, valuesDict=None, typeId=None):
        extras = [("Timestamps in Log:", "ON" if self.timestamp_enabled else "OFF")]
        if log_startup_banner:
            log_startup_banner(self.pluginId, self.pluginDisplayName, self.pluginVersion, extras=extras)
        else:
            indigo.server.log(f"{self.pluginDisplayName} v{self.pluginVersion}")
            for label, value in extras:
                indigo.server.log(f"  {label} {value}")

    def menuToggleTimestamps(self):
        self.timestamp_enabled = not self.timestamp_enabled
        self.pluginPrefs["timestampEnabled"] = self.timestamp_enabled
        if self._ts_filter:
            self._ts_filter.enabled = self.timestamp_enabled
        state = "ON" if self.timestamp_enabled else "OFF"
        indigo.server.log(f"[{self.pluginDisplayName}] Timestamps in Log -> {state}")
