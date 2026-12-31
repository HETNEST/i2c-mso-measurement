#!/usr/bin/env python3
"""v37 tests (2026-12-27): SMBus introduction.

Maintainer ruling: introduce SMBus (Specification 3.3.1) beside I2C.
Fixed thresholds VIL 0.8 V / VIH 1.35 V (legacy VIH 2.1 V as a
setting), speed classes 100k/400k/1M, fSMB 10 kHz floor with
idle excluded, stretch/timeout judgement (tLOW:TEXT 25 ms,
tLOW:CEXT 10 ms, tTIMEOUT 25 ms single low) that must NOT
inherit the I2C stretch exclusion.  (v37.15: combined
over-limit without a declared attribution premise is
INDETERMINATE/unattributed, a single low over 25 ms is a
bus TIMEOUT_EVENT -- the former combined-Fail expectations
below were updated to the graded verdicts.)
tVD;DAT/tVD;ACK do not exist for SMBus; tHIGH,max 50 us is
judged; 50/100 ms long capture windows for timeout. Capture
and decode borrow the I2C bus trigger/decode (no SRSMBUS
licence dependency). HTML report states protocol + limits
source (SMBus Specification 3.3.1 Table 2), bilingual, verdict
cells plain Pass/Fail. I2C behaviour and golden values are
unchanged (covered by the existing suite + golden harness).
"""
import os
import re
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import gui_model  # noqa: E402
import html_report  # noqa: E402
import i18n  # noqa: E402
import registry_loader  # noqa: E402
from smbus_pack import SMBusProtocolPack  # noqa: E402

CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\uff00-\uffef\u3000-\u303f]")
PACK = SMBusProtocolPack()
ORDER = PACK.item_order()


def measure(params=None, mode="400k", vih_v=None):
    p = {"dt_us": 0.05}
    p.update(params or {})
    t, scl, sda = PACK.synth_waveform(p)
    items = PACK.load_items(5.0, mode)
    results, detail = PACK.measure(t, scl, sda, 5.0, items,
                                   vih_v=vih_v)
    return results, detail, items, (t, scl, sda)


def measure_truncated(cut_ms):
    """Complete message, then a second message whose ACK low
    is stretched; the capture is cut cut_ms into that low.
    The truncated segment is incomplete: over the CEXT limit
    at +20 ms, under every limit at +9 ms, over all limits
    at +30 ms."""
    import numpy as np
    p = {"dt_us": 0.05,
         "messages": [[[(0xA0, True), (0x17, True)]],
                      [[(0xA0, True), (0x18, True)]]],
         "stretch": {"message": 1, "byte": 0, "bit": 8,
                     "extra_us": 40000}}
    t, scl, sda = PACK.synth_waveform(p)
    low = scl < 0.8
    edges = np.diff(low.astype(int))
    starts = np.where(edges == 1)[0]
    ends = np.where(edges == -1)[0]
    _len, s0 = max((e - s, s) for s, e in zip(starts, ends))
    keep = t <= t[s0] + cut_ms * 1e-3
    items = PACK.load_items(5.0, "400k")
    results, detail = PACK.measure(
        t[keep], scl[keep], sda[keep], 5.0, items)
    return results, detail, items, (t[keep], scl[keep],
                                    sda[keep])


class RegistryTest(unittest.TestCase):
    def test_fourteen_items_no_tvd(self):
        self.assertEqual(len(ORDER), 14)
        self.assertNotIn("tVD;DAT", ORDER)
        self.assertNotIn("tVD;ACK", ORDER)
        for item in ("fSMB", "tLOW:TEXT", "tLOW:CEXT",
                     "tTIMEOUT"):
            self.assertIn(item, ORDER)

    def test_fixed_thresholds(self):
        reg = PACK.registry()
        lo, hi, mid = registry_loader.evaluate_thresholds(
            reg, 5.0, "SCL")
        self.assertEqual((lo, hi), (0.8, 1.35))
        self.assertAlmostEqual(mid, 1.075)
        # VDD does not move fixed thresholds.
        lo2, hi2, _ = registry_loader.evaluate_thresholds(
            reg, 1.8, "SDA")
        self.assertEqual((lo2, hi2), (0.8, 1.35))

    def test_table2_limits(self):
        items = {m: PACK.load_items(5.0, m)
                 for m in ("100k", "400k", "1M")}
        self.assertEqual(
            (items["100k"]["fSMB"]["min"],
             items["100k"]["fSMB"]["max"]), (10, 100))
        self.assertEqual(items["400k"]["fSMB"]["max"], 400)
        self.assertEqual(items["1M"]["fSMB"]["max"], 1000)
        for m in items:
            self.assertEqual(items[m]["fSMB"]["min"], 10)
            self.assertEqual(items[m]["tHIGH"]["max"], 50)
            self.assertEqual(items[m]["tLOW:TEXT"]["max"], 25)
            self.assertEqual(items[m]["tLOW:CEXT"]["max"], 10)
            self.assertEqual(items[m]["tTIMEOUT"]["max"], 25)
            self.assertEqual(items[m]["tHD;DAT"]["min"], 0)
            self.assertIsNone(items[m]["tr"]["min"])
            self.assertIsNone(items[m]["tf"]["min"])
        self.assertEqual(items["100k"]["tr"]["max"], 1000)
        self.assertEqual(items["400k"]["tr"]["max"], 300)
        self.assertEqual(items["1M"]["tr"]["max"], 120)
        self.assertEqual(items["100k"]["tf"]["max"], 300)
        self.assertEqual(items["1M"]["tf"]["max"], 120)
        self.assertEqual(items["400k"]["tLOW"]["min"], 1.3)
        self.assertEqual(items["100k"]["tSU;DAT"]["min"], 250)

    def test_long_window_presets_declared(self):
        reg = PACK.registry()
        windows = [p["window_us"]
                   for p in reg["acquisition_presets"]]
        self.assertIn(50000, windows)
        self.assertIn(100000, windows)

    def test_excluded_items_tpor_tspike_declared(self):
        # Table 2 items not measured are declared with
        # reasons, never silently absent.
        reg = PACK.registry()
        excluded = {e["id"]: e.get("reason", "")
                    for e in reg["standard"]["excluded_items"]}
        self.assertIn("tPOR", excluded)
        self.assertIn("tSPIKE", excluded)
        self.assertIn("0-50 ns", excluded["tSPIKE"])
        self.assertIn("noise-suppression",
                      excluded["tSPIKE"])
        self.assertNotIn("tSPIKE", ORDER)
        self.assertNotIn("tPOR", ORDER)

    def test_no_stretch_exclusion_inheritance(self):
        # Every item declares its own pool policy; the SMBus
        # stretch items must not reference the I2C exclusion.
        reg = PACK.registry()
        for entry in reg["items"]:
            policy = str(entry.get("pool_policy") or "")
            self.assertNotIn("suspected_stretch", policy,
                             entry["id"])


class SynthJudgementTest(unittest.TestCase):
    def test_nominal_400k_passes(self):
        results, _d, _i, _w = measure()
        for item in ORDER:
            if results[item]["value"] is not None:
                self.assertTrue(results[item]["pass"],
                                (item, results[item]["value"]))
        self.assertGreater(results["fSMB"]["value"], 300)
        self.assertLess(results["fSMB"]["value"], 400)

    def test_stretch_12ms_cext_indeterminate_text_pass(self):
        # v37.15: 12 ms in one byte may be a legal target
        # stretch; unattributed, so CEXT is Indeterminate,
        # not the former combined Fail.
        results, _d, _i, _w = measure(
            {"stretch": {"message": 0, "byte": 0, "bit": 8,
                         "extra_us": 12000}})
        self.assertEqual(results["tLOW:CEXT"]["verdict"],
                         "INDETERMINATE")
        self.assertIsNone(results["tLOW:CEXT"]["pass"])
        self.assertAlmostEqual(
            results["tLOW:CEXT"]["value"], 12.0, delta=0.1)
        self.assertTrue(results["tLOW:TEXT"]["pass"])
        self.assertTrue(results["tTIMEOUT"]["pass"])
        # The stretched cycle is a non-periodic extension
        # (Table 2 Note 1): fSMB stays at the nominal rate,
        # it is NOT judged by the I2C stretch exclusion.
        self.assertTrue(results["fSMB"]["pass"])
        self.assertGreater(results["fSMB"]["value"], 300)

    def test_stretch_30ms_indeterminate_and_timeout(self):
        # v37.15: TEXT/CEXT unattributed Indeterminate; the
        # single 30 ms low is a bus TIMEOUT_EVENT (pass flag
        # False, overall FAIL, no device blamed).
        results, _d, _i, _w = measure(
            {"stretch": {"message": 0, "byte": 0, "bit": 8,
                         "extra_us": 30000}})
        for item in ("tLOW:TEXT", "tLOW:CEXT"):
            self.assertEqual(results[item]["verdict"],
                             "INDETERMINATE", item)
            self.assertIsNone(results[item]["pass"], item)
            self.assertAlmostEqual(results[item]["value"], 30.0,
                                   delta=0.2)
        self.assertEqual(results["tTIMEOUT"]["verdict"],
                         "TIMEOUT_EVENT")
        self.assertFalse(results["tTIMEOUT"]["pass"])
        self.assertAlmostEqual(results["tTIMEOUT"]["value"],
                               30.0, delta=0.2)

    def test_complete_plus_truncated_20ms_na_not_pass(self):
        # Complete message passes; truncated +20 ms segment
        # is under TEXT/tTIMEOUT limits but already over
        # CEXT. TEXT/tTIMEOUT must downgrade to n/a with a
        # long-window prompt, CEXT is proven over-limit
        # Indeterminate (v37.15, unattributed), and the
        # capture must not read as all-Pass.
        results, _d, _i, _w = measure_truncated(20)
        for item in ("tLOW:TEXT", "tTIMEOUT"):
            self.assertIsNone(results[item]["pass"], item)
            self.assertIsNone(results[item]["value"], item)
            self.assertIn("長視窗",
                          results[item]["status_reason"], item)
            self.assertEqual(results[item]["excluded_count"], 1,
                             item)
        self.assertEqual(results["tLOW:CEXT"]["verdict"],
                         "INDETERMINATE")
        self.assertIsNone(results["tLOW:CEXT"]["pass"])
        self.assertAlmostEqual(
            results["tLOW:CEXT"]["value"], 20.0, delta=0.1)
        self.assertFalse(all(results[i]["pass"] is True
                             for i in ORDER))

    def test_complete_plus_truncated_9ms_all_na(self):
        # Truncated +9 ms is under every stretch/timeout
        # limit: all three items n/a (not Pass on the
        # complete message alone), overall not all-Pass.
        results, _d, _i, _w = measure_truncated(9)
        for item in ("tLOW:TEXT", "tLOW:CEXT", "tTIMEOUT"):
            self.assertIsNone(results[item]["pass"], item)
            self.assertIsNone(results[item]["value"], item)
            self.assertIn("長視窗",
                          results[item]["status_reason"], item)
        self.assertFalse(all(results[i]["pass"] is True
                             for i in ORDER))

    def test_truncated_over_limit_stays_graded(self):
        # Truncated +30 ms already exceeds every limit:
        # proven over-limit stands (v37.15 graded verdicts),
        # no downgrade to n/a.
        results, _d, _i, _w = measure_truncated(30)
        for item in ("tLOW:TEXT", "tLOW:CEXT"):
            self.assertEqual(results[item]["verdict"],
                             "INDETERMINATE", item)
            self.assertAlmostEqual(results[item]["value"],
                                   30.0, delta=0.2)
        self.assertEqual(results["tTIMEOUT"]["verdict"],
                         "TIMEOUT_EVENT")
        self.assertFalse(results["tTIMEOUT"]["pass"])

    def test_slow_periodic_clock_fsmb_fail(self):
        results, _d, _i, _w = measure(
            {"t_low_us": 100.0, "t_high_us": 100.0,
             "dt_us": 0.5})
        self.assertFalse(results["fSMB"]["pass"])
        self.assertLess(results["fSMB"]["value"], 10)

    def test_idle_is_not_a_violation(self):
        results, _d, _i, _w = measure(
            {"idle_us": 60000,
             "messages": [[[(0xA0, True), (0x17, True)]],
                          [[(0xA0, True), (0x18, True)]]]})
        self.assertTrue(results["fSMB"]["pass"])
        self.assertTrue(results["tBUF"]["pass"])
        self.assertTrue(results["tLOW:TEXT"]["pass"])
        self.assertTrue(results["tTIMEOUT"]["pass"])

    def test_thigh_max_fail(self):
        results, _d, _i, _w = measure(
            {"stretch_high": {"message": 0, "byte": 0, "bit": 3,
                              "extra_us": 60}})
        self.assertFalse(results["tHIGH"]["pass"])
        self.assertGreater(results["tHIGH"]["value"], 50)

    def test_legacy_vih_selection(self):
        # Plateau 1.8 V: current VIH 1.35 measures fine,
        # legacy VIH 2.1 is never reached -> n/a, not Pass.
        cur, _d, _i, _w = measure({"v_high": 1.8})
        self.assertTrue(cur["fSMB"]["pass"])
        leg, _d, _i, _w = measure({"v_high": 1.8}, vih_v=2.1)
        self.assertIsNone(leg["fSMB"]["value"])
        self.assertIsNone(leg["fSMB"]["pass"])
        # Plateau 2.6 V with legacy VIH measures and passes.
        leg2, detail, _i, _w = measure({"v_high": 2.6},
                                       vih_v=2.1)
        self.assertTrue(leg2["fSMB"]["pass"])
        self.assertEqual(detail["thresholds_v"]["vih"], 2.1)
        self.assertEqual(detail["thresholds_v"]["vil"], 0.8)

    def test_tr_tf_note7_interval(self):
        # Edge ramp 0.2->3.3 V over 0.05 us: Note 7 interval
        # 0.65->1.50 V is 0.85/3.1 of the ramp ~= 13.7 ns.
        results, _d, _i, _w = measure({"dt_us": 0.01})
        self.assertAlmostEqual(results["tr"]["value"], 13.7,
                               delta=3.0)
        self.assertAlmostEqual(results["tf"]["value"], 13.7,
                               delta=3.0)


class SettingsTest(unittest.TestCase):
    def _settings(self):
        s = gui_model.MeasurementSettings()
        s.protocol = "smbus"
        s.source = "offline"
        s.file_path = os.path.abspath(__file__)
        return s

    def test_smbus_validate_and_summary(self):
        s = self._settings()
        self.assertEqual(s.validate(), [])
        self.assertEqual(s.measure_mode, "400k")
        self.assertEqual((s.vil, s.vih), (0.8, 1.35))
        self.assertIn("SMBus", " ".join(s.summary_lines()))
        s.window_us = 50000
        self.assertEqual(s.validate(), [])
        s.smbus_vih = "legacy"
        self.assertEqual(s.vih, 2.1)
        self.assertEqual(s.vih_v, 2.1)

    def test_i2c_rejects_long_window(self):
        s = gui_model.MeasurementSettings()
        s.source = "offline"
        s.file_path = os.path.abspath(__file__)
        s.window_us = 50000
        self.assertTrue(s.validate())

    def test_capture_window_targets_long(self):
        from acquisition import capture_window_targets
        t50 = capture_window_targets(50000)
        self.assertAlmostEqual(t50["timebase_s_per_div"], 5e-3)
        t100 = capture_window_targets(100000)
        self.assertAlmostEqual(t100["timebase_s_per_div"], 10e-3)
        self.assertEqual(capture_window_targets(400)
                         ["record_length"], 625000)

    def test_result_rows_smbus(self):
        results, _d, items, _w = measure()
        rows = gui_model.result_rows(
            results, items, "400k", order=ORDER,
            registry=PACK.registry())
        self.assertEqual([r["label"] for r in rows], ORDER)
        for row in rows:
            self.assertIn(row["pass_text"],
                          ("Pass", "Fail", "Indeterminate",
                           "Timeout event", "n/a"))


class HtmlReportTest(unittest.TestCase):
    def _render(self, lang):
        i18n.set_language(lang)
        results, detail, items, _w = measure(
            {"stretch": {"message": 0, "byte": 0, "bit": 8,
                         "extra_us": 12000}})
        meta = {"source": "OFFLINE TEST DOUBLE",
                "protocol": "smbus", "mode": "400k"}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "r.html")
            html_report.generate_html_report(
                path, "smbus_sample", results, detail, items,
                "400k", 5.0, meta, {}, [], [], {},
                protocol="smbus", registry=PACK.registry(),
                vih_v=1.35)
            with open(path, encoding="utf-8") as f:
                return f.read()

    def tearDown(self):
        i18n.set_language("zh")

    def test_html_zh_states_protocol_and_source(self):
        text = self._render("zh")
        self.assertIn("SMBus", text)
        self.assertIn("3.3.1", text)
        self.assertIn("tLOW:CEXT", text)
        # v37.15: 12 ms unattributed -> Indeterminate banner.
        self.assertIn("INDETERMINATE", text)
        self.assertIn("Indeterminate", text)
        self.assertIn("14", text)
        self.assertNotIn("UM10204", text)
        self.assertNotIn("tVD;DAT", text)
        # Appendix explicitly discloses unmeasured Table 2
        # items with reasons.
        self.assertIn("tPOR", text)
        self.assertIn("tSPIKE", text)
        self.assertIn("雜訊抑制", text)

    def test_html_en_no_cjk(self):
        text = self._render("en")
        self.assertIn("SMBus Specification 3.3.1", text)
        self.assertIn("tSPIKE", text)
        self.assertIn("noise-suppression", text)
        self.assertEqual(CJK_RE.findall(text), [])

    def test_html_truncated_9ms_banner_not_all_pass(self):
        i18n.set_language("zh")
        results, detail, items, _w = measure_truncated(9)
        meta = {"source": "OFFLINE TEST DOUBLE",
                "protocol": "smbus", "mode": "400k"}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "r.html")
            html_report.generate_html_report(
                path, "smbus_truncated", results, detail,
                items, "400k", 5.0, meta, {}, [], [], {},
                protocol="smbus", registry=PACK.registry(),
                vih_v=1.35)
            with open(path, encoding="utf-8") as f:
                text = f.read()
        self.assertNotIn("全部通過", text)
        self.assertIn("n/a", text)
        self.assertIn("長視窗", text)

    def test_version_v37(self):
        self.assertEqual(html_report.SOFTWARE_VERSION, "v37.17")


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
