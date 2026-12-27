import unittest
from unittest.mock import patch

from comets.config.settings import AppSettings
from comets.services.telescope_service import TelescopeService


class CameraCommandTests(unittest.TestCase):
    def setUp(self):
        self.service = TelescopeService(AppSettings())
        self.connected = patch.object(self.service, "is_connected", return_value=True)
        self.connected.start()
        self.addCleanup(self.connected.stop)
        self.sent = patch.object(self.service, "_send_command", return_value=True)
        self.mock_send = self.sent.start()
        self.addCleanup(self.sent.stop)

    def test_manual_focus_direction_is_forwarded(self):
        self.assertTrue(self.service.camera_focus_start(0))
        self.mock_send.assert_called_with({
            "action": "camera_focus_start",
            "direction": 0,
        })

    def test_manual_focus_single_step_is_forwarded(self):
        self.assertTrue(self.service.camera_focus_step(1))
        self.mock_send.assert_called_with({
            "action": "camera_focus_step",
            "direction": 1,
        })

    def test_invalid_focus_step_direction_is_rejected(self):
        self.assertFalse(self.service.camera_focus_step(3))
        self.mock_send.assert_not_called()

    def test_invalid_focus_direction_is_rejected(self):
        self.assertFalse(self.service.camera_focus_start(2))
        self.mock_send.assert_not_called()

    def test_focus_position_notification_is_cached(self):
        self.service._handle_bridge_line('{"event":"focus_position","position":1234}')
        self.assertEqual(self.service.latest_focus_position, 1234)

    def test_filter_selection_is_validated(self):
        self.assertTrue(self.service.set_camera_filter("duo-band"))
        self.mock_send.assert_called_with({
            "action": "camera_set_filter",
            "filter": "duo-band",
        })
        self.mock_send.reset_mock()
        self.assertFalse(self.service.set_camera_filter("clear"))
        self.mock_send.assert_not_called()

    def test_gain_range_is_validated(self):
        self.assertTrue(self.service.set_camera_gain(110))
        self.mock_send.assert_called_with({
            "action": "camera_set_gain",
            "value": 110,
        })
        self.mock_send.reset_mock()
        self.assertTrue(self.service.set_camera_gain(240))
        self.mock_send.assert_called_with({
            "action": "camera_set_gain",
            "value": 240,
        })
        self.mock_send.reset_mock()
        self.assertFalse(self.service.set_camera_gain(241))
        self.mock_send.assert_not_called()

    def test_exposure_range_is_validated_and_forwarded_in_milliseconds(self):
        self.assertTrue(self.service.set_camera_exposure(166))
        self.mock_send.assert_called_with({
            "action": "camera_set_exposure",
            "value": 166,
        })
        self.mock_send.reset_mock()
        self.assertTrue(self.service.set_camera_exposure(90000))
        self.mock_send.assert_called_with({
            "action": "camera_set_exposure",
            "value": 90000,
        })
        self.mock_send.reset_mock()
        self.assertFalse(self.service.set_camera_exposure(0))
        self.assertFalse(self.service.set_camera_exposure(90001))
        self.assertFalse(self.service.set_camera_exposure(True))
        self.mock_send.assert_not_called()

    def test_auto_exposure_command_is_forwarded(self):
        self.assertTrue(self.service.set_camera_auto_exposure())
        self.mock_send.assert_called_with({
            "action": "camera_auto_exposure",
        })


if __name__ == "__main__":
    unittest.main()
