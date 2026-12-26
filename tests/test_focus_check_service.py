import unittest

from comets.services.focus_check_service import FocusCheckService


class FocusCheckDecisionTests(unittest.TestCase):
    def test_skips_full_autofocus_when_current_position_is_best(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 106.0, 94.0)
        )

    def test_requires_twenty_percent_improvement(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 119.0, 95.0)
        )
        self.assertTrue(
            FocusCheckService.should_refocus(100.0, 121.0, 95.0)
        )

    def test_requests_full_autofocus_when_near_position_is_clearly_sharper(self):
        self.assertTrue(
            FocusCheckService.should_refocus(100.0, 125.0, 100.0)
        )

    def test_requests_full_autofocus_when_far_position_is_clearly_sharper(self):
        self.assertTrue(
            FocusCheckService.should_refocus(100.0, 95.0, 125.0)
        )

    def test_rejects_similar_improvement_on_both_sides(self):
        # A broad score increase on both sides is less convincing evidence
        # of a focus shift and may reflect scene or illumination variation.
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 125.0, 122.0)
        )

    def test_rejects_small_directional_difference(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 125.0, 118.0)
        )

    def test_ignores_neighbor_samples_without_enough_detail(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 0.01, 0.02)
        )

    def test_does_not_claim_focus_change_when_baseline_has_no_detail(self):
        self.assertFalse(
            FocusCheckService.should_refocus(0.01, 100.0, 120.0)
        )


if __name__ == "__main__":
    unittest.main()
