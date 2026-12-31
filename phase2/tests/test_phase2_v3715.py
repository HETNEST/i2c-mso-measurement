#!/usr/bin/env python3
"""v37.15 tests (2026-12-30): SMBus stretch grading per spec.

Maintainer ruling (Sakiyu decision sheet): CEXT (controller, per
byte, 10 ms) and TEXT (target, per message, 25 ms) graded in
separate windows; combined over-limit without the declared
attribution premise (full-speed counterpart + sole target)
is INDETERMINATE/unattributed, never a device Fail; a single
clock low over 25 ms is a bus TIMEOUT_EVENT (overall FAIL,
>35 ms reset expected); lenient Pass when combined is under
the limit; dual values (raw combined total + tLOW,MIN
estimate, biased high) with a per-byte tLOW,MIN critical
band; repeated START does not reset TEXT (Note 5 inference);
enum PASS/FAIL/INDETERMINATE/TIMEOUT_EVENT/NA across GUI,
HTML and CSV (combined_ext_ms/ext_est_ms/window/
attribution).  Synthetic T1-T8 plus overall/counts, CSV,
re-judge preservation and premise plumbing.  No SMBus DUT:
synthetic only, no live claim.
"""
import csv
import os
import re
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import gui_model  # noqa: E402
import html_report  # noqa: E402
import i18n  # noqa: E402
import smbus_stretch as ss  # noqa: E402
from smbus_pack import SMBusProtocolPack  # noqa: E402

CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\uff00-\uffef\u3000-\u303f]")
PACK = SMBusProtocolPack()
ORDER = PACK.item_order()


def measure(params=None, premise=False, mode="400k"):
    p = {"dt_us": 0.05}
    p.update(params or {})
    t, scl, sda = PACK.synth_waveform(p)
    items = PACK.load_items(5.0, mode)
    results, detail = PACK.measure(
        t, scl, sda, 5.0, items,
        attribution_premise=premise)
    return results, detail, items


def overall(results):
    return ss.overall_verdict(
        [ss.verdict_of(r) for r in results.values()])


def stretch(byte, extra_us, bit=8, message=0):
    return {"message": message, "byte": byte, "bit": bit,
            "extra_us": extra_us}


class SyntheticT1T8Test(unittest.TestCase):
    def test_t1_legal_15ms_target_stretch_not_misjudged(self):
        results, _d, _i = measure(
            {"stretch": stretch(0, 15000)})
        cext = results["tLOW:CEXT"]
        self.assertEqual(cext["verdict"], ss.INDETERMINATE)
        self.assertIsNone(cext["pass"])
        self.assertEqual(cext["attribution"], "unattributed")
        self.assertEqual(results["tLOW:TEXT"]["verdict"],
                         ss.PASS)
        self.assertEqual(results["tTIMEOUT"]["verdict"],
                         ss.PASS)
        # No device Fail anywhere; overall Indeterminate,
        # not Pass and not Fail.
        self.assertFalse(any(r["pass"] is False
                             for r in results.values()))
        self.assertEqual(overall(results), ss.INDETERMINATE)
        # Dual values: raw combined > estimate, both present.
        self.assertGreater(cext["combined_ext_ms"],
                           cext["ext_est_ms"])
        self.assertAlmostEqual(cext["ext_est_ms"], 15.0,
                               delta=0.1)

    def test_t2_multibyte_cumulative_24ms_lenient_pass(self):
        results, _d, _i = measure({
            "messages": [[[(0xA0, True), (0x17, True),
                           (0x18, True), (0x19, True)]]],
            "stretch": [stretch(b, 8000) for b in (1, 2, 3)]})
        self.assertAlmostEqual(
            results["tLOW:TEXT"]["ext_est_ms"], 24.0,
            delta=0.1)
        self.assertEqual(results["tLOW:TEXT"]["verdict"],
                         ss.PASS)
        self.assertEqual(results["tLOW:CEXT"]["verdict"],
                         ss.PASS)
        self.assertEqual(overall(results), ss.PASS)

    def test_t3_timeout_30_and_40ms(self):
        for extra, reset in ((30000, False), (40000, True)):
            results, _d, _i = measure(
                {"stretch": stretch(0, extra)})
            timeout = results["tTIMEOUT"]
            self.assertEqual(timeout["verdict"],
                             ss.TIMEOUT_EVENT)
            self.assertFalse(timeout["pass"])
            self.assertEqual(timeout["reset_expected"], reset)
            self.assertEqual(timeout["attribution"],
                             "bus (timeout event)")
            # TEXT/CEXT stay unattributed, not device Fail.
            for item in ("tLOW:TEXT", "tLOW:CEXT"):
                self.assertEqual(results[item]["verdict"],
                                 ss.INDETERMINATE, item)
            self.assertEqual(overall(results), ss.FAIL)

    def test_t4_premise_switch_pair(self):
        # CEXT: 15 ms in one byte.
        off, _d, _i = measure({"stretch": stretch(0, 15000)})
        on, _d, _i = measure({"stretch": stretch(0, 15000)},
                             premise=True)
        self.assertEqual(off["tLOW:CEXT"]["verdict"],
                         ss.INDETERMINATE)
        self.assertEqual(on["tLOW:CEXT"]["verdict"], ss.FAIL)
        self.assertFalse(on["tLOW:CEXT"]["pass"])
        self.assertEqual(on["tLOW:CEXT"]["attribution"],
                         "controller (declared premise)")
        self.assertEqual(overall(on), ss.FAIL)
        # TEXT: 3 x 9 ms = 27 ms cumulative, each byte legal
        # for CEXT, no single-low timeout.
        params = {
            "messages": [[[(0xA0, True), (0x17, True),
                           (0x18, True), (0x19, True)]]],
            "stretch": [stretch(b, 9000) for b in (1, 2, 3)]}
        off, _d, _i = measure(params)
        on, _d, _i = measure(params, premise=True)
        self.assertEqual(off["tLOW:TEXT"]["verdict"],
                         ss.INDETERMINATE)
        self.assertEqual(on["tLOW:TEXT"]["verdict"], ss.FAIL)
        self.assertEqual(on["tLOW:TEXT"]["attribution"],
                         "target (declared premise)")
        self.assertEqual(on["tLOW:CEXT"]["verdict"], ss.PASS)
        self.assertEqual(on["tTIMEOUT"]["verdict"], ss.PASS)

    def test_t5_repeated_start_accumulates_text(self):
        results, _d, _i = measure({
            "messages": [[[(0xA0, True)], [(0xA1, False)]]],
            "stretch": [stretch(0, 15000),
                        stretch(1, 15000)]})
        text = results["tLOW:TEXT"]
        # 15 + 15 across Sr accumulates to ~30 ms: judged
        # against 25 ms as one message, not reset per segment.
        self.assertAlmostEqual(text["ext_est_ms"], 30.0,
                               delta=0.1)
        self.assertEqual(text["verdict"], ss.INDETERMINATE)
        self.assertIn("Sr not reset", text["window"])
        segments = text["sr_segments"]
        self.assertEqual(len(segments), 2)
        for seg in segments:
            self.assertAlmostEqual(seg["ext_est_ms"], 15.0,
                                   delta=0.1)
            self.assertTrue(seg["reference_only"])

    def test_t6_critical_band(self):
        # Estimate 24.997 ms, band = n_cycles * tLOW,MIN
        # (~0.025 ms here): inside [25-band, 25+band].
        for premise in (False, True):
            results, _d, _i = measure(
                {"stretch": stretch(0, 24990)},
                premise=premise)
            text = results["tLOW:TEXT"]
            self.assertEqual(text["verdict"],
                             ss.INDETERMINATE)
            self.assertEqual(text["verdict_reason"],
                             "critical_band")
            self.assertLessEqual(
                abs(text["ext_est_ms"] - 25.0),
                text["band_ms"])
        # Band definition: per-byte tLOW,MIN cumulative
        # (9 cycles/byte * 1.3 us at 400 kHz class).
        results, _d, _i = measure(
            {"stretch": stretch(0, 15000)})
        self.assertAlmostEqual(
            results["tLOW:CEXT"]["band_ms"], 9 * 1.3 / 1e3,
            delta=1e-9)

    def test_t7_no_stretch_pass_and_truncated_na(self):
        results, _d, _i = measure()
        for item in ss.STRETCH_ITEMS:
            self.assertEqual(results[item]["verdict"], ss.PASS,
                             item)
        self.assertEqual(overall(results), ss.PASS)
        # Truncated capture: second message cut 9 ms into a
        # stretched ACK low -> all three NA, never Pass.
        import numpy as np
        p = {"dt_us": 0.05,
             "messages": [[[(0xA0, True), (0x17, True)]],
                          [[(0xA0, True), (0x18, True)]]],
             "stretch": stretch(0, 40000, message=1)}
        t, scl, sda = PACK.synth_waveform(p)
        low = scl < 0.8
        edges = np.diff(low.astype(int))
        starts = np.where(edges == 1)[0]
        ends = np.where(edges == -1)[0]
        _len, s0 = max((e - s, s)
                       for s, e in zip(starts, ends))
        keep = t <= t[s0] + 9e-3
        items = PACK.load_items(5.0, "400k")
        results, _detail = PACK.measure(
            t[keep], scl[keep], sda[keep], 5.0, items)
        for item in ss.STRETCH_ITEMS:
            self.assertEqual(results[item]["verdict"], ss.NA,
                             item)
            self.assertIsNone(results[item]["value"], item)
            self.assertIn("長視窗",
                          results[item]["status_reason"], item)
            # Dual values still recorded for the NA window.
            self.assertIsNotNone(
                results[item]["combined_ext_ms"], item)
        # NA does not affect the overall verdict (banner
        # shows PASS with the n/a count, never all-pass).
        counts = ss.verdict_counts(
            [ss.verdict_of(r) for r in results.values()])
        self.assertGreaterEqual(counts[ss.NA], 3)
        self.assertEqual(overall(results), ss.PASS)

    def test_t8_cext_window_cumulative_per_byte(self):
        # Two 6 ms stretches inside byte 2: neither single
        # low breaks 10 ms, the ACK-ACK window cumulates to
        # ~12 ms.
        results, _d, _i = measure({
            "messages": [[[(0xA0, True), (0x17, True),
                           (0x18, True)]]],
            "stretch": [stretch(1, 6000, bit=3),
                        stretch(1, 6000, bit=8)]})
        cext = results["tLOW:CEXT"]
        self.assertAlmostEqual(cext["ext_est_ms"], 12.0,
                               delta=0.1)
        self.assertEqual(cext["window"], "ACK-ACK")
        self.assertEqual(cext["verdict"], ss.INDETERMINATE)
        self.assertEqual(results["tTIMEOUT"]["verdict"],
                         ss.PASS)
        worst = max(cext["instance_detail"],
                    key=lambda d: d["ext_est_ms"])
        self.assertEqual(worst["byte"], 2)
        self.assertEqual(worst["window"], "ACK-ACK")


class OverallRulesTest(unittest.TestCase):
    def test_overall_matrix(self):
        P, F, I, T, N = (ss.PASS, ss.FAIL, ss.INDETERMINATE,
                         ss.TIMEOUT_EVENT, ss.NA)
        cases = [
            ([P, P], P), ([P, N], P), ([P, I], I),
            ([F, I], F), ([T, I], F), ([T, P], F),
            ([I, N], I), ([N, N], N), ([], N),
            ([F, N], F), ([I], I),
        ]
        for verdicts, expected in cases:
            self.assertEqual(ss.overall_verdict(verdicts),
                             expected, verdicts)

    def test_counts_and_pass_flags(self):
        counts = ss.verdict_counts(
            [ss.PASS, ss.FAIL, ss.INDETERMINATE,
             ss.TIMEOUT_EVENT, ss.NA, ss.PASS])
        self.assertEqual(counts, {ss.PASS: 2, ss.FAIL: 1,
                                  ss.INDETERMINATE: 1,
                                  ss.TIMEOUT_EVENT: 1,
                                  ss.NA: 1})
        self.assertIs(ss.pass_flag(ss.PASS), True)
        self.assertIs(ss.pass_flag(ss.FAIL), False)
        self.assertIs(ss.pass_flag(ss.TIMEOUT_EVENT), False)
        self.assertIsNone(ss.pass_flag(ss.INDETERMINATE))
        self.assertIsNone(ss.pass_flag(ss.NA))


class PresentationTest(unittest.TestCase):
    def tearDown(self):
        i18n.set_language("zh")

    def _render(self, lang, results, detail, items,
                premise=False):
        i18n.set_language(lang)
        meta = {"source": "OFFLINE TEST DOUBLE",
                "protocol": "smbus", "mode": "400k",
                "smbus_attribution_premise": premise}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "r.html")
            html_report.generate_html_report(
                path, "smbus_stretch", results, detail, items,
                "400k", 5.0, meta, {}, [], [], {},
                protocol="smbus", registry=PACK.registry(),
                vih_v=1.35)
            with open(path, encoding="utf-8") as f:
                return f.read()

    def test_gui_rows_verdict_and_note(self):
        results, _d, items = measure(
            {"stretch": stretch(0, 15000)})
        rows = gui_model.result_rows(
            results, items, "400k", order=ORDER,
            registry=PACK.registry())
        row = {r["item"]: r for r in rows}["tLOW:CEXT"]
        self.assertEqual(row["verdict"], ss.INDETERMINATE)
        self.assertEqual(row["pass_text"], "Indeterminate")
        self.assertIsNone(row["pass"])
        self.assertIn("unattributed", row["verdict_note"])
        self.assertIn("combined", row["verdict_note"])
        self.assertEqual(gui_model.overall_verdict(rows),
                         ss.INDETERMINATE)
        counts = gui_model.verdict_counts(rows)
        self.assertEqual(counts[ss.INDETERMINATE], 1)
        self.assertEqual(counts[ss.FAIL], 0)
        self.assertEqual(sum(counts.values()), 14)
        # Fail-only filter hides Indeterminate (not a Fail);
        # sort puts it ahead of Pass.
        self.assertEqual(
            gui_model.filter_result_rows(rows, True), [])
        ordered = gui_model.sort_result_rows(rows)
        self.assertEqual(ordered[0]["item"], "tLOW:CEXT")

    def test_html_indeterminate_banner_bilingual(self):
        results, detail, items = measure(
            {"stretch": stretch(0, 15000)})
        zh = self._render("zh", results, detail, items)
        self.assertIn("banner-indeterminate", zh)
        self.assertIn("INDETERMINATE", zh)
        self.assertIn("Indeterminate 1", zh)
        self.assertIn("combined 總和", zh)
        self.assertIn("unattributed", zh)
        self.assertIn("Repeated START 不重置", zh)
        self.assertIn("歸屬前提：未宣告", zh)
        self.assertIn("v37.17</footer>", zh)
        en = self._render("en", results, detail, items)
        self.assertIn("INDETERMINATE", en)
        self.assertIn("combined total", en)
        self.assertIn("does not reset the TEXT window", en)
        self.assertEqual(CJK_RE.findall(en), [])

    def test_html_timeout_banner_fail(self):
        results, detail, items = measure(
            {"stretch": stretch(0, 40000)})
        zh = self._render("zh", results, detail, items)
        self.assertIn("banner-fail", zh)
        self.assertIn("Timeout event 1", zh)
        self.assertIn("Timeout event", zh)
        self.assertIn("應已 reset", zh)

    def test_csv_columns_and_verdicts(self):
        results, _d, items = measure(
            {"stretch": stretch(0, 15000)})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "r.csv")
            PACK.write_result_csv(path, results, items,
                                  "400k", "sample")
            with open(path, newline="",
                      encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 14)
        by_item = {r["Item"]: r for r in rows}
        cext = by_item["tLOW:CEXT"]
        self.assertEqual(cext["Pass/Fail"], "Indeterminate")
        self.assertAlmostEqual(
            float(cext["combined_ext_ms"]), 15.015, delta=0.01)
        self.assertAlmostEqual(
            float(cext["ext_est_ms"]), 15.003, delta=0.01)
        self.assertEqual(cext["window"], "START-ACK")
        self.assertEqual(cext["attribution"], "unattributed")
        self.assertEqual(by_item["tLOW:TEXT"]["window"],
                         "initial START-STOP (Sr not reset)")
        self.assertEqual(by_item["fSMB"]["combined_ext_ms"],
                         "")
        # Export CSV (spec_profiles) carries the same columns.
        import spec_profiles
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "e.csv")
            spec_profiles.write_result_csv(
                path, results, items, "400k", "sample",
                order=ORDER)
            with open(path, newline="",
                      encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        by_item = {r["Item"]: r for r in rows}
        self.assertEqual(by_item["tLOW:CEXT"]["Pass/Fail"],
                         "Indeterminate")
        self.assertEqual(by_item["tLOW:CEXT"]["attribution"],
                         "unattributed")


class PlumbingTest(unittest.TestCase):
    def test_rejudge_preserves_grading(self):
        import spec_profiles
        results, detail, _i = measure(
            {"stretch": stretch(0, 30000)})
        new_results, _nd = spec_profiles.rejudge(
            results, detail, PACK.registry(), "400k", 5.0,
            order=ORDER)
        self.assertEqual(new_results["tLOW:CEXT"]["verdict"],
                         ss.INDETERMINATE)
        self.assertIsNone(new_results["tLOW:CEXT"]["pass"])
        self.assertEqual(new_results["tTIMEOUT"]["verdict"],
                         ss.TIMEOUT_EVENT)
        self.assertFalse(new_results["tTIMEOUT"]["pass"])
        self.assertAlmostEqual(
            new_results["tLOW:CEXT"]["value"],
            results["tLOW:CEXT"]["value"], delta=1e-9)

    def test_premise_setting_default_off_not_persisted(self):
        settings = gui_model.MeasurementSettings()
        self.assertFalse(settings.smbus_attribution_premise)
        settings.protocol = "smbus"
        self.assertIn("未宣告",
                      " ".join(settings.summary_lines()))
        settings.smbus_attribution_premise = True
        self.assertIn("已宣告",
                      " ".join(settings.summary_lines()))
        # Not a persisted settings.json key.
        import settings as settings_store
        self.assertNotIn("smbus_attribution_premise",
                         settings_store.DEFAULT_SETTINGS)

    def test_live_measure_dispatch_premise(self):
        from live_measure import measure_live, verdict_summary
        t, scl, sda = PACK.synth_waveform(
            {"dt_us": 0.05, "stretch": stretch(0, 15000)})
        items = PACK.load_items(5.0, "400k")
        results, detail = measure_live(
            t, scl, sda, 5.0, "400k", items, pack=PACK,
            vih_v=1.35, attribution_premise=True)
        self.assertEqual(results["tLOW:CEXT"]["verdict"],
                         ss.FAIL)
        self.assertTrue(detail["attribution_premise"])
        counts, overall = verdict_summary(results)
        self.assertEqual(overall, ss.FAIL)
        self.assertEqual(counts[ss.FAIL], 1)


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
