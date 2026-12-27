import unittest

from PySide6.QtCore import QCoreApplication

from comets.config.settings import AppSettings
from comets.services.telescope_service import TelescopeService


class TelescopeAutofocusReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.telescope = TelescopeService(AppSettings())
        self.telescope.is_connected = lambda: True
        self.telescope._send_command = lambda command: True
        self.telescope._latest_focus_position = 251

    def test_reference_is_reusable_when_focus_and_pointing_are_unchanged(self):
        self.telescope.record_autofocus_reference()
        self.assertTrue(self.telescope.has_unchanged_autofocus_reference())

    def test_pointing_motion_invalidates_autofocus_reference(self):
        self.telescope.record_autofocus_reference()
        self.assertTrue(self.telescope.move("right"))
        self.assertFalse(self.telescope.has_unchanged_autofocus_reference())

    def test_manual_focus_step_invalidates_autofocus_reference(self):
        self.telescope.record_autofocus_reference()
        self.assertTrue(self.telescope.camera_focus_step(0))
        self.assertFalse(self.telescope.has_unchanged_autofocus_reference())

    def test_focus_position_change_invalidates_autofocus_reference(self):
        self.telescope.record_autofocus_reference()
        self.telescope._latest_focus_position = 252
        self.assertFalse(self.telescope.has_unchanged_autofocus_reference())


if __name__ == "__main__":
    unittest.main()
