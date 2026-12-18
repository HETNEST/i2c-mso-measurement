#!/usr/bin/env python3
"""
HTML report gap tests (the developer, 2026-12-13) — the PM outline
files/phase2-html-report-outline-2026-12-11.md §8, G-HTML-01..13/15
(14 statistics unchanged, covered by test_phase2_stage2_3).

Synthetic in-memory fixtures only: no waveform, no instrument.
Per-channel worst rule under test is the engine's own (phase1
measure()/put()): smallest margin via judge(value, min, max),
tie-break smaller value — NOT plain max for tr / plain min for tf.
"""
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1  # noqa: E402
import html_report  # noqa: E402

ITEMS = {
    "fSCL": {"unit": "kHz", "parameter": "SCL clock frequency",
             "min": 0.0, "max": 400.0},
    "tHD;STA": {"unit": "us", "parameter": "hold START",
                "min": 0.6, "max": None},
    "tLOW": {"unit": "us", "parameter": "LOW period",
             "min": 1.3, "max": None},
    "tHIGH": {"unit": "us", "parameter": "HIGH period",
              "min": 0.6, "max": None},
    "tSU;STA": {"unit": "us", "parameter": "set-up Sr",
                "min": 0.6, "max": None},
    "tHD;DAT": {"unit": "us", "parameter": "data hold",
                "min": 0.0, "max": None},
    "tSU;DAT": {"unit": "ns", "parameter": "data set-up",
                "min": 100.0, "max": None},
    "tr": {"unit": "ns", "parameter": "rise time",
           "min": 20.0, "max": 300.0},
    "tf": {"unit": "ns", "parameter": "fall time",
           "min": 18.18181818181818, "max": 300.0},
    "tSU;STO": {"unit": "us", "parameter": "set-up STOP",
                "min": 0.6, "max": None},
    "tBUF": {"unit": "us", "parameter": "bus free",
             "min": 1.3, "max": None},
    "tVD;DAT": {"unit": "us", "parameter": "data valid",
                "min": None, "max": 0.9},
    "tVD;ACK": {"unit": "us", "parameter": "data valid ack",
                "min": None, "max": 0.9},
}


def _result(value, item, worst_line="SCL", **extra):
    lo, hi = ITEMS[item]["min"], ITEMS[item]["max"]
    # engine: fSCL min 0 means no lower limit
    judge_lo = None if item == "fSCL" else lo
    passed, margin = p1.judge(value, judge_lo, hi)
    r = {"value": value, "margin": margin, "pass": passed,
         "n": 1 if value is not None else 0, "median": value,
         "instances": [value] if value is not None else [],
         "instance_detail": [], "per_line": None,
         "min_lim": judge_lo, "max_lim": hi,
         "worst": ({"line": worst_line, "instance_time_us": 10.0,
                    "instance_value": value,
                    "instance_t_lo_us": 9.9, "instance_t_hi_us": 10.1}
                   if value is not None else None),
         "status_reason": None}
    r.update(extra)
    return r


def make_results(tbuf_na=False):
    res = {
        "fSCL": _result(207.3, "fSCL", excluded_count=3),
        "tHD;STA": _result(2.499, "tHD;STA"),
        "tLOW": _result(2.394, "tLOW"),
        "tHIGH": _result(2.186, "tHIGH"),
        "tSU;STA": _result(2.193, "tSU;STA"),
        "tHD;DAT": _result(0.119, "tHD;DAT"),
        "tSU;DAT": _result(1231.6, "tSU;DAT"),
        "tSU;STO": _result(2.506, "tSU;STO"),
        "tVD;DAT": _result(2.125, "tVD;DAT"),      # Fail, max side
        "tVD;ACK": _result(0.130, "tVD;ACK", excluded_count=3),
    }
    if tbuf_na:
        res["tBUF"] = _result(
            None, "tBUF",
            status_reason=("本次擷取未包含 STOP → 下一個 START，無法量測 "
                           "tBUF，請延長擷取時間或擷取含兩次交易的波形後"
                           "重新量測"))
    else:
        res["tBUF"] = _result(260.106, "tBUF")
    # tr: SCL worst 243.2 (margin 56.8), SDA worst 290.0 (margin 10.0,
    # max side binds) -> combined = SDA instance.
    tr_detail = [
        {"line": "SCL", "value": 235.7, "t0_us": 1.0, "t1_us": 1.236},
        {"line": "SCL", "value": 243.2, "t0_us": 2.0, "t1_us": 2.243},
        {"line": "SDA", "value": 257.5, "t0_us": 3.0, "t1_us": 3.258},
        {"line": "SDA", "value": 290.0, "t0_us": 4.0, "t1_us": 4.290},
    ]
    res["tr"] = _result(290.0, "tr", worst_line="SDA",
                        instance_detail=tr_detail)
    res["tr"]["worst"].update(instance_t_lo_us=4.0,
                              instance_t_hi_us=4.290,
                              instance_time_us=4.145)
    # tf: SCL worst 1.36, SDA worst 0.77 (both below min limit, so
    # smallest margin = smallest value) -> combined = SDA instance.
    tf_detail = [
        {"line": "SCL", "value": 1.48, "t0_us": 5.0, "t1_us": 4.999},
        {"line": "SCL", "value": 1.36, "t0_us": 6.0, "t1_us": 5.999},
        {"line": "SDA", "value": 1.42, "t0_us": 7.0, "t1_us": 6.999},
        {"line": "SDA", "value": 0.77, "t0_us": 8.0, "t1_us": 7.999},
    ]
    res["tf"] = _result(0.77, "tf", worst_line="SDA",
                        instance_detail=tf_detail)
    res["tf"]["worst"].update(instance_t_lo_us=8.0,
                              instance_t_hi_us=7.999,
                              instance_time_us=7.9995)
    return res


def make_meta(**over):
    meta = {"model": "MSO46B", "firmware": "2.28.19-release.113",
            "serial": "C000000",
            "licenses": ["BW-OPTION", "DEMO-LICENCE"],
            "licenses_raw": ('"BW-OPTION:License; 1.5 GHz bandwidth; '
                             'Node Locked,DEMO-LICENCE:License; Tektronix '
                             'demo unit software license; '
                             'Node Locked"'),
            "bus_trigger": True, "trigger_license_source": "DEMO-LICENCE",
            "probe_ch1": '"C000001";"TPP1000"',
            "probe_ch2": '"C000002";"TPP1000"',
            "decode_threshold_v": 2.5, "dt_ns": 0.64,
            "timebase_s_per_div": 1e-4, "record_length": 1562500,
            "samplerate_hz": 1.5625e9,
            "trigger": {"type": "bus", "address7": 80, "data": [23],
                        "direction": "NOCARE"},
            "source": "LIVE (VISA TCPIP::192.0.2.10::INSTR)"}
    meta.update(over)
    return meta


def render(results=None, meta=None, **kw):
    results = results if results is not None else make_results()
    meta = meta if meta is not None else make_meta()
    packets = kw.pop("packets", [{
        "packet_id": 0, "t_start_us": 0.0, "t_stop_us": 100.0,
        "address_7bit": 0x50, "rw": "WRITE",
        "bytes": [{"value": 0xA0}, {"value": 0x17}]}])
    decode_rows = kw.pop("decode_rows", [{
        "packet_id": 0, "address_7bit": 0x50, "address_hex": "50",
        "rw": "WRITE", "data_hex": "A0 17", "ack_flags": "ACK ACK",
        "n_bytes": 2, "fail_items": ["tVD;DAT"],
        "scope_cross_check": "no_scope_decode"}])
    trace = kw.pop("traceability", {
        "tVD;DAT": {"worst_packet_id": 0, "packet_address_7bit": 0x50,
                    "packet_data_summary": "A0 17", "worst_ack": "ACK",
                    "note": None}})
    zoom_pngs = kw.pop("zoom_pngs", {})
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "live_test_report.html")
        html_report.generate_html_report(
            out, "live_test", results, {}, ITEMS, "Fm", 5.0, meta,
            trace, packets, decode_rows, zoom_pngs, **kw)
        with open(out, encoding="utf-8") as f:
            return f.read()


class TestSourceLabel(unittest.TestCase):
    """G-HTML-02/15: mandatory source label, no 'Phase 2 Live' title."""

    def test_offline_labelled(self):
        text = render(meta=make_meta(
            source="OFFLINE TEST DOUBLE (FakeSession) — NOT a live "
                   "measurement"))
        self.assertIn("OFFLINE TEST DOUBLE", text)
        self.assertIn("非實機量測", text)
        self.assertNotIn("Phase 2 Live", text)
        self.assertNotIn("FakeSession", text)

    def test_live_labelled_no_offline_no_address(self):
        text = render()
        self.assertIn("Live 量測（示波器即時擷取）", text)
        self.assertNotIn("OFFLINE TEST DOUBLE", text)
        self.assertNotIn("192.0.2.10", text)  # instrument address stays out

    def test_missing_source_not_claimed_live(self):
        text = render(meta=make_meta(source=None))
        self.assertIn("來源未記錄", text)
        self.assertNotIn("Live 量測", text)


class TestResultTable17(unittest.TestCase):
    """G-HTML-03: 17 rows, per-channel worst from instance_detail."""

    def test_17_rows_in_order(self):
        text = render()
        table = text.split("<h2>結果表</h2>")[1].split("</table>")[0]
        self.assertEqual(table.count("<tr"), 18)  # header + 17
        order = ["tr", "tr(SCL)", "tr(SDA)", "tf", "tf(SCL)", "tf(SDA)"]
        pos = [table.index("<td>%s</td>" % o) for o in order]
        self.assertEqual(pos, sorted(pos))

    def test_per_channel_values(self):
        text = render()
        for cell in ("243.2", "290.0", "1.4", "0.8"):
            self.assertIn("<td>%s</td>" % cell, text)

    def test_worst_rule_is_smallest_margin_not_max(self):
        # tr pool: 25 ns (margin 5, min side) beats 290 ns (margin 10)
        # even though 290 is the maximum value.
        res = make_results()
        res["tr"]["instance_detail"] = [
            {"line": "SCL", "value": 25.0, "t0_us": 1.0, "t1_us": 1.025},
            {"line": "SCL", "value": 290.0, "t0_us": 2.0, "t1_us": 2.290},
            {"line": "SDA", "value": 100.0, "t0_us": 3.0, "t1_us": 3.100},
        ]
        chan = html_report.per_channel_worst(res, ITEMS)
        self.assertEqual(chan["tr(SCL)"]["value"], 25.0)
        self.assertAlmostEqual(chan["tr(SCL)"]["margin"], 5.0)

    def test_combined_equals_worse_channel(self):
        chan = html_report.per_channel_worst(make_results(), ITEMS)
        self.assertEqual(chan["tr(SDA)"]["value"], 290.0)
        self.assertEqual(chan["tf(SDA)"]["value"], 0.77)
        self.assertLess(chan["tf(SDA)"]["margin"],
                        chan["tf(SCL)"]["margin"])

    def test_channel_without_instances_is_na_not_combined(self):
        res = make_results()
        res["tf"]["instance_detail"] = [
            d for d in res["tf"]["instance_detail"]
            if d["line"] == "SCL"]
        chan = html_report.per_channel_worst(res, ITEMS)
        self.assertIsNone(chan["tf(SDA)"]["value"])
        self.assertIsNone(chan["tf(SDA)"]["pass"])
        text = render(results=res)
        self.assertIn("tf(SDA) — n/a", text)
        self.assertIn("本次擷取無 SDA 邊緣實例", text)

    def test_count_stays_13(self):
        text = render()
        self.assertIn("13 項中", text)
        self.assertIn("Pass 11", text)   # tf + tVD;DAT fail
        self.assertIn("Fail 2", text)


class TestFailReason(unittest.TestCase):
    """G-HTML-04 (+01): FAIL reason sentence, both limit sides."""

    def test_min_side_reason(self):
        text = render()
        # tf 0.8 ns below 18.18 ns min, gap 17.4 ns
        self.assertIn("FAIL 原因：量測值 0.8 ns 低於下限 18.18 ns，"
                      "差距 17.4 ns", text)

    def test_max_side_reason(self):
        text = render()
        self.assertIn("FAIL 原因：量測值 2.125 us 超過上限 0.900 us，"
                      "差距 1.225 us", text)

    def test_pass_items_have_no_fail_reason(self):
        text = render()
        detail = text.split("<h3>tLOW — Pass</h3>")[1].split("<h3>")[0]
        self.assertNotIn("FAIL 原因", detail)


class TestExclusions(unittest.TestCase):
    """G-HTML-01/08/10: exclusion section, tBUF n/a prompt."""

    def test_exclusion_counts_presented(self):
        text = render()
        self.assertIn("排除項目註記", text)
        self.assertIn("tVD;ACK 只計 ACK 實例：本次排除 NACK 3 筆"
                      "（ACK 池 n=1）", text)
        self.assertIn("fSCL 報告池排除疑似 clock stretching 週期 3 筆",
                      text)

    def test_split_counts_when_recorded(self):
        res = make_results()
        res["tVD;ACK"].update(excluded_count=5, nack_excluded_count=3,
                              fragment_excluded_count=2)
        text = render(results=res)
        self.assertIn("排除 NACK 3 筆、排除擷取片段實例 2 筆", text)

    def test_tbuf_na_prompt_no_value(self):
        text = render(results=make_results(tbuf_na=True))
        self.assertIn("tBUF：n/a。本次擷取未包含 STOP → 下一個 START，"
                      "無法量測 tBUF，請延長擷取時間", text)
        self.assertIn("<h3>tBUF — n/a</h3>", text)
        self.assertIn("量測值：n/a", text)
        self.assertIn("n/a 1", text)

    def test_tvd_no_start_na_prompt(self):
        # the project owner 2026-12-14 10:42: no START -> tVD n/a with the
        # horizontal-scale prompt in the report.
        res = make_results()
        prompt = ("本次擷取未包含 START，無法量測 tVD，請增加水平"
                  "刻度（延長擷取時間）以擷取更完整的波形後重新量測")
        for item in ("tVD;DAT", "tVD;ACK"):
            res[item] = _result(None, item, status_reason=prompt,
                                na_code="no_start")
        text = render(results=res)
        self.assertIn("tVD;DAT：n/a。" + prompt, text)
        self.assertIn("tVD;ACK：n/a。" + prompt, text)
        self.assertIn("<h3>tVD;DAT — n/a</h3>", text)


class TestTriggerText(unittest.TestCase):
    """G-HTML-05: human-readable trigger, hex, direction as recorded."""

    def test_bus_hex_and_direction(self):
        text = render()
        self.assertIn("Bus Address &amp; Data：位址 0x50，資料 0x17，"
                      "方向 NOCARE", text)
        self.assertNotIn("address7", text)
        self.assertNotIn("{'type'", text)

    def test_direction_not_hardcoded(self):
        meta = make_meta(trigger={"type": "bus", "address7": 80,
                                  "data": [23], "direction": "WRITE"})
        self.assertIn("方向 WRITE", render(meta=meta))

    def test_blank_fields_start_trigger(self):
        meta = make_meta(trigger={"type": "bus", "address7": None,
                                  "data": [], "direction": "NOCARE"})
        self.assertIn("START 條件觸發（未指定位址／資料）",
                      render(meta=meta))

    def test_address_only(self):
        meta = make_meta(trigger={"type": "bus", "address7": 0x79,
                                  "data": [], "direction": "READ"})
        text = render(meta=meta)
        self.assertIn("Bus Address：位址 0x79，方向 READ", text)

    def test_edge_fallback(self):
        meta = make_meta(trigger={"type": "edge",
                                  "detail": "degraded: internal reason"})
        text = render(meta=meta)
        self.assertIn("EDGE 備援觸發（CH1 SCL 上升緣）", text)
        self.assertNotIn("internal reason", text)


class TestLicenceSummary(unittest.TestCase):
    """G-HTML-06: summary + Phase 3 note, no raw LICense:LIST? text."""

    def test_summary_and_phase3_note(self):
        text = render()
        self.assertIn("授權：BW-OPTION、DEMO-LICENCE；Bus 觸發：可用"
                      "（授權來源：DEMO-LICENCE）", text)
        self.assertIn("正式歸屬（是否等同 SUP4-SREMBD）屬 Phase 3 待辦",
                      text)
        self.assertNotIn("Node Locked", text)
        self.assertNotIn("demo unit", text)


class TestExecutionLogPlain(unittest.TestCase):
    """G-HTML-07: no step codes / SCPI / development notes."""

    def test_internal_text_filtered(self):
        log = {"steps": [
            {"step": "0-connect", "status": "done",
             "detail": "resource opened; HEADer 0 set"},
            {"step": "W0'-g2", "status": "passed",
             "detail": "G5-pending: VBArs:APOSition needs live "
                       "verification"},
            {"step": "9-cross-check", "status": "done",
             "detail": "step 7b detail"},
            {"step": "8-acquire", "status": "failed",
             "detail": "not triggered within timeout"},
        ]}
        text = render(execution_log=log)
        self.assertIn("連線 — 完成", text)
        self.assertIn("Bus 觸發可用性確認 — 完成", text)
        self.assertIn("單次擷取 — 失敗（時限內無符合條件的交易，"
                      "請檢查接線", text)
        for banned in ("W0'", "9-cross-check", "VBArs", "HEADer",
                       "needs live verification"):
            self.assertNotIn(banned, text)


class TestUncertaintyFlags(unittest.TestCase):
    """G-HTML-09: flags ride on the tr/tf rows and detail."""

    def test_flag_on_row_and_detail(self):
        unc = {"dt_ns": 16.0, "items": {
            "tr": {"status": "inconclusive", "reason": "raw reason"},
            "tf": {"status": "direction_only", "reason": "raw"}}}
        text = render(sampling_uncertainty=unc)
        table = text.split("<h2>結果表</h2>")[1].split("</table>")[0]
        self.assertIn("Pass（無法確認", table)
        self.assertIn("Fail（方向確定、數值為內插估計", table)
        self.assertIn("取樣不確定度：無法確認", text)
        self.assertNotIn("raw reason", text)


class TestDecodeSummary(unittest.TestCase):
    """G-HTML-13: cross-check status column; offline status mapped."""

    def test_status_column_and_mapping(self):
        text = render()
        self.assertIn("<th>對照狀態</th>", text)
        self.assertIn("未經示波器解碼交叉驗證", text)
        self.assertNotIn("no_scope_decode", text)

    def test_match_status(self):
        rows = [{"packet_id": 0, "address_7bit": 0x50,
                 "address_hex": "50", "rw": "WRITE",
                 "data_hex": "A0 17", "ack_flags": "ACK NACK",
                 "n_bytes": 2, "fail_items": [],
                 "scope_cross_check": "match"}]
        cc = {"python_bytes": 2, "scope_bytes": 2, "bytes_match": True,
              "mismatches": []}
        text = render(decode_rows=rows, cross_check=cc)
        self.assertIn("<td>一致</td>", text)
        self.assertIn("Python 2 位元組 vs 示波器 2 位元組，一致：是；"
                      "不一致：無", text)


class TestHeaderAndAttachments(unittest.TestCase):
    """G-HTML-11/12: capture time only when recorded; file list."""

    def test_capture_time_absent_by_default(self):
        self.assertNotIn("擷取時間：", render())

    def test_capture_time_when_recorded(self):
        text = render(meta=make_meta(capture_time="2026-12-11 17:27:56"))
        self.assertIn("擷取時間：2026-12-11 17:27:56", text)

    def test_attached_files_default(self):
        text = render()
        self.assertIn("隨附檔案", text)
        for fname in ("live_test_report.html", "live_test_result.csv",
                      "live_test_measurements.json",
                      "live_test_decode_table.csv"):
            self.assertIn(fname, text)

    def test_attached_files_explicit(self):
        text = render(attached_files=[("a.json", "數據")])
        self.assertIn("a.json — 數據", text)
        self.assertNotIn("live_test_result.csv", text)


class TestOwner20261214HtmlPoints(unittest.TestCase):
    """the project owner 2026-12-14 (the reviewer suggestions): CSV stays 13 rows, n/a
    value display, capture_time, per-channel zooms."""

    def test_csv_13_rows_na_display(self):
        import csv
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "x_result.csv")
            p1.write_result_csv(path, make_results(tbuf_na=True),
                                ITEMS, "Fm", "x")
            with open(path, encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 13)
        self.assertNotIn("tr(SCL)", [r["Item"] for r in rows])
        tbuf = [r for r in rows if r["Item"] == "tBUF"][0]
        self.assertEqual(tbuf["Measurement value"], "n/a")
        self.assertEqual(tbuf["Margin"], "n/a")
        self.assertEqual(tbuf["Pass/Fail"], "n/a")
        self.assertEqual(tbuf["Max"], "—")  # blank limit unchanged

    def test_html_table_na_display(self):
        text = render(results=make_results(tbuf_na=True))
        table = text.split("<h2>結果表</h2>")[1].split("</table>")[0]
        row = [ln for ln in table.split("<tr")
               if "<td>tBUF</td>" in ln][0]
        self.assertIn("<td>n/a</td><td>n/a</td>", row)
        self.assertIn("本次擷取未包含 STOP", text)  # prompt kept

    def test_capture_time_with_timezone_shown(self):
        text = render(meta=make_meta(
            capture_time="2026-12-14T09:35:57+08:00"))
        self.assertIn("擷取時間：2026-12-14T09:35:57+08:00", text)

    def test_per_channel_zoom_pngs_generated(self):
        import numpy as np
        import cursors
        results = make_results()
        detail = {"worst_cases": {}}
        for item in p1.TABLE11_ORDER:
            w = results[item]["worst"]
            detail["worst_cases"][item] = {
                "line": w["line"], "time_us": w["instance_time_us"],
                "value": results[item]["value"],
                "median": results[item]["median"],
                "margin": results[item]["margin"],
                "t_lo_us": w["instance_t_lo_us"],
                "t_hi_us": w["instance_t_hi_us"]}
        t = np.arange(-2e-6, 12e-6, 1e-8)
        scl = np.where((t * 1e6) % 2 < 1, 0.2, 4.8)
        sda = np.where((t * 1e6) % 3 < 1.5, 0.2, 4.8)
        with tempfile.TemporaryDirectory() as td:
            zooms = cursors.worst_zoom_pngs(
                t, scl, sda, 5.0, results, detail, td, "live_test")
            for label in ("tr(SCL)", "tr(SDA)", "tf(SCL)", "tf(SDA)"):
                self.assertIn(label, zooms)
                self.assertTrue(os.path.isfile(zooms[label]))
                self.assertTrue(zooms[label].endswith(
                    "live_test_zoom_%s.png" % label))
            # channel zooms embed in HTML + attached list
            text = render(zoom_pngs=zooms)
        for label in ("tr(SCL)", "tr(SDA)", "tf(SCL)", "tf(SDA)"):
            section = text.split("<h3>%s —" % label)[1].split("<h3>")[0]
            self.assertIn("data:image/png;base64,", section)
            self.assertNotIn("無截圖", section)
            self.assertIn("live_test_zoom_%s.png" % label, text)


if __name__ == "__main__":
    unittest.main()
