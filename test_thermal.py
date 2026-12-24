import unittest
from unittest.mock import Mock, call, patch

import thermal


class ThermalReadTests(unittest.TestCase):
    @patch("thermal.sys.platform", "linux")
    def test_non_mac_never_loads_foundation(self):
        with patch("thermal._darwin_reader") as bind:
            self.assertEqual(thermal.read_state(), "unknown")
            bind.assert_not_called()

    @patch("thermal.sys.platform", "darwin")
    def test_reads_fresh_state_and_handles_unknown_codes(self):
        reader = Mock(side_effect=[0, 1, 2, 3, -1, 4])
        with patch("thermal._darwin_reader", return_value=reader):
            self.assertEqual([thermal.read_state() for _ in range(6)],
                             ["nominal", "fair", "serious", "critical", "unknown", "unknown"])

    @patch("thermal.sys.platform", "darwin")
    def test_missing_api_or_failed_sample(self):
        with patch("thermal._darwin_reader", side_effect=[OSError(), None, Mock(side_effect=OSError)]):
            self.assertEqual([thermal.read_state() for _ in range(3)], ["unknown"] * 3)


class ThermalWaitTests(unittest.TestCase):
    def setUp(self):
        self.emit = Mock()
        self.sleeps = []

    def wait(self, states, timeout=8, interval=3):
        return thermal.wait_until_cool(timeout, self.emit, sample=iter(states).__next__,
                                       clock=lambda: sum(self.sleeps), sleep=self.sleeps.append,
                                       interval=interval)

    def test_no_wait_or_events_if_cool_or_unavailable(self):
        for state in ("nominal", "fair", "unknown"):
            self.assertEqual(self.wait([state]), state)
        self.assertEqual(self.sleeps, [])
        self.emit.assert_not_called()

    def test_only_confirmed_recovery_resumes_work(self):
        self.assertEqual(self.wait(["serious", "unknown", "critical", "fair"], timeout=12), "fair")
        self.assertEqual(self.sleeps, [3, 3, 3])
        self.assertEqual(self.emit.call_args_list, [call("thermal_wait", state="serious"),
                                                    call("thermal_resume", state="fair")])

    def test_timeout_clips_last_sleep(self):
        with self.assertRaises(thermal.ThermalTimeout):
            self.wait(["critical", "critical", "serious", "serious"])
        self.assertEqual(self.sleeps, [3, 3, 2])
        self.assertEqual(self.emit.call_args_list, [call("thermal_wait", state="critical"),
                                                    call("thermal_timeout", state="serious")])

    def test_zero_budget_never_sleeps(self):
        with self.assertRaises(thermal.ThermalTimeout):
            self.wait(["serious"], timeout=0)
        self.assertEqual(self.sleeps, [])

    def test_bad_timing_arguments(self):
        for timeout, interval in ((-1, 3), (float("inf"), 3), (5, 0), (5, float("nan"))):
            with self.assertRaises(ValueError):
                self.wait(["serious"], timeout, interval)


if __name__ == "__main__":
    unittest.main()
