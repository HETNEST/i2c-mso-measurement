"""v37.9 (Claude review batch, Maintainer 2026-12-30):
P0 boundary float tolerance, P2 µs display unit, fixture
presence for standalone package verification."""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import platform_core  # noqa: E402
import gui_model  # noqa: E402
import html_report  # noqa: E402


class TestBoundaryTolerance(unittest.TestCase):
    def test_exact_limits_pass(self):
        self.assertTrue(platform_core.judge(0.6, 0.6, None)[0])
        self.assertTrue(platform_core.judge(400.0, None, 400.0)[0])
        self.assertTrue(platform_core.judge(0.0, 0.0, None)[0])

    def test_float_roundoff_at_limit_passes(self):
        # The Claude P0 case: 0.5999999999999874 vs limit 0.6.
        passed, margin = platform_core.judge(
            0.5999999999999874, 0.6, None)
        self.assertTrue(passed)
        self.assertLess(margin, 0)
        # Upper side, kHz magnitude.
        self.assertTrue(platform_core.judge(
            400.0000000001, None, 400.0)[0])
        # ns magnitude.
        self.assertTrue(platform_core.judge(
            249.9999999, 250.0, None)[0])
        # Zero limit floor.
        self.assertTrue(platform_core.judge(-1e-13, 0.0, None)[0])

    def test_outside_tolerance_still_fails(self):
        # 1e-6 relative below the limit: a real violation.
        self.assertFalse(platform_core.judge(
            0.6 * (1 - 1e-6), 0.6, None)[0])
        self.assertFalse(platform_core.judge(
            400.0 * (1 + 1e-6), None, 400.0)[0])
        self.assertFalse(platform_core.judge(
            250.0 * (1 - 1e-6), 250.0, None)[0])
        self.assertFalse(platform_core.judge(-0.001, 0.0, None)[0])

    def test_put_result_path_consistent(self):
        results, worst = {}, {}
        rec = platform_core.put_result(
            results, worst, "tSU;STO",
            [{"value": 0.5999999999999874, "t0_us": 0.0,
              "t1_us": 0.6, "line": "SDA"}],
            lo_lim=0.6, hi_lim=None)
        self.assertTrue(rec["pass"])

    def test_fail_reason_none_within_tolerance(self):
        self.assertIsNone(html_report._fail_reason(
            0.5999999999999874, 0.6, None, "us"))
        self.assertIsNotNone(html_report._fail_reason(
            0.59, 0.6, None, "us"))


class TestDisplayUnit(unittest.TestCase):
    def test_us_becomes_micro(self):
        self.assertEqual(gui_model.display_unit("us"), "µs")
        self.assertEqual(gui_model.display_unit("ns"), "ns")
        self.assertEqual(html_report._disp_unit("us"), "µs")

    def test_fail_reason_uses_micro(self):
        text = html_report._fail_reason(0.59, 0.6, None, "us")
        self.assertIn("µs", text)
        self.assertNotIn(" us", text)


class TestFixturesShipped(unittest.TestCase):
    def test_fixture_files_exist(self):
        fix = os.path.join(_HERE, "fixtures")
        # Waveforms ship once, at files/ (test paths); the
        # fixtures/ copy exists in the dev tree only.
        for rel, alt in (
                # i2c_ALL.csv not in public copy (size); see guard.
                # Tek000_ALL.csv (14 MB) is not in the public copy;
                # tests needing it skip when absent.
                ("event_table_TEK000.csv",
                 "files/event_table_TEK000.csv"),
                ("golden/real_result.csv",
                 "phase1/output/real_result.csv"),
                ("golden/tek000/tek000_result.csv",
                 "phase1/output/tek000/tek000_result.csv"),
                ("golden/tek001/tek001_measurements.json",
                 "phase1/output/tek001/tek001_measurements.json"),
                ("README.md", None)):
            ok = os.path.isfile(os.path.join(fix, rel)) or (
                alt and os.path.isfile(os.path.join(_GOAL, alt)))
            self.assertTrue(ok, rel)

    def test_requirements_present(self):
        path = os.path.join(_GOAL, "requirements.txt")
        self.assertTrue(os.path.isfile(path))
        text = open(path, encoding="utf-8").read()
        for pkg in ("numpy", "matplotlib", "pandas", "pyvisa",
                    "tm-data-types"):
            self.assertIn(pkg, text)


if __name__ == "__main__":
    unittest.main()

# --- Public-copy fixture guard (appended for GitHub snapshot) ---
# Large golden waveforms (i2c_ALL.csv/Tek000_ALL.csv) are not in the
# public copy; tests needing them skip instead of erroring.
def _public_fixture_guard():
    import unittest as _ut
    def wrap(fn):
        def inner(*a, **k):
            try:
                return fn(*a, **k)
            except FileNotFoundError as e:
                if any(s in str(e) for s in ("example_waveforms",
                        "event_table", "phase1/output", "output/real",
                        "output/tek")):
                    raise _ut.SkipTest("golden fixture not in public copy")
                raise
        return inner
    for _obj in list(globals().values()):
        if isinstance(_obj, type) and issubclass(_obj, _ut.TestCase):
            for _name in list(vars(_obj)):
                if _name.startswith("test_") or _name in ("setUp", "setUpClass"):
                    _fn = vars(_obj)[_name]
                    if isinstance(_fn, classmethod):
                        setattr(_obj, _name, classmethod(wrap(_fn.__func__)))
                    elif callable(_fn):
                        setattr(_obj, _name, wrap(_fn))
_public_fixture_guard()
