#! /usr/bin/env python
# -*- coding: utf-8 -*-
# Filename:    test_plugin.py
# Description: Mock test suite for Universal Z-Wave Sensor plugin v3.6
#              Covers all raw Z-Wave parsers, validateDeviceConfigUi (native
#              device picker), subscribeToIncoming(), NOTIFICATION byte order
#              auto-detection, multi-channel routing, stale detection,
#              temperature units, and wake-up interval handling.
# Author:      CliveS & Claude Sonnet 4.6
# Date:        22-03-2026
# Version:     3.6
#
# Run from the Server Plugin directory:
#   python3 test_plugin.py -v

import os
import sys
import struct
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock


# ==============================================================================
# Mock indigo module
# Must be installed into sys.modules BEFORE plugin.py is imported.
# ==============================================================================

class _StateImageSel:
    """Named constants matching indigo.kStateImageSel values used by the plugin."""
    TemperatureSensor   = "TemperatureSensor"
    HumiditySensor      = "HumiditySensor"
    LightSensor         = "LightSensor"
    LightSensorOn       = "LightSensorOn"
    MotionSensor        = "MotionSensor"
    MotionSensorTripped = "MotionSensorTripped"
    SensorOn            = "SensorOn"
    SensorOff           = "SensorOff"
    SensorTripped       = "SensorTripped"
    PowerOn             = "PowerOn"
    PowerOff            = "PowerOff"


class PermissiveStates(dict):
    """A states dict whose membership test always passes — models a device
    whose Devices.xml declares every state the handlers can write, so
    _safe_update() (which gates on `state_id in device.states`) goes through.
    Tests that need per-type gating pass an explicit states= dict instead."""
    def __contains__(self, key):
        return True


class MockDevice:
    """
    Minimal Indigo device substitute.
    Captures all updateStateOnServer / updateStateImageOnServer calls
    so tests can assert on the values written.
    """
    def __init__(self, dev_id, name, address="", plugin_id="",
                 states=None, plugin_props=None, on_state=None,
                 device_type_id="", protocol=None):
        self.id           = dev_id
        self.name         = name
        self.address      = str(address)
        self.pluginId     = plugin_id
        self.states       = dict(states) if states is not None else PermissiveStates()
        self.pluginProps  = dict(plugin_props or {})
        self._on_state    = on_state
        # defaults to the mock indigo.kProtocol.ZWave singleton (set at runtime,
        # after _indigo exists) so get_native_zwave_devices() accepts the device
        self.protocol     = protocol if protocol is not None else _indigo.kProtocol.ZWave
        # "" is not in DEVICE_TYPE_SENSOR_TYPE, so _sensor_type() falls back
        # to pluginProps["sensorType"] — the legacy-device path most tests use
        self.deviceTypeId = device_type_id

        # Capture all writes during the test
        self.state_writes = {}          # key -> {"value": v, "uiValue": u}
        self.image_writes = []          # list of image selector strings

    def __repr__(self):
        return f"MockDevice(id={self.id}, name={self.name!r})"

    def updateStateOnServer(self, key, value=None, uiValue=None):
        self.states[key]       = value
        self.state_writes[key] = {"value": value, "uiValue": uiValue}

    def updateStateImageOnServer(self, sel):
        self.image_writes.append(sel)

    def stateListOrDisplayStateIdChanged(self):
        pass

    @property
    def onState(self):
        if self._on_state is None:
            raise AttributeError(f"'{self.name}' has no onState")
        return self._on_state


class MockDevicesDict(dict):
    """
    Supports indigo.devices[id] lookups, indigo.devices.iter('self'),
    and plain iteration (for dev in indigo.devices) — all return device objects.
    """
    def iter(self, filter_str=""):
        return list(self.values())

    def __iter__(self):
        return iter(self.values())


# Build and register the mock indigo module
_indigo              = MagicMock()
_indigo.kStateImageSel = _StateImageSel()
_indigo.PluginBase   = object           # Plugin inherits from this
sys.modules["indigo"] = _indigo

# Import plugin.py from the same directory as this test file
_HERE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "UniversalZWaveSensor.indigoPlugin", "Contents", "Server Plugin"))
sys.path.insert(0, _HERE)
import plugin as _plugin_mod            # noqa: E402  (after sys.modules patch)


# ==============================================================================
# Helper: create a Plugin instance without triggering the Indigo lifecycle
# ==============================================================================

def make_plugin(debug=False, temp_unit="degC"):
    p = _plugin_mod.Plugin.__new__(_plugin_mod.Plugin)
    p.debug           = debug
    p.log_unknown     = True
    p.temp_unit       = temp_unit
    p.stale_enabled   = True
    p.stale_hours     = 24
    p.pluginId        = "com.clives.universal-zwave-sensor"
    p.node_to_device  = {}
    p.stale_device_ids = set()
    p.logger          = MagicMock()
    return p


# ==============================================================================
# Tests: validateDeviceConfigUi — native device picker and endpoint validation
# ==============================================================================

class TestValidateDeviceConfigUi(unittest.TestCase):

    def setUp(self):
        self.p        = make_plugin()
        self.dev_dict = MockDevicesDict()
        _indigo.devices = self.dev_dict
        _indigo.Dict    = dict

    def _native(self, dev_id, name, node_str):
        dev = MockDevice(dev_id, name, address=node_str,
                         plugin_id="com.perceptiveautomation.indigoplugin.zwave")
        dev.ownerProps = {"address": node_str}
        self.dev_dict[dev_id] = dev
        return dev

    def _validate(self, source_dev_id, endpoint_str=""):
        values_dict = {
            "sourceDeviceId": str(source_dev_id),
            "nodeId":         "",
            "endpointId":     endpoint_str,
        }
        return self.p.validateDeviceConfigUi(values_dict, "zwaveSensor", 0)

    def test_valid_device_selected_passes(self):
        """Selecting a valid native device populates nodeId and address."""
        self._native(5, "Front Door Sensor", "156")
        ok, values, errors = self._validate(5)
        self.assertTrue(ok)
        self.assertEqual(values["nodeId"],  "156")
        self.assertEqual(values["address"], "156")
        self.assertNotIn("sourceDeviceId", errors)

    def test_no_device_selected_fails(self):
        """Value 'none' (nothing selected) is rejected."""
        ok, _, errors = self._validate("none")
        self.assertFalse(ok)
        self.assertIn("sourceDeviceId", errors)

    def test_blank_source_fails(self):
        """Blank sourceDeviceId is rejected."""
        ok, _, errors = self._validate("")
        self.assertFalse(ok)
        self.assertIn("sourceDeviceId", errors)

    def test_device_with_non_numeric_address_fails(self):
        """Native device with non-numeric address produces a clear error."""
        dev = MockDevice(9, "Bad Device", address="not-a-node",
                         plugin_id="com.perceptiveautomation.indigoplugin.zwave")
        dev.ownerProps = {"address": "not-a-node"}
        self.dev_dict[9] = dev
        ok, _, errors = self._validate(9)
        self.assertFalse(ok)
        self.assertIn("sourceDeviceId", errors)

    def test_logs_info_on_success(self):
        """Successful validation logs the resolved node ID."""
        self._native(5, "Door Sensor", "156")
        self._validate(5)
        self.p.logger.info.assert_called()

    def test_valid_endpoint_passes(self):
        self._native(5, "Door Sensor", "42")
        ok, _, errors = self._validate(5, endpoint_str="2")
        self.assertTrue(ok)
        self.assertNotIn("endpointId", errors)

    def test_invalid_endpoint_rejected(self):
        self._native(5, "Door Sensor", "42")
        ok, _, errors = self._validate(5, endpoint_str="abc")
        self.assertFalse(ok)
        self.assertIn("endpointId", errors)

    def test_blank_endpoint_passes(self):
        self._native(5, "Door Sensor", "42")
        ok, _, errors = self._validate(5, endpoint_str="")
        self.assertTrue(ok)
        self.assertNotIn("endpointId", errors)


# ==============================================================================
# Tests: Multi-channel encapsulation routing
# ==============================================================================

class TestMultiChannelRouting(unittest.TestCase):
    """CC 0x60, CMD 0x0D — unwrap inner frame, optionally filter by endpoint."""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self, endpoint_id=""):
        return MockDevice(1, "Test", address="223",
                          plugin_props={"sensorType": "temperature",
                                        "endpointId": endpoint_id})

    def _mc_wrap(self, src_ep, dst_ep, inner_bytes):
        """Build a MULTI_CHANNEL_CMD_ENCAP frame."""
        return [0x60, 0x0D, src_ep, dst_ep] + list(inner_bytes)

    def test_mc_encap_unwraps_and_routes(self):
        """Wrapped temperature report is unwrapped and processed correctly."""
        # 21.5 degC inner frame
        pss = (1 << 5) | (0 << 3) | 2   # precision=1, scale=0, size=2
        inner = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", 215))
        raw = self._mc_wrap(1, 2, inner)
        dev = self._dev(endpoint_id="")   # accept all
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertIn("temperature", dev.state_writes)
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], 21.5)

    def test_mc_endpoint_filter_match_processes(self):
        """Report with dst_ep matching configured endpoint is processed."""
        pss = (1 << 5) | (0 << 3) | 2
        inner = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", 215))
        raw = self._mc_wrap(0, 2, inner)
        dev = self._dev(endpoint_id="2")
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertIn("temperature", dev.state_writes)

    def test_mc_endpoint_filter_mismatch_skips(self):
        """Report with dst_ep NOT matching configured endpoint is silently skipped."""
        pss = (1 << 5) | (0 << 3) | 2
        inner = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", 215))
        raw = self._mc_wrap(0, 3, inner)   # dst_ep=3
        dev = self._dev(endpoint_id="2")   # want ep 2
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertNotIn("temperature", dev.state_writes)

    def test_mc_endpoint_zero_accepts_all(self):
        """endpointId=0 means accept all endpoints."""
        pss = (1 << 5) | (0 << 3) | 2
        inner = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", 215))
        raw = self._mc_wrap(0, 5, inner)   # any dst_ep
        dev = self._dev(endpoint_id="0")
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertIn("temperature", dev.state_writes)

    def test_mc_too_short_silently_dropped(self):
        """MC frame with fewer than 6 bytes is dropped without crashing."""
        raw = [0x60, 0x0D, 0x01]   # truncated
        dev = self._dev()
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertEqual(dev.state_writes, {})

    def test_mc_endpoint_filter_matches_source_endpoint(self):
        """Unsolicited report FROM endpoint 2 (src_ep=2, dst_ep=0) matches endpointId=2.

        This is the ZEN58-style case: the input child reports from src_ep=2
        while dst_ep is the controller side (0/1). v5.8 filtered on dst_ep
        only, which silently dropped every such report.
        """
        pss = (1 << 5) | (0 << 3) | 2
        inner = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", 215))
        raw = self._mc_wrap(2, 0, inner)   # src_ep=2, dst_ep=0
        dev = self._dev(endpoint_id="2")
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertIn("temperature", dev.state_writes)


# ==============================================================================
# Tests: Supervision + CRC-16 encapsulation unwrapping
# ==============================================================================

class TestEncapsulationUnwrap(unittest.TestCase):
    """CC 0x6C (Supervision) and CC 0x56 (CRC-16) wrappers must be peeled."""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self, endpoint_id=""):
        return MockDevice(1, "Test", address="223",
                          plugin_props={"sensorType": "contact",
                                        "endpointId": endpoint_id})

    @staticmethod
    def _supervision_wrap(inner_bytes):
        """[0x6C, 0x01, session, encap_len, inner...]"""
        return [0x6C, 0x01, 0x2A, len(inner_bytes)] + list(inner_bytes)

    @staticmethod
    def _crc16_wrap(inner_bytes):
        """[0x56, 0x01, inner..., crc_hi, crc_lo] — CRC not validated by plugin."""
        return [0x56, 0x01] + list(inner_bytes) + [0xAB, 0xCD]

    def test_supervision_wrapped_notification_unwraps(self):
        """Supervision-encapsulated door-open NOTIFICATION is parsed."""
        # Access Control (0x06) event 0x16 = door open
        inner = [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x06, 0x16, 0x00]
        raw = self._supervision_wrap(inner)
        dev = self._dev()
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertIn("contact", dev.state_writes)
        self.assertTrue(dev.state_writes["contact"]["value"])

    def test_supervision_inside_multichannel_unwraps(self):
        """MC(EP2) -> Supervision -> Notification — the ZEN58 S2 input path."""
        inner = [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x06, 0x17, 0x00]  # door closed
        sup   = self._supervision_wrap(inner)
        raw   = [0x60, 0x0D, 0x02, 0x00] + sup   # src_ep=2, dst_ep=0
        dev = self._dev(endpoint_id="2")
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertIn("contact", dev.state_writes)
        self.assertFalse(dev.state_writes["contact"]["value"])

    def test_crc16_wrapped_report_unwraps(self):
        """CRC-16 encapsulated binary sensor report is parsed."""
        inner = [0x30, 0x03, 0xFF, 0x0A]   # contact active, type=door/window
        raw = self._crc16_wrap(inner)
        dev = self._dev()
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertIn("contact", dev.state_writes)
        self.assertTrue(dev.state_writes["contact"]["value"])

    def test_supervision_too_short_dropped(self):
        """Truncated supervision frame is dropped without crashing."""
        raw = [0x6C, 0x01, 0x2A]
        dev = self._dev()
        self.p._route_zwave_report(dev, 223, raw[0], raw[1], raw, "")
        self.assertEqual(dev.state_writes, {})


# ==============================================================================
# Tests: BASIC_SET / SWITCH_BINARY_SET (association-group reports)
# ==============================================================================

class TestAssociationSetCommands(unittest.TestCase):
    """Devices that send SET (not REPORT) to association groups on change."""

    def setUp(self):
        self.p = make_plugin()

    def _dev(self):
        return MockDevice(1, "Test", address="30",
                          plugin_props={"sensorType": "generic"})

    def test_basic_set_on(self):
        raw = [0x20, 0x01, 0xFF]
        dev = self._dev()
        self.p._route_zwave_report(dev, 30, raw[0], raw[1], raw, "")
        self.assertTrue(dev.state_writes["onOffState"]["value"])

    def test_basic_set_off(self):
        raw = [0x20, 0x01, 0x00]
        dev = self._dev()
        self.p._route_zwave_report(dev, 30, raw[0], raw[1], raw, "")
        self.assertFalse(dev.state_writes["onOffState"]["value"])

    def test_switch_binary_set_on(self):
        raw = [0x25, 0x01, 0xFF]
        dev = self._dev()
        self.p._route_zwave_report(dev, 30, raw[0], raw[1], raw, "")
        self.assertTrue(dev.state_writes["onOffState"]["value"])


# ==============================================================================
# Tests: BARRIER_OPERATOR (0x66) — garage doors / gates
# ==============================================================================

class TestHandleBarrier(unittest.TestCase):
    """BARRIER_OPERATOR_REPORT — open/closed/opening/closing/stopped/position."""

    def setUp(self):
        self.p = make_plugin()

    def _dev(self):
        return MockDevice(1, "Garage Door", address="40",
                          plugin_props={"sensorType": "contact"})

    def _report(self, state):
        return [0x66, 0x03, state]

    def test_barrier_closed(self):
        dev = self._dev()
        raw = self._report(0x00)
        self.p._route_zwave_report(dev, 40, raw[0], raw[1], raw, "")
        self.assertFalse(dev.state_writes["contact"]["value"])
        self.assertFalse(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "closed")

    def test_barrier_open(self):
        dev = self._dev()
        raw = self._report(0xFF)
        self.p._route_zwave_report(dev, 40, raw[0], raw[1], raw, "")
        self.assertTrue(dev.state_writes["contact"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "open")

    def test_barrier_opening(self):
        dev = self._dev()
        raw = self._report(0xFE)
        self.p._route_zwave_report(dev, 40, raw[0], raw[1], raw, "")
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "opening")
        self.assertTrue(dev.state_writes["onOffState"]["value"])

    def test_barrier_closing(self):
        dev = self._dev()
        raw = self._report(0xFC)
        self.p._route_zwave_report(dev, 40, raw[0], raw[1], raw, "")
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "closing")

    def test_barrier_stopped(self):
        dev = self._dev()
        raw = self._report(0xFD)
        self.p._route_zwave_report(dev, 40, raw[0], raw[1], raw, "")
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "stopped")

    def test_barrier_partial_position(self):
        dev = self._dev()
        raw = self._report(0x32)   # 50% open
        self.p._route_zwave_report(dev, 40, raw[0], raw[1], raw, "")
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "open 50%")
        self.assertTrue(dev.state_writes["contact"]["value"])

    def test_barrier_too_short(self):
        """Truncated frame must not write any barrier state (rawLastReport ok)."""
        dev = self._dev()
        raw = [0x66, 0x03]
        self.p._route_zwave_report(dev, 40, raw[0], raw[1], raw, "")
        self.assertNotIn("contact", dev.state_writes)
        self.assertNotIn("displayStatus", dev.state_writes)
        self.assertNotIn("onOffState", dev.state_writes)


# ==============================================================================
# Tests: Temperature unit conversion
# ==============================================================================

class TestTemperatureUnit(unittest.TestCase):
    """Verify degC<->degF conversion in _handle_multilevel."""

    def _dev(self):
        return MockDevice(1, "Temp Test", address="50",
                          plugin_props={"sensorType": "temperature"})

    def _raw_temp(self, raw_int, precision, scale):
        pss = (precision << 5) | (scale << 3) | 2   # size=2
        return [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", raw_int))

    def test_degC_reported_pref_degC_no_conversion(self):
        """21.5 degC reported, pref=degC -> stored as 21.5 degC."""
        p   = make_plugin(temp_unit="degC")
        dev = self._dev()
        p._handle_multilevel(dev, self._raw_temp(215, 1, 0))
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], 21.5, places=1)
        self.assertIn("degC", dev.state_writes["temperature"]["uiValue"])

    def test_degF_reported_pref_degF_no_conversion(self):
        """70 degF reported, pref=degF -> stored as 70.0 degF."""
        p   = make_plugin(temp_unit="degF")
        dev = self._dev()
        p._handle_multilevel(dev, self._raw_temp(70, 0, 1))   # scale=1 = degF
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], 70.0, places=1)
        self.assertIn("degF", dev.state_writes["temperature"]["uiValue"])

    def test_degC_reported_pref_degF_converts(self):
        """21.5 degC reported, pref=degF -> stored as 70.7 degF."""
        p   = make_plugin(temp_unit="degF")
        dev = self._dev()
        p._handle_multilevel(dev, self._raw_temp(215, 1, 0))
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], 70.7, places=1)
        self.assertIn("degF", dev.state_writes["temperature"]["uiValue"])

    def test_degF_reported_pref_degC_converts(self):
        """70 degF reported, pref=degC -> stored as approx 21.1 degC."""
        p   = make_plugin(temp_unit="degC")
        dev = self._dev()
        p._handle_multilevel(dev, self._raw_temp(70, 0, 1))   # scale=1 = degF
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], 21.1, places=1)
        self.assertIn("degC", dev.state_writes["temperature"]["uiValue"])


# ==============================================================================
# Tests: Wake-up handling
# ==============================================================================

class TestHandleWakeUp(unittest.TestCase):
    """CC=0x84 — notification and interval report."""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self):
        return MockDevice(1, "Battery Sensor", address="10",
                          plugin_props={"sensorType": "motion"})

    def test_wake_up_notification_touches_device(self):
        """WAKE_UP_NOTIFICATION (0x84, 0x07) updates lastUpdate."""
        dev = self._dev()
        result = self.p._handle_wake_up(dev, 0x07, [0x84, 0x07])
        self.assertTrue(result)
        self.assertIn("lastUpdate", dev.state_writes)

    def test_wake_up_interval_report_stores_state(self):
        """WAKE_UP_INTERVAL_REPORT (0x84, 0x06) stores interval in seconds."""
        # 300 seconds = 0x00 0x01 0x2C
        dev = self._dev()
        result = self.p._handle_wake_up(dev, 0x06, [0x84, 0x06, 0x00, 0x01, 0x2C, 0x01])
        self.assertTrue(result)
        self.assertEqual(dev.state_writes["wakeUpInterval"]["value"], 300)

    def test_wake_up_interval_too_short_returns_false(self):
        """Truncated INTERVAL_REPORT (< 5 bytes) returns False."""
        dev = self._dev()
        result = self.p._handle_wake_up(dev, 0x06, [0x84, 0x06, 0x00])
        self.assertFalse(result)

    def test_wake_up_unknown_cmd_returns_false(self):
        """Unknown WAKE_UP sub-command returns False without crashing."""
        dev = self._dev()
        result = self.p._handle_wake_up(dev, 0xFF, [0x84, 0xFF])
        self.assertFalse(result)


# ==============================================================================
# Tests: Stale device detection
# ==============================================================================

class TestStaleDetection(unittest.TestCase):

    def setUp(self):
        self.p        = make_plugin()
        self.dev_dict = MockDevicesDict()
        _indigo.devices = self.dev_dict

    def _dev(self, last_update="", dev_id=1):
        return MockDevice(dev_id, f"Sensor{dev_id}", address="50",
                          states={"lastUpdate": last_update},
                          plugin_props={"sensorType": "motion"})

    def _ts(self, hours_ago=0):
        dt = datetime.now() - timedelta(hours=hours_ago)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    def test_no_last_update_not_flagged(self):
        """Device with no lastUpdate is skipped — cannot determine staleness."""
        dev = self._dev(last_update="")
        self.dev_dict[dev.id] = dev
        self.p._check_stale_devices()
        self.assertNotIn("deviceOnline", dev.state_writes)
        self.assertEqual(len(self.p.stale_device_ids), 0)

    def test_fresh_device_not_stale(self):
        """Device updated 1 hour ago (threshold 24h) is not flagged."""
        dev = self._dev(last_update=self._ts(hours_ago=1))
        self.dev_dict[dev.id] = dev
        self.p._check_stale_devices()
        self.assertNotIn("deviceOnline", dev.state_writes)
        self.assertNotIn(dev.id, self.p.stale_device_ids)

    def test_stale_device_flagged(self):
        """Device last updated 30h ago (threshold 24h) is flagged offline."""
        dev = self._dev(last_update=self._ts(hours_ago=30))
        self.dev_dict[dev.id] = dev
        self.p._check_stale_devices()
        self.assertFalse(dev.state_writes["deviceOnline"]["value"])
        self.assertIn(dev.id, self.p.stale_device_ids)
        self.p.logger.warning.assert_called()

    def test_stale_not_repeated(self):
        """Already-flagged device does not generate a second warning."""
        dev = self._dev(last_update=self._ts(hours_ago=30))
        self.dev_dict[dev.id] = dev
        self.p.stale_device_ids.add(dev.id)   # pre-flag it
        self.p._check_stale_devices()
        self.p.logger.warning.assert_not_called()

    def test_stale_detection_disabled(self):
        """With stale_enabled=False, no devices are checked."""
        self.p.stale_enabled = False
        dev = self._dev(last_update=self._ts(hours_ago=100))
        self.dev_dict[dev.id] = dev
        self.p._check_stale_devices()
        self.assertNotIn("deviceOnline", dev.state_writes)

    def test_touch_clears_stale_flag(self):
        """_touch() on a flagged device clears the flag and sets deviceOnline=True."""
        dev = self._dev()
        self.p.stale_device_ids.add(dev.id)
        self.p._touch(dev)
        self.assertNotIn(dev.id, self.p.stale_device_ids)
        self.assertTrue(dev.state_writes["deviceOnline"]["value"])

    def test_touch_sets_online_on_device_never_flagged(self):
        """v5.15: any report sets deviceOnline True, even on a device that has
        never gone quiet and still carries the state's default False."""
        dev = MockDevice(1, "Sensor1", address="50",
                         states={"lastUpdate": "", "deviceOnline": False},
                         plugin_props={"sensorType": "motion"})
        self.p._touch(dev)
        self.assertTrue(dev.state_writes["deviceOnline"]["value"])
        self.p.logger.info.assert_not_called()   # no "Back online" line

    def test_touch_does_not_rewrite_online_when_already_true(self):
        """v5.15: an online device is not rewritten on every report."""
        dev = MockDevice(1, "Sensor1", address="50",
                         states={"lastUpdate": "", "deviceOnline": True},
                         plugin_props={"sensorType": "motion"})
        self.p._touch(dev)
        self.assertNotIn("deviceOnline", dev.state_writes)


class TestOnlineAtDeviceStart(unittest.TestCase):
    """v5.15: deviceStartComm sets deviceOnline True unless the device is
    already past the stale threshold, so Show Status never calls a healthy
    device offline just because the state was never written."""

    def setUp(self):
        self.p = make_plugin()
        self.p._devices_starting = set()
        self.devs = MockDevicesDict()
        _indigo.devices = self.devs

    def _start(self, last_update, online=False):
        d = MockDevice(101, "Dev101", address="42",
                       states={"lastUpdate": last_update, "deviceOnline": online},
                       plugin_props={"sensorType": "motion", "nodeId": "42"})
        self.devs[101] = d
        self.p.deviceStartComm(d)
        return d

    @staticmethod
    def _ts(hours_ago):
        return (datetime.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")

    def test_recent_report_starts_online(self):
        d = self._start(self._ts(1))
        self.assertTrue(d.state_writes["deviceOnline"]["value"])

    def test_never_reported_starts_online(self):
        d = self._start("")
        self.assertTrue(d.state_writes["deviceOnline"]["value"])

    def test_past_threshold_left_for_stale_check(self):
        d = self._start(self._ts(30))            # threshold 24h
        self.assertNotIn("deviceOnline", d.state_writes)

    def test_past_threshold_with_detection_off_starts_online(self):
        self.p.stale_enabled = False
        d = self._start(self._ts(30))
        self.assertTrue(d.state_writes["deviceOnline"]["value"])


class TestSimulateReportDocExamples(unittest.TestCase):
    """v5.15: every motion/door/lock example in simulateReport's docstring
    must decode to what its label says (one was labelled "cleared" while
    the bytes meant motion seen)."""

    EXPECT = {
        "Motion detected": ("motion",    True),
        "Motion cleared":  ("motion",    False),
        "Door open":       ("contact",   True),
        "Door closed":     ("contact",   False),
        "Lock locked":     ("lockState", True),
        "Lock unlocked":   ("lockState", False),
    }

    def test_labelled_examples_decode_as_labelled(self):
        doc = _plugin_mod.Plugin.simulateReport.__doc__
        seen = set()
        for line in doc.splitlines():
            if ":" not in line:
                continue
            label, _, hexs = line.strip().rpartition(":")
            for key, (state, want) in self.EXPECT.items():
                if not label.startswith(key):
                    continue
                seen.add(key)
                p = make_plugin()
                dev = MockDevice(1, "Doc", plugin_props={"sensorType": "generic"})
                raw = [int(b, 16) for b in hexs.split()]
                p._route_zwave_report(dev, 5, raw[0], raw[1], raw, hexs.strip())
                self.assertEqual(dev.state_writes[state]["value"], want,
                                 msg=f"{label.strip()} [{hexs.strip()}]")
        self.assertEqual(seen, set(self.EXPECT))


# ==============================================================================
# Tests: raw Z-Wave parsers (_handle_* methods)
# All byte sequences follow the Z-Wave specification.
# ==============================================================================

class TestHandleMultilevel(unittest.TestCase):
    """
    SENSOR_MULTILEVEL_REPORT (CC=0x31 CMD=0x05)
    prec_scale_size layout:  bits[7:5]=precision  bits[4:3]=scale  bits[2:0]=size
    value = signed_big_endian_integer / 10^precision
    """

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self, sensor_type="generic"):
        return MockDevice(1, "Test Device", address="223",
                          plugin_props={"sensorType": sensor_type})

    def _prec_scale_size(self, precision, scale, size):
        return (precision << 5) | (scale << 3) | size

    def test_temperature_21_5_degC(self):
        """21.5 degC: sensor=0x01, precision=1, scale=0(C), size=2, raw_int=215"""
        pss = self._prec_scale_size(1, 0, 2)
        raw = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", 215))
        dev = self._dev("temperature")
        self.assertTrue(self.p._handle_multilevel(dev, raw))
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], 21.5)
        self.assertEqual(dev.state_writes["temperature"]["uiValue"], "21.5 degC")

    def test_temperature_70_degF(self):
        """70 degF reported, pref=degF -> stored as 70.0 degF (no conversion)."""
        p   = make_plugin(debug=True, temp_unit="degF")
        pss = self._prec_scale_size(0, 1, 1)
        raw = [0x31, 0x05, 0x01, pss, 70]
        dev = self._dev("temperature")
        self.assertTrue(p._handle_multilevel(dev, raw))
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], 70.0)
        self.assertIn("degF", dev.state_writes["temperature"]["uiValue"])

    def test_temperature_icon_from_raw_path(self):
        """Raw Z-Wave temperature report sets TemperatureSensor icon."""
        pss = self._prec_scale_size(1, 0, 2)
        raw = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", 200))
        dev = self._dev("temperature")
        self.p._handle_multilevel(dev, raw)
        self.assertIn("TemperatureSensor", dev.image_writes)
        self.assertNotIn("SensorOn", dev.image_writes)

    def test_luminance_450_lux(self):
        """450 lux: sensor=0x03, precision=0, scale=1(lux), size=2, raw_int=450"""
        pss = self._prec_scale_size(0, 1, 2)
        raw = [0x31, 0x05, 0x03, pss] + list(struct.pack(">h", 450))
        dev = self._dev("luminance")
        self.assertTrue(self.p._handle_multilevel(dev, raw))
        self.assertAlmostEqual(dev.state_writes["luminance"]["value"], 450.0)
        self.assertIn("lux", dev.state_writes["luminance"]["uiValue"])

    def test_luminance_icon_from_raw_path(self):
        """Raw Z-Wave luminance report sets LightSensor icon."""
        pss = self._prec_scale_size(0, 1, 2)
        raw = [0x31, 0x05, 0x03, pss] + list(struct.pack(">h", 200))
        dev = self._dev("luminance")
        self.p._handle_multilevel(dev, raw)
        self.assertIn("LightSensor", dev.image_writes)
        self.assertNotIn("SensorOn", dev.image_writes)

    def test_humidity_65_pct(self):
        """65%: sensor=0x05, precision=0, scale=0, size=1, raw_int=65"""
        pss = self._prec_scale_size(0, 0, 1)
        raw = [0x31, 0x05, 0x05, pss, 65]
        dev = self._dev("humidity")
        self.assertTrue(self.p._handle_multilevel(dev, raw))
        self.assertAlmostEqual(dev.state_writes["humidity"]["value"], 65.0)

    def test_humidity_icon_from_raw_path(self):
        """Raw Z-Wave humidity report sets HumiditySensor icon."""
        pss = self._prec_scale_size(0, 0, 1)
        raw = [0x31, 0x05, 0x05, pss, 55]
        dev = self._dev("humidity")
        self.p._handle_multilevel(dev, raw)
        self.assertIn("HumiditySensor", dev.image_writes)
        self.assertNotIn("SensorOn", dev.image_writes)

    def test_co2_850_ppm(self):
        """850 ppm CO2: sensor=0x11 (CO2 in the Z-Wave standard), precision=0, scale=0, size=2"""
        pss = self._prec_scale_size(0, 0, 2)
        raw = [0x31, 0x05, 0x11, pss] + list(struct.pack(">H", 850))
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_multilevel(dev, raw))
        self.assertAlmostEqual(dev.state_writes["co2Level"]["value"], 850.0)

    def test_negative_temperature(self):
        """-5.0 degC: raw_int=-50, precision=1"""
        pss = self._prec_scale_size(1, 0, 2)
        raw = [0x31, 0x05, 0x01, pss] + list(struct.pack(">h", -50))
        dev = self._dev("temperature")
        self.assertTrue(self.p._handle_multilevel(dev, raw))
        self.assertAlmostEqual(dev.state_writes["temperature"]["value"], -5.0)

    def test_unknown_sensor_type_returns_false(self):
        """Unknown sensor type byte logs info and returns False."""
        pss = self._prec_scale_size(0, 0, 1)
        raw = [0x31, 0x05, 0xFF, pss, 0x42]
        dev = self._dev("generic")
        self.assertFalse(self.p._handle_multilevel(dev, raw))
        self.p.logger.info.assert_called()

    def test_too_short_returns_false(self):
        """Truncated frame (< 5 bytes) returns False without crashing."""
        self.assertFalse(self.p._handle_multilevel(self._dev(), [0x31, 0x05, 0x01]))


class TestHandleBinarySensor(unittest.TestCase):
    """SENSOR_BINARY_REPORT (CC=0x30 CMD=0x03)"""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self, sensor_type="generic"):
        return MockDevice(1, "Test", address="223",
                          plugin_props={"sensorType": sensor_type})

    def test_motion_detected(self):
        """0xFF + type=0x0C (Motion) -> motion=True, displayStatus=detected."""
        dev = self._dev("motion")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0xFF, 0x0C]))
        self.assertTrue(dev.state_writes["motion"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "detected")

    def test_motion_clear(self):
        """0x00 + type=0x0C -> motion=False, displayStatus=clear."""
        dev = self._dev("motion")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0x00, 0x0C]))
        self.assertFalse(dev.state_writes["motion"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "clear")

    def test_contact_open(self):
        """0xFF + type=0x0A -> contact=True, displayStatus=open."""
        dev = self._dev("contact")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0xFF, 0x0A]))
        self.assertTrue(dev.state_writes["contact"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "open")

    def test_contact_closed(self):
        """0x00 + type=0x0A -> contact=False, displayStatus=closed."""
        dev = self._dev("contact")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0x00, 0x0A]))
        self.assertFalse(dev.state_writes["contact"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "closed")

    def test_water_leak(self):
        """0xFF + type=0x06 (Water) -> waterLeak=True, displayStatus=leak."""
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0xFF, 0x06]))
        self.assertTrue(dev.state_writes["waterLeak"]["value"])
        self.assertEqual(dev.state_writes["waterLeak"]["uiValue"], "leak")

    def test_smoke_alarm(self):
        """0xFF + type=0x02 -> smoke=True."""
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0xFF, 0x02]))
        self.assertTrue(dev.state_writes["smoke"]["value"])

    def test_tamper(self):
        """0xFF + type=0x08 (Tamper) -> tamper=True."""
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0xFF, 0x08]))
        self.assertTrue(dev.state_writes["tamper"]["value"])

    def test_v1_no_type_byte_fallback(self):
        """v1 frame (no sensor type byte) falls back to onOffState."""
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0xFF]))
        self.assertTrue(dev.state_writes["onOffState"]["value"])

    def test_motion_type_0x0C_detected(self):
        """0xFF + type=0x0C -> motion=True (Z-Wave SENSOR_BINARY v2 motion type)."""
        dev = self._dev("motion")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0xFF, 0x0C]))
        self.assertTrue(dev.state_writes["motion"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "detected")

    def test_motion_type_0x0C_cleared(self):
        """0x00 + type=0x0C -> motion=False."""
        dev = self._dev("motion")
        self.assertTrue(self.p._handle_binary_sensor(dev, [0x30, 0x03, 0x00, 0x0C]))
        self.assertFalse(dev.state_writes["motion"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "clear")

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_binary_sensor(self._dev(), [0x30, 0x03]))


class TestHandleNotification(unittest.TestCase):
    """NOTIFICATION_REPORT v4+ (CC=0x71 CMD=0x05)"""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self, sensor_type="generic"):
        return MockDevice(1, "Test", address="223",
                          plugin_props={"sensorType": sensor_type})

    def _notif(self, notif_type, notif_event, notif_status=0xFF):
        """Build a minimal 9-byte NOTIFICATION_REPORT frame."""
        return [0x71, 0x05, 0x00, 0x00, 0x00,
                notif_type, notif_status, notif_event, 0x00]

    # HOME_SECURITY (0x07)
    def test_home_security_motion_detected(self):
        dev = self._dev("motion")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x07, 0x07)))
        self.assertTrue(dev.state_writes["motion"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "detected")

    def test_home_security_motion_detected_no_location(self):
        """Event 0x08 = Motion Detection unknown location — also means DETECTED, not cleared."""
        dev = self._dev("motion")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x07, 0x08)))
        self.assertTrue(dev.state_writes["motion"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "detected")

    def test_home_security_tamper(self):
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x07, 0x03)))
        self.assertTrue(dev.state_writes["tamper"]["value"])

    def test_home_security_idle_clears_all(self):
        """Event=0x00 (idle) resets motion and tamper."""
        dev = self._dev("motion")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x07, 0x00)))
        self.assertFalse(dev.state_writes["motion"]["value"])
        self.assertFalse(dev.state_writes["tamper"]["value"])

    # ACCESS_CONTROL (0x06)
    def test_access_control_door_open(self):
        dev = self._dev("contact")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x06, 0x16)))
        self.assertTrue(dev.state_writes["contact"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "open")

    def test_access_control_door_closed(self):
        dev = self._dev("contact")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x06, 0x17)))
        self.assertFalse(dev.state_writes["contact"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "closed")

    # WATER (0x05)
    def test_water_leak_event_01(self):
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x05, 0x01)))
        self.assertTrue(dev.state_writes["waterLeak"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "leak")

    def test_water_leak_cleared(self):
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x05, 0x00)))
        self.assertFalse(dev.state_writes["waterLeak"]["value"])

    # SMOKE (0x01)
    def test_smoke_detected(self):
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x01, 0x01)))
        self.assertTrue(dev.state_writes["smoke"]["value"])

    def test_smoke_cleared(self):
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x01, 0x00)))
        self.assertFalse(dev.state_writes["smoke"]["value"])

    # CO (0x02)
    def test_co_alarm(self):
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x02, 0x01)))
        self.assertTrue(dev.state_writes["coAlarm"]["value"])
        self.assertEqual(dev.state_writes["coAlarm"]["uiValue"], "alarm")

    def test_co_cleared(self):
        dev = self._dev("generic")
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x02, 0x00)))
        self.assertFalse(dev.state_writes["coAlarm"]["value"])

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_notification(self._dev(), [0x71, 0x05, 0x00]))

    def test_unknown_notification_type_handled_and_captured(self):
        """CONTRACT FLIP (v5.10): an unknown NOTIFICATION type now returns True
        after logging its specific line and capturing rawLastReport. It used to
        return False, which sent it to the generic 'Unhandled CC' fallback and
        produced a second, near-duplicate log line for the same report."""
        dev = self._dev("generic")
        result = self.p._handle_notification(dev, self._notif(0xAA, 0x01))
        self.assertTrue(result)
        self.p.logger.info.assert_called()
        self.assertIn("rawLastReport", dev.state_writes)


class TestHandleBattery(unittest.TestCase):
    """BATTERY_REPORT (CC=0x80 CMD=0x03)"""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self):
        return MockDevice(1, "Test", address="223",
                          plugin_props={"sensorType": "generic"})

    def test_normal_level_85(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_battery(dev, [0x80, 0x03, 85]))
        self.assertEqual(dev.state_writes["battery"]["value"],   85)
        self.assertEqual(dev.state_writes["battery"]["uiValue"], "85%")

    def test_low_warning_0xFF(self):
        """0xFF is the Z-Wave battery-low sentinel -> value=1, uiValue=LOW."""
        dev = self._dev()
        self.assertTrue(self.p._handle_battery(dev, [0x80, 0x03, 0xFF]))
        self.assertEqual(dev.state_writes["battery"]["value"],   1)
        self.assertEqual(dev.state_writes["battery"]["uiValue"], "LOW")
        self.p.logger.warning.assert_called()

    def test_zero_percent(self):
        """0x00 is a valid 0% reading (distinct from the 0xFF sentinel)."""
        dev = self._dev()
        self.assertTrue(self.p._handle_battery(dev, [0x80, 0x03, 0x00]))
        self.assertEqual(dev.state_writes["battery"]["value"], 0)

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_battery(self._dev(), [0x80, 0x03]))


class TestHandleMeter(unittest.TestCase):
    """METER_REPORT v2 (CC=0x32 CMD=0x02)"""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self):
        return MockDevice(1, "Test", address="50",
                          plugin_props={"sensorType": "energy"})

    def _pss(self, precision, scale, size):
        return (precision << 5) | (scale << 3) | size

    def test_watts_2_0(self):
        """Electric power 2.0 W: precision=1, scale=2(W), size=2, raw_int=20"""
        raw = [0x32, 0x02, 0x01, self._pss(1, 2, 2)] + list(struct.pack(">h", 20))
        dev = self._dev()
        self.assertTrue(self.p._handle_meter(dev, raw))
        self.assertAlmostEqual(dev.state_writes["watts"]["value"], 2.0, places=3)
        self.assertIn("W", dev.state_writes["watts"]["uiValue"])

    def test_kwh_1_234(self):
        """Electric energy 1.234 kWh: precision=3, scale=0(kWh), size=4, raw_int=1234"""
        raw = [0x32, 0x02, 0x01, self._pss(3, 0, 4)] + list(struct.pack(">i", 1234))
        dev = self._dev()
        self.assertTrue(self.p._handle_meter(dev, raw))
        self.assertAlmostEqual(dev.state_writes["kwh"]["value"], 1.234, places=3)

    def test_voltage_230_45(self):
        """Electric voltage 230.45 V: v3 Scale2=1, scale_lsb=0 (full scale=4), precision=2, size=2"""
        # byte 2: Scale2 bit (bit7) = 1, meter_type = 0x01 -> 0x81
        # byte 3: precision=2, scale_lsb=0, size=2 -> _pss(2, 0, 2)
        raw = [0x32, 0x02, 0x81, self._pss(2, 0, 2)] + list(struct.pack(">h", 23045))
        dev = self._dev()
        self.assertTrue(self.p._handle_meter(dev, raw))
        self.assertAlmostEqual(dev.state_writes["voltage"]["value"], 230.45, places=2)
        self.assertIn("V", dev.state_writes["voltage"]["uiValue"])

    def test_current_12_50(self):
        """Electric current 12.50 A: v3 Scale2=1, scale_lsb=1 (full scale=5), precision=2, size=2"""
        # byte 2: Scale2 bit (bit7) = 1, meter_type = 0x01 -> 0x81
        # byte 3: precision=2, scale_lsb=1, size=2 -> _pss(2, 1, 2)
        raw = [0x32, 0x02, 0x81, self._pss(2, 1, 2)] + list(struct.pack(">h", 1250))
        dev = self._dev()
        self.assertTrue(self.p._handle_meter(dev, raw))
        self.assertAlmostEqual(dev.state_writes["current"]["value"], 12.50, places=2)
        self.assertIn("A", dev.state_writes["current"]["uiValue"])

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_meter(self._dev(), [0x32, 0x02, 0x01]))


class TestHandleSwitchBinary(unittest.TestCase):
    """SWITCH_BINARY_REPORT (CC=0x25 CMD=0x03)"""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self):
        return MockDevice(1, "Test", address="30",
                          plugin_props={"sensorType": "generic"})

    def test_switch_on(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_switch_binary(dev, [0x25, 0x03, 0xFF]))
        self.assertTrue(dev.state_writes["switchState"]["value"])
        self.assertTrue(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "on")

    def test_switch_off(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_switch_binary(dev, [0x25, 0x03, 0x00]))
        self.assertFalse(dev.state_writes["switchState"]["value"])
        self.assertFalse(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "off")

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_switch_binary(self._dev(), [0x25, 0x03]))


class TestHandleSwitchMultilevel(unittest.TestCase):
    """SWITCH_MULTILEVEL_REPORT (CC=0x26 CMD=0x03)"""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self):
        return MockDevice(1, "Test", address="30",
                          plugin_props={"sensorType": "generic"})

    def test_dim_50_pct(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_switch_multilevel(dev, [0x26, 0x03, 50]))
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 50)
        self.assertTrue(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "50%")

    def test_dim_off(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_switch_multilevel(dev, [0x26, 0x03, 0x00]))
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 0)
        self.assertFalse(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "off")

    def test_0xFF_means_99_pct(self):
        """0xFF = restore last non-zero level — plugin treats as 99%."""
        dev = self._dev()
        self.assertTrue(self.p._handle_switch_multilevel(dev, [0x26, 0x03, 0xFF]))
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 99)

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_switch_multilevel(self._dev(), [0x26, 0x03]))


class TestHandleBasic(unittest.TestCase):
    """BASIC_REPORT (CC=0x20 CMD=0x03) — legacy command class"""

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self):
        return MockDevice(1, "Test", address="30",
                          plugin_props={"sensorType": "generic"})

    def test_basic_on_0xFF(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_basic(dev, [0x20, 0x03, 0xFF]))
        self.assertTrue(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 99)

    def test_basic_off(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_basic(dev, [0x20, 0x03, 0x00]))
        self.assertFalse(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 0)

    def test_basic_dim_50(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_basic(dev, [0x20, 0x03, 50]))
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 50)
        self.assertTrue(dev.state_writes["onOffState"]["value"])

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_basic(self._dev(), [0x20, 0x03]))


# ==============================================================================
# Tests: startup() — subscribeToIncoming() called
# ==============================================================================

class TestStartup(unittest.TestCase):
    """Verify startup() calls indigo.zwave.subscribeToIncoming()."""

    def setUp(self):
        self.p = make_plugin()
        self.dev_dict = MockDevicesDict()
        _indigo.devices = self.dev_dict
        _indigo.zwave   = MagicMock()

    def test_subscribe_to_incoming_called(self):
        """startup() must call subscribeToIncoming() to receive all Z-Wave bytes."""
        self.p.startup()
        _indigo.zwave.subscribeToIncoming.assert_called_once()

    def test_node_map_built_on_startup(self):
        """startup() rebuilds the node->device map from existing plugin devices."""
        dev = MockDevice(1, "Sensor", address="42",
                         plugin_id="com.clives.universal-zwave-sensor",
                         plugin_props={"nodeId": "42"})
        self.dev_dict[1] = dev
        self.p.startup()
        self.assertIn(42, self.p.node_to_device)


# ==============================================================================
# Tests: get_native_zwave_devices() callback
# ==============================================================================

class TestGetNativeZwaveDevices(unittest.TestCase):

    def setUp(self):
        self.p        = make_plugin()
        self.dev_dict = MockDevicesDict()
        _indigo.devices = self.dev_dict

    def _add(self, dev_id, name, address, plugin_id="com.perceptiveautomation.indigoplugin.zwave"):
        dev = MockDevice(dev_id, name, address=address, plugin_id=plugin_id)
        self.dev_dict[dev_id] = dev
        return dev

    def test_returns_native_zwave_devices(self):
        """Native Z-Wave devices with numeric addresses are returned."""
        self._add(1, "Front Door", "42")
        self._add(2, "Back Door",  "55")
        result = self.p.get_native_zwave_devices()
        ids = [r[0] for r in result]
        self.assertIn("1", ids)
        self.assertIn("2", ids)

    def test_excludes_own_plugin_devices(self):
        """Our own plugin devices are excluded from the list."""
        self._add(10, "Plugin Sensor", "42",
                  plugin_id="com.clives.universal-zwave-sensor")
        result = self.p.get_native_zwave_devices()
        ids = [r[0] for r in result]
        self.assertNotIn("10", ids)

    def test_excludes_non_numeric_addresses(self):
        """Devices with non-numeric addresses (not Z-Wave) are excluded."""
        self._add(20, "HA Device", "binary_sensor.hall",
                  plugin_id="no.homeassistant.plugin")
        result = self.p.get_native_zwave_devices()
        ids = [r[0] for r in result]
        self.assertNotIn("20", ids)

    def test_empty_returns_placeholder(self):
        """When no native Z-Wave devices exist, returns the 'none' placeholder."""
        result = self.p.get_native_zwave_devices()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0], "none")

    def test_label_includes_name_and_node(self):
        """Each entry label includes the device name and node ID."""
        self._add(5, "Hall Motion", "77")
        result = self.p.get_native_zwave_devices()
        labels = [r[1] for r in result]
        self.assertTrue(any("Hall Motion" in l and "77" in l for l in labels))


# ==============================================================================
# Tests: NOTIFICATION byte order auto-detection
# ==============================================================================

class TestNotificationByteOrderDetection(unittest.TestCase):
    """
    The plugin auto-detects whether hardware uses:
      Spec order:     [status(0xFF/0x00), type, event]  at raw[5..7]  — standard hardware
      Reversed order: [type, status(0xFF/0x00), event]  at raw[5..7]  — some older devices
    Detection: if raw[5] in (0x00, 0xFF) -> spec order; else -> reversed order.
    """

    def setUp(self):
        self.p = make_plugin(debug=True)

    def _dev(self):
        return MockDevice(1, "Door Sensor", address="156",
                          plugin_props={"sensorType": "contact"})

    def test_spec_order_door_open(self):
        """Spec order (0xFF at raw[5]): ACCESS_CONTROL door open — macpro's sensor format."""
        # 71 05 00 00 00 FF 06 16 00  (status=0xFF, type=0x06, event=0x16)
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x06, 0x16, 0x00]
        dev = self._dev()
        self.assertTrue(self.p._handle_notification(dev, raw))
        self.assertTrue(dev.state_writes["contact"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "open")

    def test_spec_order_door_closed(self):
        """Spec order: ACCESS_CONTROL door closed."""
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x06, 0x17, 0x00]
        dev = self._dev()
        self.assertTrue(self.p._handle_notification(dev, raw))
        self.assertFalse(dev.state_writes["contact"]["value"])

    def test_spec_order_motion_detected(self):
        """Spec order: HOME_SECURITY motion detected."""
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x07, 0x07, 0x00]
        dev = MockDevice(1, "Motion", address="156",
                         plugin_props={"sensorType": "motion"})
        self.assertTrue(self.p._handle_notification(dev, raw))
        self.assertTrue(dev.state_writes["motion"]["value"])

    def test_spec_order_status_0x00_idle(self):
        """Spec order with status=0x00 (inactive): HOME_SECURITY idle."""
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x00, 0x07, 0x00, 0x00]
        dev = MockDevice(1, "Motion", address="156",
                         plugin_props={"sensorType": "motion"})
        self.assertTrue(self.p._handle_notification(dev, raw))
        self.assertFalse(dev.state_writes["motion"]["value"])

    def test_reversed_order_motion_detected(self):
        """Reversed order (type at raw[5]): HOME_SECURITY motion detected — older devices."""
        # 71 05 00 00 00 07 FF 07 00  (type=0x07, status=0xFF, event=0x07)
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x07, 0xFF, 0x07, 0x00]
        dev = MockDevice(1, "Motion", address="10",
                         plugin_props={"sensorType": "motion"})
        self.assertTrue(self.p._handle_notification(dev, raw))
        self.assertTrue(dev.state_writes["motion"]["value"])

    def test_reversed_order_door_open(self):
        """Reversed order: ACCESS_CONTROL door open."""
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x06, 0xFF, 0x16, 0x00]
        dev = self._dev()
        self.assertTrue(self.p._handle_notification(dev, raw))
        self.assertTrue(dev.state_writes["contact"]["value"])


# ==============================================================================
# Tests: serial API frame unwrapping in _extract_node_and_bytes
# ==============================================================================

class TestExtractNodeAndBytes(unittest.TestCase):
    """
    When subscribeToIncoming() is active, Indigo delivers the full Z-Wave
    serial API frame. _extract_node_and_bytes() must unwrap it.
    Frame: [01, LEN, 00, 04, rxStatus, srcNode, cmdLen, cmd_bytes..., checksum]
    """

    def setUp(self):
        self.p = make_plugin()

    def _cmd(self, node_id, raw_bytes):
        """Build a mock cmd dict as Indigo delivers it."""
        mock_cmd = MagicMock()
        mock_cmd.get = lambda key, default=None: {
            "nodeId":  node_id,
            "bytes":   raw_bytes,
        }.get(key, default)
        return mock_cmd

    def _serial_frame(self, node_id, payload):
        """Wrap a Z-Wave payload in a serial API APPLICATION_COMMAND_HANDLER frame."""
        cmd_len = len(payload)
        body    = [0x00, 0x04, 0x00, node_id, cmd_len] + list(payload)
        length  = len(body) + 1   # body + checksum byte
        frame   = [0x01, length] + body + [0xFF]   # 0xFF = dummy checksum
        return frame

    def test_serial_frame_unwrapped_correctly(self):
        """Temperature report wrapped in serial API frame is unwrapped to raw payload."""
        payload = [0x31, 0x05, 0x01, 0x22, 0x00, 0xDA]   # 21.8 degC
        frame   = self._serial_frame(106, payload)
        node_id, raw = self.p._extract_node_and_bytes(self._cmd(106, frame))
        self.assertEqual(node_id, 106)
        self.assertEqual(raw, payload)

    def test_plain_bytes_passed_through_unchanged(self):
        """Bytes that are already a Z-Wave command (no serial framing) pass through unchanged."""
        payload = [0x31, 0x05, 0x01, 0x22, 0x00, 0xD7]   # 21.5 degC
        node_id, raw = self.p._extract_node_and_bytes(self._cmd(50, payload))
        self.assertEqual(node_id, 50)
        self.assertEqual(raw, payload)

    def test_notification_frame_unwrapped(self):
        """NOTIFICATION report wrapped in serial API frame is unwrapped correctly."""
        payload = [0x71, 0x05, 0x00, 0x00, 0x00, 0xFF, 0x07, 0x07, 0x00]
        frame   = self._serial_frame(106, payload)
        node_id, raw = self.p._extract_node_and_bytes(self._cmd(106, frame))
        self.assertEqual(raw, payload)

    def test_truncated_frame_falls_through_safely(self):
        """A truncated or malformed frame is returned as-is rather than crashing."""
        frame = [0x01, 0x08, 0x00, 0x04, 0x00, 0x6A]   # header only, no cmd_len byte
        node_id, raw = self.p._extract_node_and_bytes(self._cmd(106, frame))
        self.assertEqual(raw, frame)   # unchanged — no crash


# ==============================================================================
# Tests: _init_display_status — startup displayStatus initialisation
# ==============================================================================

class TestInitDisplayStatus(unittest.TestCase):
    """
    _init_display_status() must set displayStatus from existing state values
    at startup/reload so stale values (e.g. "detected" on a Temperature device
    left over from a pre-v3.5 motion event) are corrected immediately.
    """

    def setUp(self):
        self.p = make_plugin()

    def _dev(self, sensor_type, states):
        # displayStatus must exist in the state list for _safe_update to write it
        states = {"displayStatus": "", **states}
        return MockDevice(1, "Test", plugin_props={"sensorType": sensor_type},
                          states=states)

    def test_temperature_sets_display_status(self):
        dev = self._dev("temperature", {"temperature": 22.3})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "22.3 degC")

    def test_temperature_degF_pref_uses_unit(self):
        self.p.temp_unit = "degF"
        dev = self._dev("temperature", {"temperature": 72.1})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "72.1 degF")

    def test_temperature_no_existing_value_leaves_display_status(self):
        dev = self._dev("temperature", {"temperature": None})
        self.p._init_display_status(dev)
        self.assertNotIn("displayStatus", dev.state_writes)

    def test_humidity_sets_display_status(self):
        dev = self._dev("humidity", {"humidity": 65.0})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "65.0 %")

    def test_luminance_sets_display_status(self):
        dev = self._dev("luminance", {"luminance": 450.0})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "450.0 lux")

    def test_motion_detected_sets_display_status(self):
        dev = self._dev("motion", {"motion": True})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "detected")

    def test_motion_clear_sets_display_status(self):
        dev = self._dev("motion", {"motion": False})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "clear")

    def test_contact_open_sets_display_status(self):
        dev = self._dev("contact", {"contact": True})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "open")

    def test_contact_closed_sets_display_status(self):
        dev = self._dev("contact", {"contact": False})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "closed")

    def test_energy_sets_display_status(self):
        dev = self._dev("energy", {"watts": 1500.0})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "1500.0 W")

    def test_generic_leaves_display_status_unchanged(self):
        dev = self._dev("generic", {"onOffState": True})
        self.p._init_display_status(dev)
        self.assertNotIn("displayStatus", dev.state_writes)

    def test_temperature_stale_detected_overwritten(self):
        """Simulates the v3.5 regression: Temperature device has stale 'detected' displayStatus."""
        dev = self._dev("temperature", {"temperature": 22.3, "displayStatus": "detected"})
        self.p._init_display_status(dev)
        self.assertEqual(dev.states["displayStatus"], "22.3 degC")


# ==============================================================================
# v5.10 deep-review regression tests (code-fix batch)
# ==============================================================================

class TestExtractNotifUserMask(unittest.TestCase):
    """v5.10: the NOTIFICATION properties byte carries the event-params length
    in bits [4:0]; the upper bits (Sequence flag + reserved) must be masked
    before it is used as a length, or a frame with the Sequence flag set and
    zero params is misread as having a user id."""

    def setUp(self):
        self.p = make_plugin()

    def test_seq_flag_with_zero_length_reads_no_user(self):
        # raw[8] = 0x80 (Sequence flag set, length bits = 0) -> no user params.
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x06, 0xFF, 0x05, 0x80, 0x2A]
        self.assertIsNone(self.p._extract_notif_user(raw))

    def test_length_one_reads_user(self):
        # raw[8] = 0x81 (Sequence flag + length 1) -> user id at raw[9].
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x06, 0xFF, 0x05, 0x81, 0x2A]
        self.assertEqual(self.p._extract_notif_user(raw), 0x2A)

    def test_user_zero_is_none(self):
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x06, 0xFF, 0x05, 0x01, 0x00]
        self.assertIsNone(self.p._extract_notif_user(raw))


class TestPlugStateWriteGuards(unittest.TestCase):
    """v5.10: battery/batteryLow/wakeUpInterval are written via _safe_update so
    a stray report to the Plug/Relay type (which declares none of them) does
    not raise a client 'illegal state key' error."""

    def setUp(self):
        self.p = make_plugin()

    def _plug(self):
        # Explicit states dict = only the states the Plug type declares.
        return MockDevice(1, "Plug", address="12",
                          plugin_props={"sensorType": "plug"},
                          states={"switchState": False, "onOffState": False,
                                  "watts": 0, "lastUpdate": ""})

    def test_battery_report_on_plug_does_not_write_battery(self):
        dev = self._plug()
        self.p._handle_battery(dev, [0x80, 0x03, 0x55])   # 85%
        self.assertNotIn("battery", dev.state_writes)
        self.assertNotIn("batteryLow", dev.state_writes)

    def test_wakeup_interval_on_plug_does_not_write(self):
        dev = self._plug()
        self.p._handle_wake_up(dev, 0x06, [0x84, 0x06, 0x00, 0x01, 0x2C, 0x0C])
        self.assertNotIn("wakeUpInterval", dev.state_writes)

    def test_battery_report_on_sensor_still_writes(self):
        dev = MockDevice(2, "Motion", address="12",
                         plugin_props={"sensorType": "motion"})   # PermissiveStates
        self.p._handle_battery(dev, [0x80, 0x03, 0x55])
        self.assertEqual(dev.state_writes["battery"]["value"], 85)


class TestRunConcurrentThreadIsolation(unittest.TestCase):
    """v5.10: one exception in a stale-check tick logs-and-continues instead of
    permanently killing the worker thread."""

    def test_tick_exception_does_not_kill_loop(self):
        p = make_plugin()

        class _Stop(Exception):
            pass
        p.StopThread = _Stop

        calls = {"n": 0}
        def _boom():
            calls["n"] += 1
            raise ValueError("transient")
        p._check_stale_devices = _boom

        # sleep() runs after the guarded tick; raise StopThread on the 2nd
        # sleep so we prove the loop survived the first tick's exception.
        def _sleep(_secs):
            if calls["n"] >= 2:
                raise _Stop()
        p.sleep = _sleep

        p.runConcurrentThread()   # must return cleanly, not propagate ValueError
        self.assertGreaterEqual(calls["n"], 2)
        p.logger.error.assert_called()


class TestNodeIdCoercion(unittest.TestCase):
    """v5.10: a node_id delivered as a string is coerced to int so it matches
    the int-keyed node_to_device map instead of silently dropping reports."""

    def setUp(self):
        self.p = make_plugin()

    def test_string_node_id_coerced_to_int(self):
        node_id, raw = self.p._extract_node_and_bytes(
            {"nodeId": "42", "bytes": [0x30, 0x03, 0xFF]})
        self.assertEqual(node_id, 42)
        self.assertIsInstance(node_id, int)

    def test_non_numeric_node_id_becomes_none(self):
        node_id, _ = self.p._extract_node_and_bytes(
            {"nodeId": "bad", "bytes": [0x30, 0x03, 0xFF]})
        self.assertIsNone(node_id)


class TestBasicLevelClamp(unittest.TestCase):
    """v5.10: _handle_basic clamps reserved values 0x64-0xFE to 99, matching
    the SWITCH_MULTILEVEL handler."""

    def setUp(self):
        self.p = make_plugin()

    def test_reserved_value_clamped(self):
        dev = MockDevice(1, "Relay", address="12",
                         plugin_props={"sensorType": "generic"})
        self.p._handle_basic(dev, [0x20, 0x03, 0xFE])
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 99)

    def test_ff_is_on_full(self):
        dev = MockDevice(1, "Relay", address="12",
                         plugin_props={"sensorType": "generic"})
        self.p._handle_basic(dev, [0x20, 0x03, 0xFF])
        self.assertEqual(dev.state_writes["dimLevel"]["value"], 99)


class TestStaleDisableRestores(unittest.TestCase):
    """v5.10: turning stale detection off restores any device left flagged
    offline instead of stranding it."""

    def test_disabled_clears_flagged_offline(self):
        p = make_plugin()
        p.stale_enabled = False
        dev = MockDevice(7, "Sensor", address="12",
                         plugin_props={"sensorType": "motion"})
        p.stale_device_ids = {7}
        _indigo.devices = MockDevicesDict({7: dev})
        p._check_stale_devices()
        self.assertEqual(dev.state_writes["deviceOnline"]["value"], True)
        self.assertEqual(p.stale_device_ids, set())


class TestNotificationElseBranches(unittest.TestCase):
    """v5.10: notification branches log an unrecognised event instead of
    silently returning True with no state change and no log line."""

    def setUp(self):
        self.p = make_plugin()

    def _notif(self, notif_type, notif_event):
        return [0x71, 0x05, 0x00, 0x00, 0x00, notif_type, 0xFF, notif_event, 0x00]

    def test_unlisted_smoke_event_logs(self):
        dev = MockDevice(1, "Smoke", address="12",
                         plugin_props={"sensorType": "generic"})
        # NOTIF_SMOKE=0x01, event 0x07 is not mapped -> must log, not go silent.
        self.assertTrue(self.p._handle_notification(dev, self._notif(0x01, 0x07)))
        self.p.logger.info.assert_called()
        self.assertNotIn("smoke", dev.state_writes)


# ==============================================================================
# v5.11 deep-review TEST-BUILDOUT batch (no code change — fills high/medium
# test-gaps the review flagged: door lock, plug control, node-map lifecycle,
# thermostat setpoint, central scene, lock-via-notification, notification
# branches, triple-nested encapsulation)
# ==============================================================================

class TestHandleDoorLock(unittest.TestCase):
    """DOOR_LOCK_OPERATION_REPORT (CC=0x62 CMD=0x03) — security-relevant decode."""

    def setUp(self):
        self.p = make_plugin()

    def _dev(self):
        return MockDevice(1, "Front Door Lock", address="20",
                          plugin_props={"sensorType": "lock"})

    def test_secured_mode_locked(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_door_lock(dev, [0x62, 0x03, 0xFF]))
        self.assertTrue(dev.state_writes["lockState"]["value"])
        self.assertTrue(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "locked")

    def test_unsecured_mode_unlocked(self):
        dev = self._dev()
        self.p._handle_door_lock(dev, [0x62, 0x03, 0x00])
        self.assertFalse(dev.state_writes["lockState"]["value"])
        self.assertFalse(dev.state_writes["onOffState"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "unlocked")

    def _cond(self, byte):
        dev = self._dev()
        self.p._handle_door_lock(dev, [0x62, 0x03, 0xFF, 0x00, byte, 0, 0])
        return (dev.state_writes["boltState"]["value"],
                dev.state_writes["latchState"]["value"])

    def test_v2_condition_0xFD_bolt_locked_latch_closed(self):
        # SDS13781: 0xFD = bit0 1 (door closed), bit1 0 (bolt locked), bit2 1 (latch closed)
        self.assertEqual(self._cond(0xFD), (True, True))

    def test_v2_condition_0xFA_bolt_unlocked_latch_open(self):
        # 0xFA = bit0 0 (door open), bit1 1 (bolt unlocked), bit2 0 (latch open)
        self.assertEqual(self._cond(0xFA), (False, False))

    def test_v2_condition_0x00_bolt_locked_latch_open(self):
        self.assertEqual(self._cond(0x00), (True, False))

    def test_v2_condition_0x06_bolt_unlocked_latch_closed(self):
        self.assertEqual(self._cond(0x06), (False, True))

    def test_decode_each_bit_both_ways(self):
        dec = _plugin_mod.Plugin._decode_door_condition
        # (door_closed, bolt_locked, latch_closed)
        self.assertEqual(dec(0x00), (False, True,  False))
        self.assertEqual(dec(0x01), (True,  True,  False))   # door bit
        self.assertEqual(dec(0x02), (False, False, False))   # bolt bit
        self.assertEqual(dec(0x04), (False, True,  True))    # latch bit
        self.assertEqual(dec(0xFD), (True,  True,  True))
        self.assertEqual(dec(0xFA), (False, False, False))

    def test_too_short_returns_false(self):
        self.assertFalse(self.p._handle_door_lock(self._dev(), [0x62, 0x03]))


class TestPrefIntGuard(unittest.TestCase):
    """v5.15: a blank or non-numeric staleThresholdHours / lowBatteryPercent
    falls back to its default with a WARNING naming the field, in both
    __init__ and closedPrefsConfigUi."""

    def test_blank_and_junk_fall_back_with_warning(self):
        p = make_plugin()
        self.assertEqual(p._pref_int({"staleThresholdHours": ""}, "staleThresholdHours", 24), 24)
        self.assertEqual(p._pref_int({"lowBatteryPercent": "abc"}, "lowBatteryPercent", 20), 20)
        self.assertEqual(p.logger.warning.call_count, 2)
        self.assertIn("staleThresholdHours", str(p.logger.warning.call_args_list[0]))

    def test_numeric_string_is_used(self):
        p = make_plugin()
        self.assertEqual(p._pref_int({"staleThresholdHours": "168"}, "staleThresholdHours", 24), 168)
        p.logger.warning.assert_not_called()

    def test_closed_prefs_survives_blank_values(self):
        p = make_plugin()
        p.closedPrefsConfigUi({"staleThresholdHours": "", "lowBatteryPercent": None}, False)
        self.assertEqual((p.stale_hours, p.low_batt_pct), (24, 20))

    def test_init_survives_blank_values(self):
        # PluginBase is a bare `object` under the mock, so stand in for the
        # zero-argument super() that __init__ calls (module globals shadow
        # the builtin) and give the instance its logger there.
        p = _plugin_mod.Plugin.__new__(_plugin_mod.Plugin)

        class _Super:
            def __init__(self, *a, **k):
                p.logger = MagicMock()
        _plugin_mod.super = lambda *a: _Super()
        try:
            _plugin_mod.Plugin.__init__(
                p, "id", "name", "5.15",
                {"staleThresholdHours": "", "lowBatteryPercent": "x",
                 "timestampEnabled": False})
        finally:
            del _plugin_mod.super
        self.assertEqual((p.stale_hours, p.low_batt_pct), (24, 20))
        self.assertEqual(p.logger.warning.call_count, 2)


class TestActionControlDevice(unittest.TestCase):
    """Plug/Relay on/off/toggle delegation to the native source device."""

    def setUp(self):
        self.p = make_plugin()
        _indigo.device.reset_mock()
        _indigo.kDeviceAction.TurnOn  = "TurnOn"
        _indigo.kDeviceAction.TurnOff = "TurnOff"
        _indigo.kDeviceAction.Toggle  = "Toggle"
        # source device 30 must exist for the not-found guard to pass
        _indigo.devices = MockDevicesDict({30: MockDevice(30, "Native", address="12")})

    def _plug(self, on_state=False, source="30"):
        return MockDevice(1, "Plug", address="12", on_state=on_state,
                          plugin_props={"sensorType": "plug", "sourceDeviceId": source})

    def _action(self, cmd):
        a = MagicMock()
        a.deviceAction = cmd
        return a

    def test_turn_on_delegates(self):
        self.p.actionControlDevice(self._action("TurnOn"), self._plug())
        _indigo.device.turnOn.assert_called_once_with(30)

    def test_turn_off_delegates(self):
        self.p.actionControlDevice(self._action("TurnOff"), self._plug())
        _indigo.device.turnOff.assert_called_once_with(30)

    def test_toggle_when_on_turns_off(self):
        self.p.actionControlDevice(self._action("Toggle"), self._plug(on_state=True))
        _indigo.device.turnOff.assert_called_once_with(30)

    def test_toggle_when_off_turns_on(self):
        self.p.actionControlDevice(self._action("Toggle"), self._plug(on_state=False))
        _indigo.device.turnOn.assert_called_once_with(30)

    def test_non_plug_warns_and_does_nothing(self):
        dev = MockDevice(2, "Motion", address="12",
                         plugin_props={"sensorType": "motion"})
        self.p.actionControlDevice(self._action("TurnOn"), dev)
        _indigo.device.turnOn.assert_not_called()
        self.p.logger.warning.assert_called()

    def test_blank_source_errors_and_does_nothing(self):
        self.p.actionControlDevice(self._action("TurnOn"), self._plug(source=""))
        _indigo.device.turnOn.assert_not_called()
        self.p.logger.error.assert_called()


class TestNodeMapLifecycle(unittest.TestCase):
    """deviceStartComm / deviceStopComm build and tear down node_to_device."""

    def setUp(self):
        self.p = make_plugin()
        self.p.node_to_device = {}
        self.p._devices_starting = set()
        self.devs = MockDevicesDict()
        _indigo.devices = self.devs

    def _dev(self, dev_id, node="42"):
        d = MockDevice(dev_id, f"Dev{dev_id}", address=node,
                       plugin_props={"sensorType": "motion", "nodeId": node})
        self.devs[dev_id] = d
        return d

    def test_start_adds_int_keyed_entry(self):
        self.p.deviceStartComm(self._dev(101))
        self.assertIn(42, self.p.node_to_device)
        self.assertIsInstance(list(self.p.node_to_device.keys())[0], int)
        self.assertEqual(self.p.node_to_device[42], [101])

    def test_two_devices_share_one_node(self):
        self.p.deviceStartComm(self._dev(101))
        self.p.deviceStartComm(self._dev(102))
        self.assertEqual(sorted(self.p.node_to_device[42]), [101, 102])

    def test_stop_removes_and_deletes_empty(self):
        self.p.deviceStartComm(self._dev(101))
        self.p.deviceStartComm(self._dev(102))
        self.p.deviceStopComm(self.devs[101])
        self.assertEqual(self.p.node_to_device[42], [102])
        self.p.deviceStopComm(self.devs[102])
        self.assertNotIn(42, self.p.node_to_device)

    def test_reentry_guard_blocks_double_add(self):
        dev = self._dev(101)
        self.p._devices_starting = {101}      # pretend a start is already in progress
        self.p.deviceStartComm(dev)
        self.assertNotIn(42, self.p.node_to_device)   # returned early, no append


class TestHandleThermostatSetpoint(unittest.TestCase):
    """THERMOSTAT_SETPOINT_REPORT (CC=0x43 CMD=0x03)."""

    def _dev(self):
        return MockDevice(1, "Stat", address="12",
                          plugin_props={"sensorType": "generic"})

    def test_heat_setpoint_celsius(self):
        p = make_plugin(temp_unit="degC")
        # sp_type=0x01 heat, prec=1 scale=0(C) size=2 -> 0x22; value 215 -> 21.5
        dev = self._dev()
        self.assertTrue(p._handle_thermostat_setpoint(dev, [0x43, 0x03, 0x01, 0x22, 0x00, 0xD7]))
        self.assertAlmostEqual(dev.state_writes["thermostatSetpoint"]["value"], 21.5)
        self.assertEqual(dev.state_writes["thermostatSetpointType"]["value"], "heat")

    def test_fahrenheit_converted_to_celsius(self):
        p = make_plugin(temp_unit="degC")
        # scale=1 (F), value 68.0F -> 20.0C. prec=1 size=2 scale=1 -> (1<<5)|(1<<3)|2 = 0x2A
        dev = self._dev()
        p._handle_thermostat_setpoint(dev, [0x43, 0x03, 0x01, 0x2A, 0x02, 0xA8])  # 680 -> 68.0F
        self.assertAlmostEqual(dev.state_writes["thermostatSetpoint"]["value"], 20.0, places=1)

    def test_too_short_returns_false(self):
        self.assertFalse(make_plugin()._handle_thermostat_setpoint(self._dev(), [0x43, 0x03, 0x01]))


class TestHandleCentralScene(unittest.TestCase):
    """CENTRAL_SCENE_NOTIFICATION (CC=0x5B CMD=0x03)."""

    def setUp(self):
        self.p = make_plugin()

    def _dev(self):
        return MockDevice(1, "WallMote", address="12",
                          plugin_props={"sensorType": "scene"})

    def test_scene_1_pressed(self):
        dev = self._dev()
        self.assertTrue(self.p._handle_central_scene(dev, [0x5B, 0x03, 0x01, 0x00, 0x01]))
        self.assertEqual(dev.state_writes["lastScene"]["value"], 1)
        self.assertEqual(dev.state_writes["lastSceneAction"]["value"], "pressed")
        self.assertTrue(dev.state_writes["onOffState"]["value"])

    def test_scene_2_double_press(self):
        dev = self._dev()
        self.p._handle_central_scene(dev, [0x5B, 0x03, 0x02, 0x03, 0x02])
        self.assertEqual(dev.state_writes["lastScene"]["value"], 2)
        self.assertEqual(dev.state_writes["lastSceneAction"]["value"], "double")

    def test_key_released_sets_off(self):
        dev = self._dev()
        self.p._handle_central_scene(dev, [0x5B, 0x03, 0x03, 0x01, 0x01])  # released
        self.assertFalse(dev.state_writes["onOffState"]["value"])

    def test_slow_refresh_bit_stripped(self):
        dev = self._dev()
        # key_attr 0x80 | 0x00 = pressed with slow-refresh bit set
        self.p._handle_central_scene(dev, [0x5B, 0x03, 0x01, 0x80, 0x01])
        self.assertEqual(dev.state_writes["lastSceneAction"]["value"], "pressed")


class TestLockViaNotification(unittest.TestCase):
    """ACCESS_CONTROL lock/unlock events via NOTIFICATION with user ids."""

    def setUp(self):
        self.p = make_plugin()

    def _dev(self):
        return MockDevice(1, "Lock", address="12",
                          plugin_props={"sensorType": "lock"})

    def test_rf_lock_with_user(self):
        # reversed byte order: raw[5]=type 0x06, raw[6]=status 0xFF, raw[7]=event 0x03 (RF lock)
        # raw[8]=properties 0x01 (len 1), raw[9]=user 5
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x06, 0xFF, 0x03, 0x01, 0x05]
        dev = self._dev()
        self.assertTrue(self.p._handle_notification(dev, raw))
        self.assertTrue(dev.state_writes["lockState"]["value"])
        self.assertEqual(dev.state_writes["lastUser"]["value"], 5)

    def test_keypad_unlock(self):
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x06, 0xFF, 0x06, 0x00]  # keypad unlock, no user
        dev = self._dev()
        self.p._handle_notification(dev, raw)
        self.assertFalse(dev.state_writes["lockState"]["value"])

    def test_lock_jammed_warns(self):
        raw = [0x71, 0x05, 0x00, 0x00, 0x00, 0x06, 0xFF, 0x0B, 0x00]  # jammed
        dev = self._dev()
        self.p._handle_notification(dev, raw)
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "jammed")
        self.p.logger.warning.assert_called()


class TestNotificationBranches(unittest.TestCase):
    """POWER_MANAGEMENT / HEAT / SYSTEM / SIREN / GAS / WATER_VALVE branches."""

    def setUp(self):
        self.p = make_plugin()

    def _dev(self):
        return MockDevice(1, "Dev", address="12",
                          plugin_props={"sensorType": "generic"})

    def _notif(self, ntype, event, status=0xFF):
        return [0x71, 0x05, 0x00, 0x00, 0x00, ntype, status, event, 0x00]

    def test_power_replace_battery_now(self):
        dev = self._dev()
        self.p._handle_notification(dev, self._notif(0x08, 0x0B))  # replace battery now
        self.assertTrue(dev.state_writes["batteryLow"]["value"])

    def test_heat_over_temperature(self):
        dev = self._dev()
        self.p._handle_notification(dev, self._notif(0x04, 0x02))
        self.assertTrue(dev.state_writes["heatAlarm"]["value"])
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "hot")

    def test_siren_active(self):
        dev = self._dev()
        self.p._handle_notification(dev, self._notif(0x0E, 0x01))
        self.assertTrue(dev.state_writes["sirenActive"]["value"])
        self.assertTrue(dev.state_writes["onOffState"]["value"])

    def test_gas_leak(self):
        dev = self._dev()
        self.p._handle_notification(dev, self._notif(0x12, 0x02))
        self.assertTrue(dev.state_writes["gasLeak"]["value"])

    def test_water_valve_operating(self):
        dev = self._dev()
        self.p._handle_notification(dev, self._notif(0x0F, 0x01))
        self.assertTrue(dev.state_writes["valveOpen"]["value"])

    def test_system_hardware_failure_warns(self):
        dev = self._dev()
        self.p._handle_notification(dev, self._notif(0x09, 0x01))
        self.assertEqual(dev.state_writes["displayStatus"]["value"], "hardware failure")


class TestTripleNestedEncapsulation(unittest.TestCase):
    """CRC-16 > Multi-Channel > Supervision wrapping a report — all three
    layers peeled in one pass (the spec's maximum nesting)."""

    def setUp(self):
        self.p = make_plugin()

    def test_crc16_multichannel_supervision_nest(self):
        inner = [0x30, 0x03, 0xFF, 0x0C]          # SENSOR_BINARY motion (type 0x0C) active
        sup   = [0x6C, 0x01, 0x2A, len(inner)] + inner
        mc    = [0x60, 0x0D, 0x01, 0x00] + sup    # src_ep=1
        crc   = [0x56, 0x01] + mc + [0xAB, 0xCD]
        dev = MockDevice(1, "Motion", address="12",
                         plugin_props={"sensorType": "motion", "endpointId": ""})
        self.p._route_zwave_report(dev, 12, crc[0], crc[1], crc, "")
        self.assertTrue(dev.state_writes["motion"]["value"])


class TestBatteryThresholdAndLuminanceScale(unittest.TestCase):
    """Battery <=20% low flag + sensorType=battery branch, luminance scale=0 (%)."""

    def test_battery_at_threshold_is_low(self):
        p = make_plugin()
        dev = MockDevice(1, "Batt", address="12",
                         plugin_props={"sensorType": "battery"})
        p._handle_battery(dev, [0x80, 0x03, 0x14])   # 20%
        self.assertTrue(dev.state_writes["batteryLow"]["value"])
        self.assertFalse(dev.state_writes["onOffState"]["value"])  # battery type: online=not low

    def test_battery_above_threshold_not_low(self):
        p = make_plugin()
        dev = MockDevice(1, "Batt", address="12",
                         plugin_props={"sensorType": "battery"})
        p._handle_battery(dev, [0x80, 0x03, 0x15])   # 21%
        self.assertFalse(dev.state_writes["batteryLow"]["value"])

    def test_luminance_scale_zero_is_percent(self):
        p = make_plugin()
        dev = MockDevice(1, "Lux", address="12",
                         plugin_props={"sensorType": "luminance"})
        # SENSOR_MULTILEVEL type 0x03 luminance, scale=0 -> percent. prec=0 size=1 -> 0x01, value 50
        p._handle_multilevel(dev, [0x31, 0x05, 0x03, 0x01, 0x32])
        self.assertIn("%", dev.state_writes["displayStatus"]["value"])


# ==============================================================================
# v5.12 deep-review IMPROVEMENTS batch
# ==============================================================================

class TestConfigurableLowBattery(unittest.TestCase):
    """v5.12: the low-battery threshold is configurable (was hard-coded 20%)."""

    def _dev(self):
        return MockDevice(1, "Batt", address="12",
                          plugin_props={"sensorType": "battery"})

    def test_custom_threshold_30(self):
        p = make_plugin()
        p.low_batt_pct = 30
        dev = self._dev()
        p._handle_battery(dev, [0x80, 0x03, 0x1E])   # 30%
        self.assertTrue(dev.state_writes["batteryLow"]["value"])

    def test_custom_threshold_not_triggered(self):
        p = make_plugin()
        p.low_batt_pct = 10
        dev = self._dev()
        p._handle_battery(dev, [0x80, 0x03, 0x0F])   # 15% > 10
        self.assertFalse(dev.state_writes["batteryLow"]["value"])

    def test_missing_attr_defaults_to_20(self):
        p = make_plugin()   # make_plugin does not set low_batt_pct
        dev = self._dev()
        p._handle_battery(dev, [0x80, 0x03, 0x14])   # 20%
        self.assertTrue(dev.state_writes["batteryLow"]["value"])


class TestEnergyDisplayStatusNoFlap(unittest.TestCase):
    """v5.12: on Energy/Plug devices only power (W) drives displayStatus, so
    interleaved V/A/kWh reports no longer make it flap."""

    def _dev(self, stype):
        return MockDevice(1, "Meter", address="12",
                          plugin_props={"sensorType": stype})

    def test_energy_power_sets_display(self):
        p = make_plugin()
        dev = self._dev("energy")
        p._handle_meter(dev, [0x32, 0x02, 0x01, 0x12, 0x05, 0xDC])  # 1500 W (scale 2)
        self.assertIn("W", dev.state_writes["displayStatus"]["value"])

    def test_energy_voltage_does_not_touch_display(self):
        p = make_plugin()
        dev = self._dev("energy")
        # electric scale 4 = Volts: prec_scale_size 0x22 (prec1,scale_lsb0... need scale=4)
        # scale 4 needs scale2 bit (meter_type_rate bit7) set: 0x81, scale_lsb 0 -> scale=4
        p._handle_meter(dev, [0x32, 0x02, 0x81, 0x22, 0x08, 0xFC])  # ~230.0 V
        self.assertEqual(dev.state_writes["voltage"]["value"], 230.0)
        self.assertNotIn("displayStatus", dev.state_writes)

    def test_generic_still_shows_any_meter_value(self):
        p = make_plugin()
        dev = self._dev("generic")
        p._handle_meter(dev, [0x32, 0x02, 0x81, 0x22, 0x08, 0xFC])  # voltage
        self.assertIn("displayStatus", dev.state_writes)


class TestParserSelfTest(unittest.TestCase):
    """v5.12: the built-in parser self-test replays documented sample reports
    and every documented case must pass (this is the plugin's no-hardware
    regression net exposed as a menu item)."""

    def test_all_self_test_cases_pass(self):
        p = make_plugin()
        _indigo.devices = MockDevicesDict()
        # runSelfTest logs [PASS]/[FAIL] lines; assert no FAIL/ERR was logged.
        p.runSelfTest()
        logged = [str(c) for c in p.logger.warning.call_args_list] + \
                 [str(c) for c in p.logger.error.call_args_list]
        fails = [ln for ln in logged if "[FAIL]" in ln or "[ERR" in ln]
        self.assertEqual(fails, [], msg=f"self-test cases failed: {fails}")


# ==============================================================================
# Entry point
# ==============================================================================

if __name__ == "__main__":
    unittest.main(verbosity=2)
