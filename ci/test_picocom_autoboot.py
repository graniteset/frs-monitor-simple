import unittest

from ci.picocom_autoboot import AutobootKeyer


class AutobootKeyerTests(unittest.TestCase):
    def test_split_countdown_marker_starts_keying(self):
        keyer = AutobootKeyer(interval=0.1, burst_seconds=2.0)
        self.assertEqual(keyer.feed(b"Hit any key to stop auto", 10.0), [])
        events = keyer.feed(b"boot: 3", 10.1)
        self.assertIn("U-Boot countdown detected", events[0])
        self.assertTrue(keyer.due(10.1))
        self.assertFalse(keyer.due(10.15))
        self.assertTrue(keyer.due(10.21))

    def test_prompt_stops_keying(self):
        keyer = AutobootKeyer()
        keyer.feed(keyer.COUNTDOWN, 1.0)
        events = keyer.feed(b"\r\npluto> ", 1.1)
        self.assertIn("U-Boot prompt detected", events[0])
        self.assertFalse(keyer.active)

    def test_kernel_start_stops_keying(self):
        keyer = AutobootKeyer()
        keyer.feed(keyer.COUNTDOWN, 1.0)
        events = keyer.feed(b"\r\nStarting kernel ...", 1.1)
        self.assertIn("boot started", events[0])
        self.assertFalse(keyer.active)

    def test_auto_toggle_disables_keying(self):
        keyer = AutobootKeyer()
        self.assertIn("disabled", keyer.toggle())
        self.assertEqual(keyer.feed(keyer.COUNTDOWN, 1.0), [])
        self.assertFalse(keyer.active)

    def test_keying_window_expires(self):
        keyer = AutobootKeyer(burst_seconds=1.0)
        keyer.feed(keyer.COUNTDOWN, 1.0)
        events = keyer.feed(b"still waiting", 2.0)
        self.assertIn("expired", events[0])
        self.assertFalse(keyer.active)


if __name__ == "__main__":
    unittest.main()
