import unittest

from comets.ui.pages.tracking_page import TrackingPage


class WideDigitalZoomTests(unittest.TestCase):
    def test_crop_preserves_center_and_scales_for_supported_zoom_levels(self):
        self.assertEqual(
            TrackingPage._wide_crop_rect(640, 480, 1),
            (0, 0, 640, 480),
        )
        self.assertEqual(
            TrackingPage._wide_crop_rect(640, 480, 2),
            (160, 120, 320, 240),
        )
        self.assertEqual(
            TrackingPage._wide_crop_rect(640, 480, 4),
            (240, 180, 160, 120),
        )

    def test_zoomed_preview_center_maps_to_original_frame_center(self):
        for zoom in (1, 2, 4):
            with self.subTest(zoom=zoom):
                self.assertEqual(
                    TrackingPage._display_to_source_position(
                        320, 240, 640, 480, 640, 480, zoom
                    ),
                    (320, 240),
                )

    def test_zoomed_preview_corners_map_to_crop_corners(self):
        self.assertEqual(
            TrackingPage._display_to_source_position(
                0, 0, 640, 480, 640, 480, 2
            ),
            (160, 120),
        )
        self.assertEqual(
            TrackingPage._display_to_source_position(
                639, 479, 640, 480, 640, 480, 2
            ),
            (479, 359),
        )

    def test_panned_zoom_maps_display_center_to_selected_source_center(self):
        self.assertEqual(
            TrackingPage._display_to_source_position(
                320, 240, 640, 480, 640, 480, 2, 250, 300
            ),
            (250, 300),
        )

    def test_panned_crop_stays_inside_source_frame_edges(self):
        self.assertEqual(
            TrackingPage._wide_crop_rect(640, 480, 4, 0, 0),
            (0, 0, 160, 120),
        )
        self.assertEqual(
            TrackingPage._wide_crop_rect(640, 480, 4, 640, 480),
            (480, 360, 160, 120),
        )

    def test_letterboxed_area_does_not_select_a_source_pixel(self):
        self.assertIsNone(
            TrackingPage._display_to_source_position(
                0, 200, 800, 400, 640, 480, 1
            )
        )

    def test_crop_handles_odd_frame_dimensions(self):
        x, y, width, height = TrackingPage._wide_crop_rect(641, 481, 2)
        self.assertEqual((width, height), (320, 240))
        self.assertGreaterEqual(x, 0)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(x + width, 641)
        self.assertLessEqual(y + height, 481)



class TargetRemovalButtonTests(unittest.TestCase):
    class FakeButton:
        def __init__(self):
            self.text = None

        def setText(self, text):
            self.text = text

    class FakeLabel:
        def __init__(self):
            self.text = None

        def setText(self, text):
            self.text = text

    class FakeSignal:
        def __init__(self):
            self.emitted = 0

        def emit(self):
            self.emitted += 1

    class FakeAutoCenter:
        def __init__(self):
            self.disabled = False

        def disable(self):
            self.disabled = True

    def test_remove_target_clears_overlay_and_resets_button(self):
        page = type("FakePage", (), {})()
        page._target_selected = True
        page._removing_target = False
        page._auto_search_paused = True
        page._tracking_result = object()
        page.auto_center = self.FakeAutoCenter()
        page.stop_tracking_requested = self.FakeSignal()
        page.select_button = self.FakeButton()
        page.tracking_status = self.FakeLabel()
        page._refresh_auto_button = lambda: None
        page._update_wide_display = lambda result: setattr(
            page, "displayed_result", result
        )

        TrackingPage._on_select_remove_target(page)

        self.assertFalse(page._target_selected)
        self.assertTrue(page._removing_target)
        self.assertFalse(page._auto_search_paused)
        self.assertTrue(page.auto_center.disabled)
        self.assertEqual(page.stop_tracking_requested.emitted, 1)
        self.assertIsNone(page._tracking_result)
        self.assertIsNone(page.displayed_result)
        self.assertEqual(page.select_button.text, "SELECT TARGET")
        self.assertEqual(page.tracking_status.text, "Target removed.")

    def test_button_prompts_for_selection_when_no_target_exists(self):
        page = type("FakePage", (), {})()
        page._target_selected = False
        page.prompted = False
        page._select_target_prompt = lambda: setattr(page, "prompted", True)

        TrackingPage._on_select_remove_target(page)

        self.assertTrue(page.prompted)


if __name__ == "__main__":
    unittest.main()
