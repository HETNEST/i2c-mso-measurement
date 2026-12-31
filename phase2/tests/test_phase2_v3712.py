"""v37.12 (Maintainer 2026-12-30): results-page clean layout batch 2
+ Overshoot/Undershoot/Spike Width non-required observations.
SQ values never enter judgement/counts; export default excludes
them. Headless: signal_quality math, margin %, sort/filter,
CSV/HTML inclusion, i18n keys, GUI source inventory."""
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_PHASE1 = os.path.join(os.path.dirname(_PHASE2), "phase1")
for _p in (_PHASE2, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np  # noqa: E402

import gui_model  # noqa: E402
import i18n  # noqa: E402
import signal_quality as sq  # noqa: E402


def _wave(dt_ns=5.0, n=4000):
    t = np.arange(n) * dt_ns * 1e-9
    scl = np.where((np.arange(n) // 200) % 2, 3.3, 0.0)
    sda = np.full(n, 3.3)
    return t, scl, sda


class SignalQuality(unittest.TestCase):
    def test_overshoot_undershoot_peak_minus_steady(self):
        t, scl, sda = _wave()
        scl = scl.copy()
        scl[1000] = 3.9      # overshoot peak on high plateau
        scl[300] = -0.4      # undershoot peak on low plateau
        rows = {r["item"]: r for r in sq.analyze(
            t, scl, sda, 0.99, 2.31)}
        self.assertAlmostEqual(
            rows["overshoot_scl"]["value"], 0.6, places=6)
        self.assertAlmostEqual(
            rows["undershoot_scl"]["value"], 0.4, places=6)
        self.assertAlmostEqual(
            rows["overshoot_sda"]["value"], 0.0, places=6)
        self.assertIsNotNone(rows["overshoot_scl"]["t_us"])

    def test_spike_width_narrow_pulse_only(self):
        t, scl, sda = _wave()
        sda = sda.copy()
        sda[2000:2006] = 0.0   # 30 ns dip on idle-high SDA
        rows = {r["item"]: r for r in sq.analyze(
            t, scl, sda, 0.99, 2.31)}
        spike = rows["spike_width_sda"]
        self.assertEqual(spike["n"], 1)
        self.assertAlmostEqual(spike["value"], 30.0, delta=6.0)
        # Normal SCL pulses (1 us) are never spikes.
        self.assertEqual(rows["spike_width_scl"]["n"], 0)
        self.assertIsNone(rows["spike_width_scl"]["value"])
        self.assertEqual(rows["spike_width_scl"]["na_reason"],
                         "none_detected")

    def test_spike_dt_too_coarse_is_na(self):
        t, scl, sda = _wave(dt_ns=1000.0, n=200)
        rows = {r["item"]: r for r in sq.analyze(
            t, scl, sda, 0.8, 1.35)}
        self.assertIsNone(rows["spike_width_scl"]["value"])
        self.assertEqual(rows["spike_width_scl"]["na_reason"],
                         "dt_too_coarse")

    def test_no_steady_level_is_na(self):
        t, scl, sda = _wave()
        rows = {r["item"]: r for r in sq.analyze(
            t, np.full_like(scl, 0.5), sda, 0.8, 1.35)}
        self.assertIsNone(rows["overshoot_scl"]["value"])


class MarginAndLayoutHelpers(unittest.TestCase):
    def test_margin_percent_nearer_limit(self):
        row = {"margin_raw": 30.0, "value_raw": 330.0,
               "min_raw": 300.0, "max_raw": None}
        self.assertAlmostEqual(
            gui_model.margin_percent(row), 10.0)
        row = {"margin_raw": -20.0, "value_raw": 1020.0,
               "min_raw": None, "max_raw": 1000.0}
        self.assertAlmostEqual(
            gui_model.margin_percent(row), -2.0)
        self.assertIsNone(gui_model.margin_percent(
            {"margin_raw": None, "value_raw": 1.0,
             "min_raw": 0.0, "max_raw": None}))

    def test_limit_text_combined(self):
        row = {"min": "0.600", "max": "—", "min_raw": 0.6,
               "max_raw": None, "unit": "us"}
        self.assertEqual(gui_model.limit_text(row),
                         "≥ 0.600 µs")

    def test_fail_first_and_filter(self):
        rows = [{"item": "a", "pass": True},
                {"item": "b", "pass": None},
                {"item": "c", "pass": False},
                {"item": "d", "pass": False}]
        got = [r["item"] for r in gui_model.sort_result_rows(rows)]
        self.assertEqual(got, ["c", "d", "a", "b"])
        got = [r["item"] for r in
               gui_model.filter_result_rows(rows, True)]
        self.assertEqual(got, ["c", "d"])
        # Counts cover core rows only, unaffected by SQ.
        self.assertEqual(gui_model.counts(rows), (1, 2, 1))


class ExportInclusion(unittest.TestCase):
    def _core(self):
        import i2c_phase1 as p1
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        results = {}
        for item in p1.item_order():
            results[item] = {"value": 1.0, "margin": 0.5,
                             "pass": True, "worst": None}
        return p1, items, results

    def test_csv_default_excludes_sq_ticked_includes(self):
        import spec_profiles
        p1, items, results = self._core()
        t, scl, sda = _wave()
        rows = sq.analyze(t, scl, sda, 1.5, 3.5)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.csv")
            spec_profiles.write_result_csv(
                path, results, items, "Fm", "x")
            text = open(path, encoding="utf-8").read()
            self.assertNotIn("overshoot_scl", text)
            self.assertEqual(len(text.strip().splitlines()),
                             1 + len(p1.item_order()))
            included = list(p1.item_order()) + ["overshoot_scl"]
            spec_profiles.write_result_csv(
                path, results, items, "Fm", "x",
                included=included,
                signal_quality=[r for r in rows
                                if r["item"] == "overshoot_scl"])
            text = open(path, encoding="utf-8").read()
            self.assertIn("overshoot_scl", text)
            self.assertIn("optional", text)
            self.assertNotIn(",Fail", text)

    def test_html_sq_section_bilingual_counts_unchanged(self):
        import html_report
        p1, items, results = self._core()
        t, scl, sda = _wave()
        rows = sq.analyze(t, scl, sda, 1.5, 3.5)
        for lang, needle in (("zh", "選測"),
                             ("en", "Optional")):
            i18n.set_language(lang)
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "r.html")
                html_report.generate_html_report(
                    path, "x", results, {}, items, "Fm", 5.0,
                    {}, {}, [], [], [], signal_quality=rows)
                text = open(path, encoding="utf-8").read()
            self.assertIn(needle, text)
            self.assertIn("Overshoot (SCL)", text)
        i18n.set_language("zh")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "r.html")
            html_report.generate_html_report(
                path, "x", results, {}, items, "Fm", 5.0,
                {}, {}, [], [], [])
            text = open(path, encoding="utf-8").read()
        self.assertNotIn("Overshoot (SCL)", text)


class Inventory(unittest.TestCase):
    def test_gui_source_has_batch2_controls(self):
        src = open(os.path.join(_PHASE2, "gui_app.py"),
                   encoding="utf-8").read()
        for needle in ("locate_fail", "remeasure",
                       "export_menu", "fail_filter_var",
                       "margin_pct", "sq_group",
                       "signal_quality"):
            self.assertIn(needle, src)

    def test_i18n_keys_bilingual(self):
        for key in ("gui_app.locate_fail", "gui_app.remeasure",
                    "gui_app.export_menu", "gui_app.sq_note",
                    "html_report.sq_note"):
            for lang in ("zh", "en"):
                self.assertTrue(i18n.STRINGS[key][lang])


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
