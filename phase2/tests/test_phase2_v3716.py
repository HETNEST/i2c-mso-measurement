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
