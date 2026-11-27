"""A battery that stops reporting its percentage while charging (percentage 0)
must not show up as 0%: Moukey keeps the last real value, falls back to the
Unified Battery level band, and only reports nothing when it knows nothing."""

import unittest
from unittest.mock import patch

from core import hid_gesture
from core.hid_gesture import (
    FEAT_BATTERY_STATUS,
    FEAT_UNIFIED_BATT,
    MY_SW,
    HidGestureListener,
)

UNIFIED_FULL, UNIFIED_GOOD, UNIFIED_LOW, UNIFIED_CRITICAL = 0x08, 0x04, 0x02, 0x01
DISCHARGING, RECHARGING = 0, 1


def _unified(percent, band=UNIFIED_GOOD, status=DISCHARGING):
    """Unified Battery getStatus / broadcast payload."""
    return [percent, band, status, 0]


class ParseTests(unittest.TestCase):
    parse = staticmethod(HidGestureListener._parse_battery_params)

    def test_a_real_percentage_is_kept(self):
        self.assertEqual(self.parse(_unified(80), FEAT_UNIFIED_BATT), (80, False))
        self.assertEqual(self.parse(_unified(80, status=RECHARGING), FEAT_UNIFIED_BATT),
                         (80, True))

    def test_zero_percent_is_unknown_not_empty(self):
        self.assertEqual(
            self.parse(_unified(0, status=RECHARGING), FEAT_UNIFIED_BATT),
            (None, True))
        self.assertEqual(self.parse([0, 0, 1], FEAT_BATTERY_STATUS), (None, True))

    def test_charging_states(self):
        for status, charging in ((0, False), (1, True), (2, True), (3, True),
                                 (4, True), (5, False)):
            with self.subTest(status=status):
                self.assertEqual(self.parse([50, 0, status])[1], charging)

    def test_out_of_range_or_missing_level_is_rejected(self):
        self.assertIsNone(self.parse([]))
        self.assertIsNone(self.parse([101, 0, 0]))

    def test_band_approximation_only_for_unified_battery(self):
        approx = HidGestureListener._approx_battery_level
        self.assertEqual(approx(_unified(0, UNIFIED_FULL), FEAT_UNIFIED_BATT), 90)
        self.assertEqual(approx(_unified(0, UNIFIED_GOOD), FEAT_UNIFIED_BATT), 50)
        self.assertEqual(approx(_unified(0, UNIFIED_LOW), FEAT_UNIFIED_BATT), 20)
        self.assertEqual(approx(_unified(0, UNIFIED_CRITICAL), FEAT_UNIFIED_BATT), 5)
        self.assertIsNone(approx(_unified(0, 0x00), FEAT_UNIFIED_BATT))
        # 0x1000 params[1] is the "next level", not a band
        self.assertIsNone(approx([0, 0x08, 1], FEAT_BATTERY_STATUS))


class _Listener:
    """A listener whose getStatus replies come from a script."""

    def __init__(self, feature_id=FEAT_UNIFIED_BATT):
        self.listener = HidGestureListener()
        self.listener._battery_idx = 0x08
        self.listener._battery_feature_id = feature_id
        self.listener._dev = object()
        self.listener._device_type = "keyboard"
        self.events = []
        self.listener._on_battery = lambda *args: self.events.append(args)

    def poll(self, params):
        with patch.object(self.listener, "_request",
                          return_value=(0, 0, 0, 0, params)):
            return self.listener._read_current_battery()

    def broadcast(self, params):
        self.listener._process_report(0x08, 0, params, 0)


class PolledReadTests(unittest.TestCase):
    def test_charging_keyboard_keeps_its_last_percentage(self):
        dev = _Listener()
        self.assertEqual(dev.poll(_unified(80)), (80, False))
        # cable plugged in: the keyboard reports 0% while charging
        self.assertEqual(dev.poll(_unified(0, status=RECHARGING)), (80, True))
        # unplugged again: the real value is back at once
        self.assertEqual(dev.poll(_unified(81)), (81, False))

    def test_band_is_used_when_no_real_value_was_seen(self):
        dev = _Listener()
        self.assertEqual(
            dev.poll(_unified(0, UNIFIED_GOOD, status=RECHARGING)), (50, True))

    def test_an_approximation_never_replaces_the_last_real_value(self):
        dev = _Listener()
        dev.poll(_unified(80))
        dev.poll(_unified(0, UNIFIED_GOOD, status=RECHARGING))
        self.assertEqual(dev.poll(_unified(0, UNIFIED_GOOD, status=RECHARGING)),
                         (80, True))

    def test_battery_status_feature_with_no_history_reports_nothing(self):
        dev = _Listener(FEAT_BATTERY_STATUS)
        self.assertIsNone(dev.poll([0, 0, RECHARGING]))

    def test_battery_status_feature_keeps_its_last_value(self):
        dev = _Listener(FEAT_BATTERY_STATUS)
        dev.poll([60, 50, DISCHARGING])
        self.assertEqual(dev.poll([0, 0, RECHARGING]), (60, True))


class BroadcastTests(unittest.TestCase):
    def test_plugging_in_does_not_push_zero_percent(self):
        dev = _Listener()
        dev.broadcast(_unified(80))
        dev.broadcast(_unified(0, status=RECHARGING))
        dev.broadcast(_unified(80))
        self.assertEqual(dev.events, [
            (80, False, "keyboard"),
            (80, True, "keyboard"),
            (80, False, "keyboard"),
        ])

    def test_poll_and_broadcast_share_the_last_real_value(self):
        dev = _Listener()
        dev.poll(_unified(73))
        dev.broadcast(_unified(0, status=RECHARGING))
        self.assertEqual(dev.events, [(73, True, "keyboard")])

    def test_nothing_known_means_no_event(self):
        dev = _Listener(FEAT_BATTERY_STATUS)
        dev.broadcast([0, 0, RECHARGING])
        self.assertEqual(dev.events, [])

    def test_our_own_replies_are_not_broadcasts(self):
        dev = _Listener()
        dev.listener._process_report(0x08, 0, _unified(0, status=RECHARGING), MY_SW)
        self.assertEqual(dev.events, [])


class SessionIsolationTests(unittest.TestCase):
    def test_last_real_value_is_kept_per_device_session(self):
        self.assertIn("_last_exact_battery", HidGestureListener._CURSOR_FIELDS)


if __name__ == "__main__":
    unittest.main()
