"""v37.16: coverage log judgement (tools/coverage_log.py)."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "coverage_log", Path(__file__).parent.parent / "tools/coverage_log.py")
cl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cl)


def cur(**kw):
    base = {"tests_ok": True, "tests": 615, "overall_pct": 69.0,
            "core_pct": 92.9, "gui_app_pct": 11.5, "diff": {},
            "ruff": {"undefined": 0, "unused_imports": 3}}
    base.update(kw)
    return base


class JudgeTest(unittest.TestCase):
    def test_ok_no_prev(self):
        self.assertEqual(cl.judge(cur(), None)[0], "OK")

    def test_regression_overall_drop(self):
        v, r = cl.judge(cur(), cur(overall_pct=70.0))
        self.assertEqual(v, "REGRESSION")

    def test_small_drop_ok_and_diff_recorded(self):
        c = cur()
        v, _ = cl.judge(c, cur(overall_pct=69.3))
        self.assertEqual(v, "OK")
        self.assertEqual(c["diff"]["overall_pct"], -0.3)

    def test_undefined_is_regression(self):
        v, _ = cl.judge(cur(ruff={"undefined": 1, "unused_imports": 0}), None)
        self.assertEqual(v, "REGRESSION")

    def test_tests_not_green(self):
        self.assertEqual(cl.judge(cur(tests_ok=False), None)[0],
                         "REGRESSION")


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
