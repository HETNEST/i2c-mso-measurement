"""v37.17 (Maintainer screenshot): wide limit-editor popup,
Information rename, concrete SQ detail (spike none = n/a)."""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_PHASE1 = os.path.join(os.path.dirname(_PHASE2), "phase1")
for _p in (_PHASE2, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np  # noqa: E402

import i18n  # noqa: E402
import signal_quality as sq  # noqa: E402


def _wave(dt_ns=5.0, n=4000):
    t = np.arange(n) * dt_ns * 1e-9
    scl = np.where((np.arange(n) // 200) % 2, 3.3, 0.0)
    return t, scl, np.full(n, 3.3)


class OptionalDetail(unittest.TestCase):
    def test_spike_none_is_na_not_zero(self):
        t, scl, sda = _wave()
        rows = {r["item"]: r for r in sq.analyze(
            t, scl, sda, 0.99, 2.31)}
        spike = rows["spike_width_scl"]
        self.assertIsNone(spike["value"])
        self.assertEqual(spike["na_reason"], "none_detected")
        self.assertEqual(sq.format_value(spike), "n/a")
        self.assertIn("none detected", sq.detail_text(spike))

    def test_detail_peak_steady_position(self):
        t, scl, sda = _wave()
        scl = scl.copy(); scl[1000] = 3.9
        rows = {r["item"]: r for r in sq.analyze(
            t, scl, sda, 0.99, 2.31)}
        d = sq.detail_text(rows["overshoot_scl"])
        self.assertIn("peak 3.900 V", d)
        self.assertIn("steady 3.300 V", d)
        self.assertIn("at 5.000 us", d)

    def test_rename_bilingual(self):
        self.assertEqual(i18n.STRINGS["gui_app.sq_group"]["zh"],
                         "選測")
        self.assertEqual(i18n.STRINGS["gui_app.sq_group"]["en"],
                         "Optional")
        for key in ("gui_app.edit_limit_title",
                    "gui_app.edit_limit_hint", "gui_app.apply",
                    "gui_app.sq_detail_peak",
                    "html_report.sq_detail_none"):
            for lang in ("zh", "en"):
                self.assertTrue(i18n.STRINGS[key][lang])

    def test_gui_wide_editor_and_detail_column(self):
        src = open(os.path.join(_PHASE2, "gui_app.py"),
                   encoding="utf-8").read()
        self.assertIn("dialog.minsize(560", src)
        self.assertIn("font=(FONT, 16), width=40", src)
        self.assertIn('"limit": 300', src)
        self.assertIn("sq_detail_peak", src)
        self.assertNotIn("entry.place(x=x, y=y, width=w", src)


if __name__ == "__main__":
    unittest.main()


class RequirementOptionalNaming(unittest.TestCase):
    def test_group_names_bilingual(self):
        self.assertEqual(i18n.STRINGS["gui_app.req_group"],
                         {"zh": "必測需求", "en": "Requirement"})
        self.assertEqual(i18n.STRINGS["gui_app.sq_group"],
                         {"zh": "選測", "en": "Optional"})
        self.assertIn("Requirement",
                      i18n.STRINGS["html_report.req_heading"]["en"])
        self.assertIn("Optional",
                      i18n.STRINGS["html_report.sq_heading"]["en"])


class DiscoveryCache(unittest.TestCase):
    def test_forced_sweep_populates_and_ttl_hits(self):
        import discovery
        discovery.clear_discovery_cache()
        try:
            first = discovery.discover_instruments(
                resources=[], use_cache=False)
            self.assertEqual(first, [])
            # Cache hit: no enumeration/factory needed.
            hit = discovery.discover_instruments(
                resources=[], use_cache=True,
                rm_factory=lambda: (_ for _ in ()).throw(
                    AssertionError("probed on cache hit")))
            self.assertEqual(hit, [])
            # Expired entry is not served.
            for k, (ts, v) in list(
                    discovery._DISCOVERY_CACHE.items()):
                discovery._DISCOVERY_CACHE[k] = (
                    ts - discovery.CACHE_TTL_S - 1, v)
            again = discovery.discover_instruments(
                resources=[], use_cache=True)
            self.assertEqual(again, [])
        finally:
            discovery.clear_discovery_cache()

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
