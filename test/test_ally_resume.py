"""Exercise real Ally RGB report generation with mocked HID transport."""
import logging
import sys
import types
import unittest
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock, call, patch


class AllyResumeTests(unittest.TestCase):
    def setUp(self):
        config = types.ModuleType("config")
        config.logger = logging.getLogger(__name__)
        config.PRODUCT_NAME = "ROG Xbox Ally X RC73XA"
        config.DEFAULT_BRIGHTNESS = 50
        config.LED_PATH = "/nonexistent/huesync-test"
        config.SOFTWARE_EFFECT_UPDATE_RATE = 30
        self.hid = types.ModuleType("lib_hid")
        self.hid.HIDException = OSError
        self.led = Mock()
        self.dynamic = Mock()
        self.hid.Device = Mock(
            side_effect=lambda path: {b"rgb": self.led, b"dynamic": self.dynamic}[path]
        )
        self.hid.enumerate = Mock(return_value=[
            dict(vendor_id=0x0B05, product_id=0x1B4C, usage_page=0xFF31,
                 usage=0x80, path=b"rgb", interface_number=0),
            dict(vendor_id=0x0B05, product_id=0x1B4C, usage_page=0x59,
                 usage=1, path=b"dynamic", interface_number=1),
        ])

        sources = Path(__file__).resolve().parents[1] / "py_modules"
        self.enterContext(patch.object(sys, "path", [str(sources), *sys.path]))
        self.enterContext(patch.dict(sys.modules, {"config": config, "lib_hid": self.hid}))
        self.ally = import_module("devices.asus_ally")
        self.hid_rgb = import_module("led.asus_led_device_hid")
        self.device = self.ally.AllyLEDDevice()

        self.color = self.ally.Color(12, 34, 56)
        self.rainbow = self.ally.RGBMode.Rainbow
        self.zones = [[12, 34, 56], [42, 22, 64]]

    def assert_fresh_rgb_reports(self):
        reports = [args[0] for args, _ in self.led.write.call_args_list]
        self.assertEqual(reports[0], self.hid_rgb.config_rgb())
        self.assertEqual(reports[-2:], [self.hid_rgb.RGB_SET, self.hid_rgb.RGB_APPLY])

    def test_hardware_rainbow_only_is_reinitialized_on_every_wake(self):
        self.device.set_color(self.rainbow, self.color, init=True)
        self.assertIsNone(self.device._ally_hid_device)
        expected = self.led.write.call_args_list
        for _ in range(2):
            self.led.reset_mock()
            self.dynamic.reset_mock()
            self.device.resume()
            self.dynamic.write.assert_called_once_with(bytes([0x06, 0x01]))
            # Mirrors Decky's resume callback: reapply the current RGB profile.
            self.device.set_color(self.rainbow, self.color, init=True)
            self.assert_fresh_rgb_reports()
            self.assertEqual(self.led.write.call_args_list, expected)

    def test_custom_hid_zones_reinitialize_only_the_first_frame_after_wake(self):
        self.assertTrue(self.device.set_custom_zone_colors(self.zones, self.zones))
        self.assertIsNone(self.device._hid_device_cache)
        self.led.reset_mock()
        self.dynamic.reset_mock()

        self.device.resume()
        self.dynamic.write.assert_called_once_with(bytes([0x06, 0x01]))
        self.assertTrue(self.device.set_custom_zone_colors(self.zones, self.zones))
        self.assert_fresh_rgb_reports()
        self.led.reset_mock()
        self.assertTrue(self.device.set_custom_zone_colors(self.zones, self.zones))
        self.assertNotIn(call(self.hid_rgb.config_rgb()), self.led.write.call_args_list)
        self.assertNotIn(call(self.hid_rgb.RGB_APPLY), self.led.write.call_args_list)

    def test_invalidates_both_caches_but_uses_dynamic_interface_once(self):
        self.device.set_color(self.rainbow, self.color)
        hardware = self.device._hid_device_cache
        custom = self.hid_rgb.AsusLEDDeviceHID(vid=[0x0B05], pid=[0x1B4C])
        custom.hid_device = self.led
        custom._last_rgb_config = (False, False)
        custom._last_mode = self.rainbow
        self.device._ally_hid_device = custom
        self.dynamic.reset_mock()

        self.device.resume()

        for device in (hardware, custom):
            self.assertIsNone(device._last_mode)
            self.assertIsNone(device._last_rgb_config)
        self.dynamic.write.assert_called_once_with(bytes([0x06, 0x01]))

    def test_resume_without_a_cache_does_not_open_hid(self):
        self.device.resume()
        self.hid.Device.assert_not_called()
        self.hid.enumerate.assert_not_called()

    def test_original_ally_does_not_touch_dynamic_lighting(self):
        self.device._hid_device_cache = self.hid_rgb.AsusLEDDeviceHID(pid=[0x1ABE])
        self.device.resume()
        self.hid.enumerate.assert_not_called()
        self.dynamic.write.assert_not_called()

    def test_dynamic_lighting_error_does_not_prevent_rgb_reapply(self):
        self.device.set_color(self.rainbow, self.color)
        hardware = self.device._hid_device_cache
        with patch.object(hardware, "re_disable_dynamic_lighting", side_effect=OSError):
            with self.assertLogs(__name__, "ERROR"):
                self.device.resume()
        self.led.reset_mock()
        self.device.set_color(self.rainbow, self.color)
        self.assert_fresh_rgb_reports()
