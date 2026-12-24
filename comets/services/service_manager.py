from comets.config.settings import AppSettings
from comets.services.telescope_service import TelescopeService
from comets.services.camera_service import CameraService
from comets.services.tracking_service import TrackingService
from comets.services.mosaic_service import MosaicService
from comets.services.recording_service import RecordingService

class ServiceManager:
    def __init__(self, settings: AppSettings):
        self.telescope = TelescopeService(settings)
        self.camera = CameraService()
        self.tracking = TrackingService()
        self.mosaic = MosaicService(self.telescope, settings)
        self.recording = RecordingService()
