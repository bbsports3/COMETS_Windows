import unittest

from comets.config.settings import AppSettings
from comets.core.models import ConnectionState
from comets.services.service_manager import ServiceManager


class ServiceTests(unittest.TestCase):
    def test_services_construct_without_hardware(self):
        services = ServiceManager(AppSettings())

        self.assertIsNotNone(services.telescope)
        self.assertIsNotNone(services.camera)
        self.assertIsNotNone(services.tracking)
        self.assertIsNotNone(services.mosaic)
        self.assertIsNotNone(services.recording)

    def test_telescope_rejects_missing_host(self):
        services = ServiceManager(AppSettings())

        self.assertFalse(services.telescope.connect(""))
        self.assertEqual(
            services.telescope.status().state,
            ConnectionState.ERROR,
        )


if __name__ == "__main__":
    unittest.main()