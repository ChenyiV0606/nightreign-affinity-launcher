"""Run with python -I -B test_launcher.py. No Steam or game access required."""
import ctypes as ct
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("launcher", Path(__file__).with_name("launcher.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class LogicTests(unittest.TestCase):
    def setUp(self):
        self.value = 0xFFFF
        self.writes = []

    def write(self, value):
        self.writes.append(value)
        self.value = value

    def temporary(self):
        return app.temporary_mask(lambda: self.value, self.write, 0xFFFF, 0xFFFB)

    def test_only_cpu_two_excluded(self):
        for count in (8, 12, 16, 20, 24, 32, 48, 64):
            full = (1 << count) - 1
            self.assertEqual(app.planned_mask(full, full, 1) ^ full, 4)

    def test_unsupported_or_preconfigured(self):
        for args in [(255, 65535, 1), (15, 15, 1), (65535, 65535, 2),
                     (0xFFFB, 0xFFFB, 1), (0, 0, 1)]:
            with self.assertRaises(app.Stop):
                app.planned_mask(*args)

    def test_normal_restore(self):
        with self.temporary():
            self.assertEqual(self.value, 0xFFFB)
        self.assertEqual(self.writes, [0xFFFB, 0xFFFF])

    def test_launch_failure_or_interrupt(self):
        for error in (OSError, KeyboardInterrupt):
            with self.assertRaises(error), self.temporary():
                raise error()
            self.assertEqual(self.value, 0xFFFF)

    def test_timeout(self):
        with self.assertRaisesRegex(app.Stop, "timed out"), self.temporary():
            app.wait_for_game(lambda: self.value, 0xFFFB, timeout=0)
        self.assertEqual(self.value, 0xFFFF)

    def test_concurrent_change(self):
        with self.assertRaisesRegex(app.Stop, "externally"), self.temporary():
            self.value = 0x00FF
        self.assertEqual(self.value, 0x00FF)

    def test_preflight_race(self):
        self.value = 0x0FFF
        with self.assertRaises(app.Stop), self.temporary():
            self.fail()
        self.assertFalse(self.writes)

    def test_existing_game(self):
        with patch.object(app, "process_id", return_value=1), \
                patch.object(app, "steam_path", return_value=Path("steam.exe")), \
                patch.object(app, "steam_handle") as handle:
            with self.assertRaisesRegex(app.Stop, "already running"):
                app.run(False)
            handle.assert_not_called()

    def test_game_detected(self):
        with patch.object(app, "process_id", return_value=100):
            self.assertEqual(app.wait_for_game(lambda: self.value, self.value), 100)

    def test_watchdog_does_not_rewrite_restored_value(self):
        app.restore(lambda: self.value, self.write, 0xFFFF, 0xFFFB)
        self.assertFalse(self.writes)


@unittest.skipUnless(sys.platform == "win32" and ct.sizeof(ct.c_void_p) == 8, "Windows x64")
class IsolatedWindowsTest(unittest.TestCase):
    def test_inheritance_and_thread_request(self):
        # Only a fresh Python subprocess and its own child change affinity.
        probe = """
import ctypes as c, subprocess, sys
k = c.WinDLL('kernel32', use_last_error=True)
p, m, ref = c.c_void_p, c.c_size_t, c.byref
def read():
    a,b = m(),m()
    assert k.GetProcessAffinityMask(p(-1),ref(a),ref(b))
    return a.value,b.value
current,system = read()
if current != system or system & 14 != 14 or system.bit_count() < 8:
    sys.exit(77)
limited = current & ~4
assert k.SetProcessAffinityMask(p(-1),m(limited))
assert read()[0] == limited
assert not k.SetThreadAffinityMask(p(-2),m(14)) and c.get_last_error() == 87
child = "import ctypes as c; a,b=c.c_size_t(),c.c_size_t(); assert c.windll.kernel32.GetProcessAffinityMask(c.c_void_p(-1),c.byref(a),c.byref(b)); print(a.value)"
assert int(subprocess.check_output([sys.executable,'-I','-B','-c',child])) == limited
"""
        code = subprocess.call([sys.executable, "-I", "-B", "-c", probe])
        if code == 77:
            self.skipTest("This machine has a restricted or unsupported CPU mask.")
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
