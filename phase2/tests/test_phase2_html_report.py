#!/usr/bin/env python3
"""
HTML report gap tests (Developer, 2026-12-13) — PM outline
files/phase2-html-report-outline-2026-12-11.md §8, G-HTML-01..13/15
(14 statistics unchanged, covered by test_phase2_stage2_3).

Synthetic in-memory fixtures only: no waveform, no instrument.

v35 (Maintainer 2026-12-23 HTML redesign): assertions updated for
the compact customer layout -- 13-row result table with
per-channel tr/tf values in the table note, verdict banner
absorbing the summary, 5-row conditions table, Decode table
without cross-check column, worst details + two-line
exclusion note in the appendix, footer attached names +
version, and development detail (licence, execution log,
pool/excluded counts, profile/schema, frozen-spec id)
removed from the report.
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
                             'internal demo unit software license; '
                             'Node Locked"'),
            "bus_trigger": True, "trigger_license_source": "DEMO-LICENCE",
            "probe_ch1": '"C081545";"TPP1000"',
            "probe_ch2": '"C081550";"TPP1000"',
            "decode_threshold_v": 2.5, "dt_ns": 0.64,
            "timebase_s_per_div": 1e-4, "record_length": 1562500,
            "samplerate_hz": 1.5625e9,
            "trigger": {"type": "bus", "address7": 80, "data": [23],
                        "direction": "NOCARE"},
            "source": "LIVE (VISA TCPIP::10.0.0.1::INSTR)"}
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
        # v35: live source is shown as connection type only
        # (LAN from the recorded resource), never the address.
        text = render()
        self.assertIn("（LAN 連線）", text)
        self.assertNotIn("OFFLINE TEST DOUBLE", text)
        self.assertNotIn("10.0.0.1", text)  # instrument address stays out
        self.assertNotIn("TCPIP", text)

    def test_missing_source_not_claimed_live(self):
        text = render(meta=make_meta(source=None))
        self.assertIn("來源未記錄", text)
        self.assertNotIn("Live 量測", text)


class TestResultTable13(unittest.TestCase):
    """v35 (Maintainer ruling 1): 13 combined rows; per-channel
    tr/tf worst values move to the table note."""

    def test_13_rows_in_order(self):
        text = render()
        table = text.split('<h2 id="results">結果表</h2>')[1].split("</table>")[0]
        self.assertEqual(table.count("<tr"), 14)  # header + 13
        self.assertNotIn("tr(SCL)", table)
        self.assertNotIn("tf(SDA)", table)
        order = ["fSCL", "tr", "tf", "tVD;ACK"]
        pos = [table.index('><b>%s</b></a>' % o) for o in order]
        self.assertEqual(pos, sorted(pos))

    def test_per_channel_values_in_table_note(self):
        text = render()
        self.assertIn("tr 分通道：SCL 243.2 ns、SDA 290.0 ns", text)
        self.assertIn("tf 分通道：SCL 1.4 ns、SDA 0.8 ns", text)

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
        # v35: table note shows the channel as n/a, never the
        # combined value substituted for it.
        self.assertIn("tf 分通道：SCL 1.4 ns、SDA n/a", text)

    def test_count_stays_13(self):
        text = render()
        self.assertIn("13 項中 Fail 2 項（Pass 11／n/a 0）", text)
        self.assertIn("本次報告包含 13/13 項", text)


class TestFailReason(unittest.TestCase):
    """G-HTML-04 (+01): FAIL reason sentence, both limit sides."""

    def test_min_side_reason(self):
        text = render()
        # tf 0.8 ns below 18.18 ns min, gap 17.4 ns
        self.assertIn("FAIL 原因：量測值 0.8 ns 低於下限 18.18 ns，"
                      "差距 17.4 ns", text)

    def test_max_side_reason(self):
        text = render()
        self.assertIn("FAIL 原因：量測值 2.125 µs 超過上限 0.900 µs，"
                      "差距 1.225 µs", text)

    def test_pass_items_have_no_fail_reason(self):
        text = render()
        detail = text.split("<h3>tLOW — Pass</h3>")[1].split("<h3>")[0]
        self.assertNotIn("FAIL 原因", detail)


class TestExclusions(unittest.TestCase):
    """G-HTML-01/08/10: exclusion section, tBUF n/a prompt."""

    def test_exclusion_note_two_lines_no_counts(self):
        # v35 (Maintainer ruling 3): appendix note, rules only --
        # pool/excluded counts stay in the JSON.
        text = render()
        appendix = text.split("<h2>附錄</h2>")[1]
        self.assertIn("排除項目註記", appendix)
        self.assertIn("tVD;ACK 只計 ACK 實例，NACK 與擷取片段"
                      "實例不計入判定", appendix)
        self.assertIn("fSCL 排除疑似 clock stretching 週期", appendix)
        self.assertIn("完整實例與排除數據保留於 measurements JSON",
                      appendix)
        for banned in ("池 n=", "排除 NACK 3", "3 筆"):
            self.assertNotIn(banned, text)

    def test_split_counts_when_recorded(self):
        res = make_results()
        res["tVD;ACK"].update(excluded_count=5, nack_excluded_count=3,
                              fragment_excluded_count=2)
        text = render(results=res)
        self.assertIn("tVD;ACK 只計 ACK 實例", text)
        self.assertNotIn("排除 NACK 3", text)

    def test_tbuf_na_prompt_no_value(self):
        text = render(results=make_results(tbuf_na=True))
        self.assertIn("tBUF：n/a。本次擷取未包含 STOP → 下一個 START，"
                      "無法量測 tBUF，請延長擷取時間", text)
        self.assertIn("<h3>tBUF — n/a</h3>", text)
        self.assertIn("量測值：n/a", text)
        self.assertIn("n/a 1", text)

    def test_tvd_no_start_na_prompt(self):
        # Maintainer 2026-12-14 10:42: no START -> tVD n/a with the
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
        # v35: compact "I2C Bus：位址…,資料…"; NOCARE omitted.
        text = render()
        self.assertIn("I2C Bus：位址 0x50，資料 0x17", text)
        self.assertNotIn("NOCARE", text)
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
        self.assertIn("I2C Bus：位址 0x79，方向 READ", text)

    def test_edge_fallback(self):
        meta = make_meta(trigger={"type": "edge",
                                  "detail": "degraded: internal reason"})
        text = render(meta=meta)
        self.assertIn("Edge 觸發（CH1 SCL 上升緣）", text)
        self.assertNotIn("internal reason", text)


class TestLicenceRemoved(unittest.TestCase):
    """v35: licence state is development detail and never
    reaches the customer report (data stays in JSON)."""

    def test_no_licence_text(self):
        text = render()
        for banned in ("授權", "BW-OPTION", "DEMO-LICENCE", "SUP4-SREMBD",
                       "Node Locked", "internal demo unit",
                       "Phase 3"):
            self.assertNotIn(banned, text)


class TestExecutionLogRemoved(unittest.TestCase):
    """v35: the execution log is not rendered at all."""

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
        for banned in ("執行紀錄", "連線 — 完成", "W0'",
                       "9-cross-check", "VBArs", "HEADer",
                       "needs live verification"):
            self.assertNotIn(banned, text)


class TestUncertaintyFlags(unittest.TestCase):
    """v36 (Maintainer ruling): verdict cell plain Pass/Fail; the
    sampling note lives in the appendix in customer wording.
    Internal status names stay in the JSON, never print."""

    def test_plain_verdict_and_appendix_note(self):
        unc = {"dt_ns": 16.0, "items": {
            "tr": {"status": "inconclusive", "reason": "raw reason"},
            "tf": {"status": "direction_only", "reason": "raw"}}}
        text = render(meta=make_meta(dt_ns=16.0),
                      sampling_uncertainty=unc)
        table = text.split('<h2 id="results">結果表</h2>')[1].split("</table>")[0]
        self.assertIn('<td class="pass">Pass</td>', table)
        self.assertIn('<td class="failtxt">Fail</td>', table)
        for banned in ("方向確定", "內插估計", "無法確認",
                       "direction_only", "inconclusive"):
            self.assertNotIn(banned, table)
            self.assertNotIn(banned, text)
        appendix = text.split("<h2>附錄</h2>")[1]
        self.assertIn("取樣說明：tf：邊緣快於取樣間隔"
                      "（取樣間隔 16 ns）", appendix)
        self.assertIn("Fail 判定不受影響", appendix)
        self.assertIn("取樣說明：tr：", appendix)
        self.assertIn("建議提高取樣率後重測", appendix)
        self.assertNotIn("raw reason", text)


class TestDecodeTable(unittest.TestCase):
    """v35: scope-style Decode table, no cross-check column
    or cross-verification state in the customer report."""

    def test_no_cross_check_column(self):
        text = render()
        self.assertIn("<h2>Decode</h2>", text)
        self.assertIn("<th>Error</th>", text)
        self.assertIn("1 Packets Decoded", text)
        for banned in ("對照狀態", "未經示波器解碼交叉驗證",
                       "no_scope_decode", "Fail 相關交易",
                       "含非預期 NACK"):
            self.assertNotIn(banned, text)

    def test_match_status(self):
        rows = [{"packet_id": 0, "address_7bit": 0x50,
                 "address_hex": "50", "rw": "WRITE",
                 "data_hex": "A0 17", "ack_flags": "ACK NACK",
                 "n_bytes": 2, "fail_items": [],
                 "scope_cross_check": "match"}]
        cc = {"python_bytes": 2, "scope_bytes": 2, "bytes_match": True,
              "mismatches": []}
        text = render(decode_rows=rows, cross_check=cc)
        self.assertNotIn("事件表對照", text)
        self.assertNotIn("Python 2 位元組", text)


class TestHeaderAndAttachments(unittest.TestCase):
    """G-HTML-11/12: capture time only when recorded; file list."""

    def test_capture_time_absent_by_default(self):
        self.assertNotIn("擷取時間：", render())

    def test_capture_time_when_recorded(self):
        # v35: capture date rides in the subtitle line.
        text = render(meta=make_meta(capture_time="2026-12-11 17:27:56"))
        self.assertIn("2026-12-11 17:27:56", text.split("</div>")[0])

    def test_attached_files_default(self):
        # v35: footer one line -- attached names + version;
        # the report file itself is not listed.
        text = render()
        self.assertIn("隨附檔案：live_test_result.csv、"
                      "live_test_measurements.json、"
                      "live_test_decode_table.csv", text)
        self.assertIn("I2C 電氣量測 v37.17</footer>", text)
        self.assertNotIn("live_test_report.html", text)

    def test_attached_files_explicit(self):
        text = render(attached_files=[("a.json", "數據")])
        self.assertIn("隨附檔案：a.json", text)
        self.assertNotIn("live_test_result.csv", text)


class TestMaintainer20261214HtmlPoints(unittest.TestCase):
    """Maintainer 2026-12-14 (Verifier suggestions): CSV stays 13 rows, n/a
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
        table = text.split('<h2 id="results">結果表</h2>')[1].split("</table>")[0]
        row = [ln for ln in table.split("<tr")
               if '>tBUF</b></a>' in ln][0]
        self.assertIn("<td><b>n/a</b></td><td>n/a</td>", row)
        self.assertIn("本次擷取未包含 STOP", text)  # prompt kept

    def test_capture_time_with_timezone_shown(self):
        text = render(meta=make_meta(
            capture_time="2026-12-14T09:35:57+08:00"))
        self.assertIn("2026-12-14 09:35:57+08:00", text)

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
            text = render(zoom_pngs=zooms)
        # v35: appendix details are the 13 combined items;
        # per-channel zooms are not separate sections and
        # embedded zoom names stay out of the footer.
        section = text.split("<h3>tr —")[1].split("<h3>")[0]
        self.assertIn("data:image/png;base64,", section)
        self.assertNotIn('id="detail-tr-SCL"', text)
        self.assertNotIn("live_test_zoom_tr(SCL).png", text)


def make_all_pass(tbuf_na=False):
    res = make_results(tbuf_na=tbuf_na)
    res["tVD;DAT"] = _result(0.5, "tVD;DAT")
    tf_detail = [
        {"line": "SCL", "value": 100.0, "t0_us": 5.0, "t1_us": 4.9},
        {"line": "SDA", "value": 110.0, "t0_us": 6.0, "t1_us": 5.9},
    ]
    res["tf"] = _result(110.0, "tf", worst_line="SDA",
                        instance_detail=tf_detail)
    return res


class TestHtmlBatch1A1A2A3A4A7(unittest.TestCase):
    """Maintainer 2026-12-18 batch 1 (proposal A1/A2/A3/A4/A7):
    presentation only — banner, anchors, print CSS, conditions
    fields, detail inequality. No Margin % (A5) / Logo (A6)."""

    def test_a1_banner_fail(self):
        text = render()  # tf + tVD;DAT fail
        self.assertIn('<div class="banner banner-fail">'
                      '<div class="verdict">FAIL</div>', text)
        self.assertIn("13 項中 Fail 2 項（Pass 11／n/a 0）", text)

    def test_a1_banner_all_pass(self):
        text = render(results=make_all_pass())
        self.assertIn('<div class="banner banner-pass">'
                      '<div class="verdict">PASS</div>', text)
        self.assertIn("13 項全部通過", text)

    def test_a1_banner_pass_with_na_not_masked(self):
        text = render(results=make_all_pass(tbuf_na=True))
        self.assertIn('<div class="banner banner-pass-na">'
                      '<div class="verdict">PASS（n/a 1 項）</div>',
                      text)
        self.assertIn("n/a 1 項未判定", text)
        self.assertNotIn("<p>全部通過。</p>", text)

    def test_a1_banner_all_na_never_pass(self):
        res = {item: _result(None, item) for item in ITEMS}
        text = render(results=res)
        self.assertIn("banner-na", text)
        self.assertIn('<div class="verdict">n/a（未判定）</div>', text)

    def test_a2_anchor_navigation(self):
        # v35: banner absorbs the summary; 13 appendix details
        # (Maintainer ruling 2), each linking back to the table.
        text = render()
        self.assertNotIn("判定總覽", text)
        self.assertIn('<h2 id="results">結果表</h2>', text)
        self.assertIn('<a href="#detail-tVD-DAT">tVD;DAT</a>', text)
        self.assertIn('<a href="#detail-tr"><b>tr</b></a>', text)
        self.assertIn('<section class="detail" id="detail-tHD-STA">',
                      text)
        appendix = text.split("<h2>附錄</h2>")[1]
        self.assertIn("Worst 實例詳情", appendix)
        self.assertEqual(text.count('class="detail"'), 13)
        self.assertEqual(text.count("回結果表</a>"), 13)
        ids = [ln.split('id="')[1].split('"')[0]
               for ln in text.splitlines() if 'class="detail"' in ln]
        self.assertEqual(len(ids), len(set(ids)))

    def test_a3_print_css(self):
        text = render()
        self.assertIn("@media print{", text)
        self.assertIn(".nav{display:none}", text)
        self.assertIn("thead{display:table-header-group}", text)
        self.assertIn("section.detail{break-inside:avoid}", text)
        self.assertIn("<thead><tr><th>Item</th>", text)
        # verdict readable without colour: text + border style
        self.assertIn(".banner-fail{border-color:#b00000;"
                      "border-style:double;", text)

    def test_a4_conditions_compact_5_rows(self):
        # v35: 5-row conditions table; limits source retained,
        # profile/schema/frozen id/scope exclusions removed.
        text = render()
        meta_table = text.split('<table class="meta">')[1] \
            .split("</table>")[0]
        self.assertEqual(meta_table.count("<tr>"), 5)
        for label in ("儀器", "通道", "擷取", "觸發", "標準"):
            self.assertIn("<td>%s</td>" % label, meta_table)
        self.assertIn("限值來源：UM10204 Table 11 official 限值", text)
        self.assertIn("量測位準 0.3／0.7×VDD（1.50／3.50 V）", text)
        for banned in ("探棒校準", "未查驗", "i2c_profile_v2.json",
                       "schema", "frozen_table11", "Cb、VnL、VnH",
                       "phase2-html"):
            self.assertNotIn(banned, text)

    def test_a4_calibration_not_in_report(self):
        # v35: probe calibration state is not customer copy,
        # even when recorded (JSON keeps it).
        meta = make_meta(probe_ch1_calibration="atten 已校準",
                         probe_calibration={"ch2": "skew 已校準"})
        text = render(meta=meta)
        self.assertNotIn("已校準", text)
        self.assertIn("TPP1000，序號 C081545", text)

    def test_a4_generated_time_has_utc_offset(self):
        text = render(meta=make_meta(
            capture_time="2026-12-11 17:27:56"))
        self.assertRegex(
            text, r"報告產生：\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
                  r" \(UTC[+-]\d{2}:\d{2}\)")
        self.assertIn("2026-12-11 17:27:56", text)

    def test_a7_pass_limits_inequality(self):
        text = render()
        self.assertIn("Pass Limits：0.600 µs &lt;= VALUE", text)
        self.assertIn("Pass Limits：VALUE &lt;= 0.900 µs", text)
        self.assertIn("Pass Limits：20.00 ns &lt;= VALUE "
                      "&lt;= 300.00 ns", text)
        # fSCL judged with no lower limit (min 0 = blank side)
        self.assertIn("Pass Limits：VALUE &lt;= 400 kHz", text)
        self.assertEqual(text.count("Pass Limits："), 13)

    def test_no_a5_a6(self):
        text = render()
        self.assertNotIn("Margin %", text)
        self.assertNotIn("Warning", text)
        self.assertNotIn("Logo", text)


class TestDecodeSrStrip(unittest.TestCase):
    """v33 (Maintainer 2026-12-23, supersedes Verifier F2 merged row):
    Write 0x50 17 + Sr + Read 0x50 3E renders as TWO
    transaction rows (50:Write / 17, 50:Read / 3E),
    Ack "--" both (normal end-of-read NACK, not red, not in
    the unexpected-NACK list), "2 Packets Decoded"."""

    def _render_sr(self):
        rows = [
            {"packet_id": 0, "index": 1, "segment_index": 0,
             "t_start_us": -86.04604, "address": 0x50,
             "address_bits": 7, "address_7bit": 0x50,
             "address_hex": "50", "address_byte": "A0",
             "rw": "WRITE", "data_hex": "A0 17",
             "ack_flags": "ACK ACK", "error": "",
             "n_bytes": 2, "fail_items": ["tVD;DAT"],
             "scope_cross_check": "no_scope_decode"},
            {"packet_id": 0, "index": 2, "segment_index": 1,
             "t_start_us": 12.10372, "address": 0x50,
             "address_bits": 7, "address_7bit": 0x50,
             "address_hex": "50", "address_byte": "A1",
             "rw": "READ", "data_hex": "A1 3E",
             "ack_flags": "ACK NACK", "error": "",
             "n_bytes": 2, "fail_items": [],
             "scope_cross_check": "no_scope_decode"}]
        packets = [{
            "packet_id": 0, "t_start_us": -86.04604,
            "t_stop_us": 100.0, "address_7bit": 0x50,
            "address": 0x50, "address_bits": 7, "rw": "WRITE",
            "bytes": [{"value": b}
                      for b in (0xA0, 0x17, 0xA1, 0x3E)],
            "segments": [
                {"t_start_us": -86.04604,
                 "byte_index_start": 0,
                 "address_byte_indexes": [0]},
                {"t_start_us": 12.10372,
                 "byte_index_start": 2,
                 "address_byte_indexes": [2]}]}]
        trace = {"tVD;DAT": {
            "worst_packet_id": 0, "packet_address_7bit": 0x50,
            "packet_data_summary": "A0 17 A1 3E",
            "worst_ack": "ACK", "note": None}}
        return render(packets=packets, decode_rows=rows,
                      traceability=trace)

    def test_sr_two_transaction_rows(self):
        text = self._render_sr()
        self.assertIn("2 Packets Decoded", text)
        self.assertIn(">50</span>", text)  # v37.8 segment spans
        self.assertIn(">Write</span>", text)
        self.assertIn(">Read</span>", text)
        self.assertIn("<td>-86.04604µs</td>", text)
        self.assertIn("<td>12.10372µs</td>", text)
        self.assertIn(">17</span>", text)
        self.assertIn(">3E</span>", text)
        # No merged row, no red row (normal read NACK).
        self.assertNotIn("17 3E</td>", text)
        self.assertNotIn("A0 17 A1 3E", text)
        decode_section = text.split("<h2>Decode</h2>")[1] \
            .split("<h2>附錄</h2>")[0]
        self.assertNotIn('class="failtxt"', decode_section)
        # v35 traceability by Decode Index with that
        # transaction's data only (no repeated 17 3E).
        self.assertIn("所屬交易 Index 1（50:Write，資料 17", text)
        self.assertNotIn("資料 17 3E", text)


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
