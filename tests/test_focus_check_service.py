import unittest

from comets.services.focus_check_service import FocusCheckService


class FocusCheckDecisionTests(unittest.TestCase):
    def test_skips_full_autofocus_when_current_position_is_best(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 106.0, 94.0)
        )

    def test_requires_twelve_percent_improvement(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 111.0, 95.0)
        )
        self.assertTrue(
            FocusCheckService.should_refocus(100.0, 113.0, 95.0)
        )

    def test_requests_full_autofocus_when_near_improves_and_far_worsens(self):
        self.assertTrue(
            FocusCheckService.should_refocus(100.0, 125.0, 95.0)
        )

    def test_requests_full_autofocus_when_far_improves_and_near_worsens(self):
        self.assertTrue(
            FocusCheckService.should_refocus(100.0, 95.0, 125.0)
        )

    def test_rejects_improvement_when_both_directions_get_sharper(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 125.0, 122.0)
        )

    def test_rejects_improvement_when_opposite_direction_is_unchanged(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 125.0, 100.0)
        )

    def test_rejects_when_both_directions_get_softer(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 95.0, 90.0)
        )

    def test_rejects_improvement_below_twelve_percent_even_when_opposite_direction_worsens(self):
        self.assertFalse(
            FocusCheckService.should_refocus(100.0, 111.0, 95.0)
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
