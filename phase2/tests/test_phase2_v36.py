#!/usr/bin/env python3
"""v36 tests (Developer, 2026-12-23): sampling-uncertainty wording.

Maintainer ruling: the HTML result-table verdict cell shows plain
Pass/Fail (n/a stays n/a); the sampling explanation moves to
the appendix (worst-instance detail) in customer wording --
edge faster than the sample interval, value is an estimate,
verdict unaffected, with the actual dt and limit numbers;
the close-to-limit case says the gap is below what the
sampling resolution can distinguish, the verdict cannot yet
be confirmed at this sample rate, and retesting at a higher
sample rate is recommended. Bilingual, English with no CJK.
GUI result page checked: pass_text was already plain
Pass/Fail/n/a with no uncertainty wording, so no GUI change.
Measured values, verdict logic and the JSON
sampling_uncertainty statuses are unchanged.

Verifier M1/L1 (v36): direction-only wording follows the actual
bound (neutral when the value is at/above one sample
interval, dt-bound when the edge completes within one
interval); zh close-to-limit spacing fixed.

Maintainer additional ruling (2026-12-23, same v36 batch):
decode table presents as on the scope (screenshot
evidence): 11110XX0 + second byte always compose the
10-bit address (152:Write / 153:Write, second byte not in
Data), Sr Read header shows 79:Read, Error gains the
scope Unexpected NACK on Addr / Addr(2) / Data wording
(English in both UI languages, like the scope). GUI and
HTML share format_decode_row; search hits 79/F2/152
forms. Presentation only: packetizer annotation,
traceability, tVD pools and golden values unchanged.
"""
import os
import re
import sys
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
from live_measure import sampling_uncertainty  # noqa: E402
from test_phase2_v35 import (  # noqa: E402
    ITEMS, _result, make_meta, make_results, render)

CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\uff00-\uffef\u3000-\u303f]")
BANNED = ("方向確定", "內插估計", "無法確認",
          "direction_only", "inconclusive",
          "direction certain", "interpolated estimate")


def _results(tf_value=1.5, tr_value=290.0):
    results = make_results(tbuf_na=True)
    results["tf"] = _result(tf_value, "tf", worst_line="SDA",
                            instance_detail=[
        {"line": "SCL", "value": tf_value, "t0_us": 6.0,
         "t1_us": 5.999},
        {"line": "SDA", "value": tf_value, "t0_us": 8.0,
         "t1_us": 7.999}])
    results["tr"] = _result(tr_value, "tr", worst_line="SDA",
                            instance_detail=[
        {"line": "SCL", "value": 243.2, "t0_us": 2.0,
         "t1_us": 2.243},
        {"line": "SDA", "value": tr_value, "t0_us": 4.0,
         "t1_us": 4.290}])
    return results


UNC = {"dt_ns": 16.0, "items": {
    "tr": {"status": "inconclusive", "reason": "raw reason"},
    "tf": {"status": "direction_only", "reason": "raw"}}}


class V36TestCase(unittest.TestCase):
    def setUp(self):
        self._language = i18n.get_language()
        i18n.set_language("zh")

    def tearDown(self):
        i18n.set_language(self._language)


class TestPlainVerdictAppendixNoteZh(V36TestCase):
    def test_zh(self):
        text = render(results=_results(),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=UNC)
        table = text.split('<h2 id="results">結果表</h2>')[1] \
            .split("</table>")[0]
        # Verdict cells: plain Pass/Fail/n/a only.
        self.assertIn('<td class="pass">Pass</td>', table)
        self.assertIn('<td class="failtxt">Fail</td>', table)
        self.assertIn('<td class="natxt">n/a</td>', table)
        for banned in BANNED:
            self.assertNotIn(banned, table)
            self.assertNotIn(banned, text)
        # Appendix: customer wording with dt + limit numbers.
        appendix = text.split("<h2>附錄</h2>")[1]
        self.assertIn(
            "取樣說明：tf：邊緣快於取樣間隔（取樣間隔 16 ns），"
            "顯示的量測值 1.5 ns 為估計值；即使計入取樣間隔的"
            "不確定度，量測值仍低於下限 18.18 ns，"
            "Fail 判定不受影響。", appendix)
        self.assertIn(
            "取樣說明：tr：量測值 290.0 ns 距上限 300.00 ns "
            "僅 10.0 ns，差距小於取樣解析度可分辨的範圍"
            "（兩個取樣間隔；取樣間隔 16 ns）；在此取樣率下"
            "尚不能確認判定是否成立，建議提高取樣率後重測。"
            "結果表判定維持原量測判定。", appendix)
        self.assertNotIn("raw reason", text)
        self.assertIn("I2C 電氣量測 v37.17</footer>", text)


class TestPlainVerdictAppendixNoteEn(V36TestCase):
    def test_en_no_cjk(self):
        i18n.set_language("en")
        text = render(results=_results(),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=UNC)
        table = text.split('<h2 id="results">Result table</h2>')[1] \
            .split("</table>")[0]
        self.assertIn('<td class="pass">Pass</td>', table)
        self.assertIn('<td class="failtxt">Fail</td>', table)
        self.assertIn('<td class="natxt">n/a</td>', table)
        for banned in BANNED:
            self.assertNotIn(banned, table)
            self.assertNotIn(banned, text)
        appendix = text.split("<h2>Appendix</h2>")[1]
        self.assertIn(
            "Sampling note: tf: the edge is faster than the "
            "sample interval (16 ns), so the reported value "
            "1.5 ns is an estimate; even allowing for one "
            "sample interval of uncertainty, the value is "
            "still below the lower limit 18.18 ns, so the "
            "Fail verdict is unaffected.", appendix)
        self.assertIn(
            "Sampling note: tr: the measured value 290.0 ns, "
            "against the upper limit 300.00 ns, leaves a gap "
            "of only 10.0 ns, smaller than the sampling "
            "resolution can distinguish (two sample "
            "intervals; sample interval 16 ns); at this "
            "sample rate the verdict cannot yet be confirmed, "
            "so retesting at a higher sample rate is "
            "recommended.", appendix)
        self.assertIn("I2C Electrical Measurement v37.17</footer>",
                      text)
        self.assertEqual(CJK_RE.findall(text), [])


class TestWordingBranches(V36TestCase):
    def test_value_above_interval_neutral_wording(self):
        # Verifier M1: value >= dt must not claim the edge is
        # "close to" the sample interval -- it can be far
        # larger (tf 17 ns at dt 0.5 ns, tf 10 ns at dt 5).
        for tf_value, dt in ((10.0, 5.0), (17.0, 0.5)):
            unc = {"dt_ns": dt, "items": {
                "tf": {"status": "direction_only"}}}
            text = render(results=_results(tf_value=tf_value),
                          meta=make_meta(dt_ns=dt),
                          sampling_uncertainty=unc)
            self.assertIn(
                "tf：顯示的量測值 %s ns 為估計值"
                "（取樣間隔 %g ns）；即使計入一個取樣間隔的"
                "不確定度，量測值仍低於下限 18.18 ns，"
                "Fail 判定不受影響。"
                % ("%.1f" % tf_value, dt), text)
            self.assertNotIn("接近取樣間隔", text)
            self.assertNotIn("邊緣快於取樣間隔", text)

    def test_upper_limit_side_direction_only(self):
        # Verifier M1: tf 400 ns at dt 16 ns fails above the
        # 300 ns upper limit; value >> dt, so neutral
        # wording with the upper-limit numbers, plain Fail.
        unc = {"dt_ns": 16.0, "items": {
            "tf": {"status": "direction_only"}}}
        text = render(results=_results(tf_value=400.0),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=unc)
        table = text.split('<h2 id="results">結果表</h2>')[1] \
            .split("</table>")[0]
        self.assertIn('<td class="failtxt">Fail</td>', table)
        for banned in BANNED:
            self.assertNotIn(banned, text)
        self.assertIn(
            "取樣說明：tf：顯示的量測值 400.0 ns 為估計值"
            "（取樣間隔 16 ns）；即使計入一個取樣間隔的"
            "不確定度，量測值仍超過上限 300.00 ns，"
            "Fail 判定不受影響。", text)
        self.assertNotIn("接近取樣間隔", text)
        self.assertNotIn("邊緣快於取樣間隔", text)
        # English, no CJK, same neutral wording.
        i18n.set_language("en")
        text = render(results=_results(tf_value=400.0),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=unc)
        self.assertIn(
            "Sampling note: tf: the reported value 400.0 ns "
            "is an estimate (sample interval 16 ns); even "
            "allowing for one sample interval of uncertainty, "
            "the value is still above the upper limit "
            "300.00 ns, so the Fail verdict is unaffected.",
            text)
        self.assertNotIn("close to the sample interval", text)
        self.assertEqual(CJK_RE.findall(text), [])

    def test_edge_within_interval_bound_wording(self):
        # Verifier M1 case (b): tf 10 ns at dt 16 ns. value + dt
        # = 26 ns is NOT below the 18.18 ns limit, so the
        # note must state the real bound (actual edge time
        # < dt < limit), not an allowance added to the value.
        unc = {"dt_ns": 16.0, "items": {
            "tf": {"status": "direction_only"}}}
        text = render(results=_results(tf_value=10.0),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=unc)
        self.assertIn(
            "取樣說明：tf：邊緣快於取樣間隔，在一個取樣間隔"
            "內完成（取樣間隔 16 ns），實際邊緣時間小於"
            "取樣間隔，仍低於下限 18.18 ns；顯示的量測值 "
            "10.0 ns 為估計值，Fail 判定不受影響。", text)
        self.assertNotIn("即使計入", text)
        # English, no CJK, same bound.
        i18n.set_language("en")
        text = render(results=_results(tf_value=10.0),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=unc)
        self.assertIn(
            "Sampling note: tf: the edge is faster than the "
            "sample interval and completes within one sample "
            "interval (16 ns), so the actual edge time is "
            "shorter than the sample interval and still below "
            "the lower limit 18.18 ns; the reported value "
            "10.0 ns is an estimate, and the Fail verdict is "
            "unaffected.", text)
        self.assertNotIn("even allowing", text)
        self.assertEqual(CJK_RE.findall(text), [])

    def test_close_to_limit_fail_side(self):
        # tr 310 ns fails by 10 ns with dt 16 ns: verdict
        # stays plain Fail, appendix still advises retest
        # instead of presenting it as confirmed.
        unc = {"dt_ns": 16.0, "items": {
            "tr": {"status": "inconclusive"}}}
        text = render(results=_results(tr_value=310.0),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=unc)
        table = text.split('<h2 id="results">結果表</h2>')[1] \
            .split("</table>")[0]
        self.assertIn('<td class="failtxt">Fail</td>', table)
        for banned in BANNED:
            self.assertNotIn(banned, text)
        self.assertIn("tr：量測值 310.0 ns 距上限 300.00 ns "
                      "僅 10.0 ns", text)
        self.assertIn("建議提高取樣率後重測", text)

    def test_unknown_status_prints_nothing(self):
        unc = {"dt_ns": 16.0, "items": {
            "tf": {"status": "some_internal_state"}}}
        text = render(results=_results(),
                      meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=unc)
        self.assertNotIn("some_internal_state", text)
        self.assertNotIn("取樣說明", text)


class TestGuiAndJsonUnchanged(V36TestCase):
    def test_gui_pass_text_plain(self):
        rows = gui_model.result_rows(_results(), ITEMS, "Fm")
        texts = [row["pass_text"] for row in rows]
        texts += [child["pass_text"] for row in rows
                  for child in row["children"]]
        self.assertTrue(texts)
        self.assertLessEqual(set(texts),
                             {"Pass", "Fail", "n/a"})
        for name in ("gui_app.py", "gui_model.py"):
            with open(os.path.join(_PHASE2, name),
                      encoding="utf-8") as f:
                src = f.read()
            for banned in ("方向確定", "內插估計", "無法確認"):
                self.assertNotIn(banned, src, name)

    def test_json_statuses_unchanged(self):
        # Data layer untouched: internal status names remain
        # the machine-readable record in the JSON.
        unc = sampling_uncertainty(16.0, _results())
        self.assertEqual(unc["items"]["tf"]["status"],
                         "direction_only")
        self.assertEqual(unc["items"]["tr"]["status"],
                         "inconclusive")
        self.assertEqual(html_report.SOFTWARE_VERSION, "v37.17")


class TestDecodeScopePresentation(V36TestCase):
    """Maintainer 2026-12-23 screenshot regression: synthetic
    0x79 NACK sequence presents as the scope Bus Decode
    Results four rows. True path: synthetic waveform ->
    measure -> _build_decode_rows -> format_decode_row."""

    @classmethod
    def setUpClass(cls):
        import gui_app
        import i2c_phase1 as p1
        from live_measure import measure_live
        from test_phase2_gui import _synth_i2c
        nack = False
        t, scl, sda = _synth_i2c([
            ([(0xF2, nack), (0x52, nack)], False),
            ([(0xF3, nack), (0x77, nack), (0xA7, nack)], True),
            ([(0xF2, nack), (0x53, nack), (0xBE, nack),
              (0xEB, nack)], True),
            ([(0xF3, nack), (0xBE, nack), (0xEB, nack)], True)])
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        results, detail = measure_live(t, scl, sda, 5.0, "Fm",
                                       items)
        cls.detail = detail
        cls.rows = gui_app._build_decode_rows(
            results, detail, "no_scope_decode")

    def test_four_rows_match_scope_screenshot(self):
        cells = [gui_model.format_decode_row(r)
                 for r in self.rows]
        self.assertEqual(
            [(c[2], c[3], c[4], c[5]) for c in cells],
            [("152:Write", "--", "NACK NACK",
              "Unexpected NACK on Addr(2)"),
             ("79:Read", "77 A7", "NACK NACK",
              "Unexpected NACK on Addr; "
              "Unexpected NACK on Data"),
             ("153:Write", "BE EB", "NACK NACK NACK",
              "Unexpected NACK on Addr(2); "
              "Unexpected NACK on Data"),
             ("79:Read", "BE EB", "NACK NACK",
              "Unexpected NACK on Addr; "
              "Unexpected NACK on Data")])
        self.assertEqual([c[0] for c in cells],
                         ["1", "2", "3", "4"])
        for r in self.rows:
            self.assertTrue(gui_model.decode_row_is_error(r))
        # Backend unchanged (presentation only): annotation
        # still resolves the NACKed header as 7-bit 0x79,
        # data_hex/ack_flags keep every byte.
        self.assertEqual(
            [(r["address_7bit"], r["data_hex"],
              r["ack_flags"]) for r in self.rows],
            [(0x79, "F2 52", "NACK NACK"),
             (0x79, "F3 77 A7", "NACK NACK NACK"),
             (0x79, "F2 53 BE EB", "NACK NACK NACK NACK"),
             (0x79, "F3 BE EB", "NACK NACK NACK")])
        # Waveform decode band labels present the same way.
        marks = gui_model.decode_marks(
            self.detail, -10, 1000, 2000)
        labels = [m["label"] for m in marks
                  if m["kind"] == "addr"]
        self.assertEqual(labels, ["152:Write", "79:Read",
                                  "153:Write", "79:Read"])

    def test_search_hits_presented_and_header_forms(self):
        import decode_table
        for query, want in (("79", [1, 2, 3, 4]),
                            ("F2", [1, 3]), ("F3", [2, 4]),
                            ("152", [1]), ("153", [3]),
                            ("152:Write", [1]),
                            ("79:Read", [2, 4]),
                            ("0x152", [1]),
                            ("52", [1]), ("53", [3])):
            self.assertEqual(
                [r["index"] for r in decode_table.search(
                    self.rows, query)], want, query)

    def test_html_sync_bilingual_error_english(self):
        # Error wording stays English in zh mode too (scope
        # label, like Framing Error); en has no CJK. The old
        # 7-bit-interpretation note is no longer rendered.
        for lang in ("zh", "en"):
            i18n.set_language(lang)
            text = render(decode_rows=self.rows, packets=[],
                          traceability={})
            for frag in (">152</span>", ">79</span>",
                         ">153</span>", ">Write</span>",
                         ">Read</span>",
                         ">77</span>", ">A7</span>",
                         ">BE</span>", ">EB</span>",
                         "Unexpected NACK on Addr(2)",
                         "Unexpected NACK on Addr; "
                         "Unexpected NACK on Data"):
                self.assertIn(frag, text, (lang, frag))
            self.assertNotIn("7-bit 解讀", text)
            self.assertNotIn("7-bit interpretation", text)
            if lang == "en":
                self.assertEqual(CJK_RE.findall(text), [])

    def test_error_wording_variants(self):
        def cells(rw, data_hex, ack_flags):
            row = {"packet_id": 0, "index": 1,
                   "t_start_us": 0.0, "address_7bit": 0x50,
                   "address_hex": "50",
                   "address_byte": data_hex.split()[0],
                   "rw": rw, "data_hex": data_hex,
                   "ack_flags": ack_flags, "error": ""}
            return gui_model.format_decode_row(row)
        # 7-bit address NACK / write data NACK / both.
        self.assertEqual(
            cells("WRITE", "A0 17", "NACK ACK")[5],
            "Unexpected NACK on Addr")
        self.assertEqual(
            cells("WRITE", "A0 17", "ACK NACK")[5],
            "Unexpected NACK on Data")
        self.assertEqual(
            cells("WRITE", "A0 17", "ACK NACK")[4], "NACK")
        # Three data bytes all NACK: Data(2), scope style.
        self.assertEqual(
            cells("WRITE", "76 50 51 52",
                  "NACK NACK NACK NACK")[5],
            "Unexpected NACK on Addr; "
            "Unexpected NACK on Data(2)")
        # Normal ACK pattern incl. end-of-read: no error.
        self.assertEqual(
            cells("READ", "A1 3E", "ACK NACK")[4:], ("--", "--"))
        # Lone 11110XX0 header: cannot compose, 79:Write.
        self.assertEqual(
            cells("WRITE", "F2", "NACK")[2:],
            ("79:Write", "--", "NACK",
             "Unexpected NACK on Addr"))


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
