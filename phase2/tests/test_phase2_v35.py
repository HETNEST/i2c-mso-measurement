#!/usr/bin/env python3
"""v35 tests (Developer, 2026-12-23): HTML report redesign.

Maintainer rulings covered (all four per proposal recommendation):
  1. Result table is the 13 combined rows; tr/tf per-channel
     worst values live in the table note.
  2. Worst-instance details move to the appendix.
  3. Exclusion note moves to the appendix, two lines, rules
     only (pool/excluded counts stay in the JSON).
  4. Software version stays as footer small print.
Layout: title + subtitle -> verdict banner -> 5-row
conditions -> 13-row results -> waveform -> Decode ->
appendix (worst details, exclusion note) -> footer.
Guardrails retained compactly: values/verdicts, limits
source, included X/13, custom-spec marking, dt degradation,
OFFLINE TEST DOUBLE. Development detail never renders.
Verifier findings: L1 old i18n entry deleted; L2 old
verification_status=unverified + MDO34 re-judged against the
current capability table (no unverified label).
English scan extended over the new layout (custom subset,
offline, dt warning, uncertainty, statistics, may-differ
footer): no CJK/fullwidth outside user data.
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
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1  # noqa: E402
import gui_model  # noqa: E402
import html_report  # noqa: E402
import i18n  # noqa: E402
import spec_profiles as sp  # noqa: E402

CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\uff00-\uffef\u3000-\u303f]")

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
    judge_lo = None if item == "fSCL" else lo
    passed, margin = p1.judge(value, judge_lo, hi)
    result = {
        "value": value, "margin": margin, "pass": passed,
        "n": 1 if value is not None else 0, "median": value,
        "instances": [value] if value is not None else [],
        "instance_detail": [], "per_line": None,
        "min_lim": judge_lo, "max_lim": hi,
        "worst": ({"line": worst_line,
                   "instance_time_us": 10.0,
                   "instance_value": value,
                   "instance_t_lo_us": 9.9,
                   "instance_t_hi_us": 10.1}
                  if value is not None else None),
        "status_reason": None}
    result.update(extra)
    return result


def make_results(tbuf_na=False):
    results = {
        "fSCL": _result(207.3, "fSCL", excluded_count=3),
        "tHD;STA": _result(2.499, "tHD;STA"),
        "tLOW": _result(2.394, "tLOW"),
        "tHIGH": _result(2.186, "tHIGH"),
        "tSU;STA": _result(2.193, "tSU;STA"),
        "tHD;DAT": _result(0.119, "tHD;DAT"),
        "tSU;DAT": _result(1231.6, "tSU;DAT"),
        "tSU;STO": _result(2.506, "tSU;STO"),
        "tVD;DAT": _result(2.125, "tVD;DAT"),
        "tVD;ACK": _result(0.130, "tVD;ACK", excluded_count=3,
                           nack_excluded_count=2,
                           fragment_excluded_count=1),
    }
    if tbuf_na:
        results["tBUF"] = _result(
            None, "tBUF",
            status_reason=("本次擷取未包含 STOP → 下一個 START，"
                           "無法量測 tBUF，請延長擷取時間或擷取"
                           "含兩次交易的波形後重新量測"))
    else:
        results["tBUF"] = _result(260.106, "tBUF")
    results["tr"] = _result(290.0, "tr", worst_line="SDA",
                            instance_detail=[
        {"line": "SCL", "value": 243.2, "t0_us": 2.0, "t1_us": 2.243},
        {"line": "SDA", "value": 290.0, "t0_us": 4.0, "t1_us": 4.290}])
    results["tf"] = _result(0.77, "tf", worst_line="SDA",
                            instance_detail=[
        {"line": "SCL", "value": 1.36, "t0_us": 6.0, "t1_us": 5.999},
        {"line": "SDA", "value": 0.77, "t0_us": 8.0, "t1_us": 7.999}])
    return results


def make_meta(**over):
    meta = {
        "model": "MSO24", "firmware": "2.30.14",
        "serial": "C000001", "verification_status": "verified",
        "licenses": ["DEMO-LICENCE"],
        "licenses_raw": '"DEMO-LICENCE:License; Node Locked"',
        "bus_trigger": True, "trigger_license_source": "DEMO-LICENCE",
        "probe_ch1": '"C1";"TPP1000"',
        "probe_ch2": '"C2";"TPP1000"',
        "decode_threshold_v": 2.5, "dt_ns": 0.8,
        "timebase_s_per_div": 4e-5, "record_length": 500000,
        "samplerate_hz": 1.25e9,
        "capture_time": "2026-12-23 12:48:41",
        "capture_window": {
            "requested_window_us": 400, "degraded": True,
            "actual_record_length": 500000,
            "target_record_length": 625000,
            "actual_dt_ns": 0.8, "target_dt_ns": 0.64},
        "channel_bandwidth": {
            "requested": "20mhz",
            "ch1": {"readback_hz": 20.0e6},
            "ch2": {"readback_hz": 20.0e6}},
        "connection": {
            "protocol": "VXI-11", "interface": "LAN",
            "actual_resource": "TCPIP0::192.0.2.1::inst0::INSTR",
            "fallback": True,
            "fallback_reason": "HiSLIP 連不上 fallback 長文"},
        "trigger": {"type": "bus", "address7": 80,
                    "data": [23], "direction": "NOCARE"},
        "source": "LIVE (VISA TCPIP0::192.0.2.1::inst0::INSTR)"}
    meta.update(over)
    return meta


def render(results=None, meta=None, items=None, **kw):
    results = results if results is not None else make_results()
    meta = meta if meta is not None else make_meta()
    items = items if items is not None else ITEMS
    packets = kw.pop("packets", [{
        "packet_id": 0, "t_start_us": 0.0, "t_stop_us": 100.0,
        "address_7bit": 0x50, "rw": "WRITE",
        "bytes": [{"value": 0xA0}, {"value": 0x17}]}])
    decode_rows = kw.pop("decode_rows", [{
        "packet_id": 0, "index": 1, "t_start_us": 0.0,
        "address_7bit": 0x50, "address_hex": "50",
        "rw": "WRITE", "data_hex": "A0 17",
        "ack_flags": "ACK ACK", "error": "",
        "n_bytes": 2, "fail_items": ["tVD;DAT"],
        "scope_cross_check": "no_scope_decode"}])
    trace = kw.pop("traceability", {
        "tVD;DAT": {"worst_packet_id": 0,
                    "packet_address_7bit": 0x50,
                    "packet_data_summary": "A0 17",
                    "worst_ack": "ACK", "note": None}})
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "report.html")
        html_report.generate_html_report(
            out, "capture_x", results, {}, items, "Fm", 5.0,
            meta, trace, packets, decode_rows, {}, **kw)
        with open(out, encoding="utf-8") as f:
            return f.read()


class V35TestCase(unittest.TestCase):
    def setUp(self):
        self._language = i18n.get_language()
        i18n.set_language("zh")

    def tearDown(self):
        i18n.set_language(self._language)


class TestLayoutAndGuardrails(V35TestCase):
    def test_section_order(self):
        text = render(results=make_results(tbuf_na=True))
        markers = ["<h1>", 'class="banner', "<h2>量測條件</h2>",
                   '<h2 id="results">', "<h2>Decode</h2>",
                   "<h2>附錄</h2>", "<h3>Worst 實例詳情</h3>",
                   "<h3>排除項目註記</h3>", "<footer>"]
        pos = [text.index(m) for m in markers]
        self.assertEqual(pos, sorted(pos))

    def test_subtitle_banner_conditions(self):
        text = render(results=make_results(tbuf_na=True))
        self.assertIn("Tektronix MSO24（序號 C000001） · "
                      "2026-12-23 12:48:41 · Fm 模式 · VDD 5.00 V",
                      text)
        self.assertIn("13 項中 Fail 2 項（Pass 10／n/a 1）", text)
        self.assertIn("本次報告包含 13/13 項", text)
        meta_table = text.split('<table class="meta">')[1] \
            .split("</table>")[0]
        self.assertEqual(meta_table.count("<tr>"), 5)
        self.assertIn("Tektronix MSO24，韌體 2.30.14，"
                      "序號 C000001（LAN 連線）", meta_table)
        self.assertIn("CH1 = SCL（TPP1000，序號 C1）、"
                      "CH2 = SDA（TPP1000，序號 C2）；"
                      "頻寬限制 20 MHz", meta_table)
        self.assertIn("400 µs 窗口", meta_table)
        self.assertIn('<span class="warn">※ 警告：記錄長度上限'
                      '使取樣間隔退化</span>（實際 500,000 點，'
                      '目標 625,000 點；實際 dt 0.8 ns，'
                      '目標 0.64 ns）', meta_table)
        self.assertIn("I2C Bus：位址 0x50，資料 0x17", meta_table)
        self.assertIn("UM10204 Rev. 7.0 Table 11（Fm 模式）；"
                      "限值來源：UM10204 Table 11 official 限值；"
                      "量測位準 0.3／0.7×VDD（1.50／3.50 V）",
                      meta_table)

    def test_no_development_detail(self):
        text = render(
            results=make_results(tbuf_na=True),
            execution_log={"steps": [
                {"step": "0-connect", "status": "done",
                 "detail": "resource opened"}]},
            cross_check={"python_bytes": 2, "scope_bytes": 2,
                         "bytes_match": True, "mismatches": []})
        for banned in ("phase2-html", "frozen_table11",
                       "i2c_profile_v2.json", "schema",
                       "DEMO-LICENCE", "授權", "未查驗", "探棒校準",
                       "校準狀態未記錄", "TCPIP0", "192.0.2.1",
                       "fallback", "池 n=", "排除 NACK 2",
                       "執行紀錄", "判定總覽", "對照狀態",
                       "未經示波器解碼交叉驗證", "O1 記錄",
                       "I2C automated measurement",
                       "擷取名稱", "capture_x_report",
                       "Cb、VnL、VnH", "代表機型"):
            self.assertNotIn(banned, text, banned)
        # Footer version small print retained (ruling 4).
        self.assertIn("I2C 電氣量測 v37.17</footer>", text)
        self.assertIn("隨附檔案：capture_x_result.csv、"
                      "capture_x_measurements.json、"
                      "capture_x_decode_table.csv", text)

    def test_connection_labels_only(self):
        cases = [
            ({"protocol": "USB",
              "actual_resource": "USB0::0x0699::C1::INSTR"},
             "（USB 連線）"),
            ({"protocol": "HiSLIP", "interface": "LAN",
              "actual_resource": "TCPIP0::192.0.2.1::hislip0::INSTR"},
             "（HiSLIP 連線）"),
            ({"path": "LAN (VXI-11)",
              "actual_resource": "TCPIP0::192.0.2.1::inst0::INSTR"},
             "（LAN 連線）"),
        ]
        for conn, label in cases:
            text = render(meta=make_meta(connection=conn))
            self.assertIn(label, text, conn)
            self.assertNotIn("::INSTR", text)

    def test_offline_label_subtitle_and_banner(self):
        text = render(meta=make_meta(
            source="OFFLINE TEST DOUBLE (file)",
            channel_bandwidth={"requested": "offline"},
            capture_time=None))
        self.assertEqual(
            text.count("離線測試替身 OFFLINE TEST DOUBLE"), 2)
        self.assertIn("頻寬限制 不適用（離線檔案）", text)


class TestVerifierFindings(V35TestCase):
    def test_l1_old_i18n_entry_deleted(self):
        self.assertNotIn(
            "html_report.series_verified_on_real_hardware_"
            "representative_models", i18n.STRINGS)

    def test_l2_old_unverified_mdo34_rejudged(self):
        meta = make_meta(model="MDO34",
                         verification_status="unverified")
        text = render(meta=meta)
        self.assertIn("Tektronix MDO34", text)
        self.assertNotIn("尚未實機驗證", text)
        self.assertIsNone(gui_model.result_unverified_notice(meta))
        # Unknown model keeps the recorded label.
        meta2 = make_meta(model="DPO99",
                          verification_status="unverified")
        self.assertIn("尚未實機驗證", render(meta=meta2))
        self.assertIsNotNone(
            gui_model.result_unverified_notice(meta2))


class TestEnglishScanExtended(V35TestCase):
    def assertNoCjk(self, text, label):
        bad = CJK_RE.findall(text)
        self.assertEqual(bad, [], "%s: %r" % (label, bad[:10]))

    def test_english_new_layout_no_cjk(self):
        i18n.set_language("en")
        stats = {item: {"n": 3, "mean": 1.0, "std": 0.1,
                        "min": 0.9, "max": 1.1}
                 for item in ITEMS}
        text = render(
            results=make_results(tbuf_na=True),
            execution_log={"steps": [
                {"step": "8-acquire", "status": "failed",
                 "detail": "not triggered"}]},
            cross_check={"python_bytes": 2, "scope_bytes": 2,
                         "bytes_match": True, "mismatches": []},
            sampling_uncertainty={
                "dt_ns": 0.8,
                "items": {"tr": {"status": "inconclusive"},
                          "tf": {"status": "direction_only"}}},
            statistics=stats,
            cross_capture_worst={
                "tLOW": {"capture": "cap1", "value": 2.394,
                         "instance_time_us": 10.0,
                         "margin": 1.094}},
            attached_files=[
                ("a.csv", html_report.ATTACHED_CSV_MAY_DIFFER),
                ("a.json",
                 html_report.ATTACHED_JSON_MAY_DIFFER)],
            custom_fields={"customer": "Customer A",
                           "dut_id": "DUT-1"})
        self.assertIn('<html lang="en">', text)
        self.assertIn("This report includes 13/13 items", text)
        self.assertIn("tr per channel: SCL 243.2 ns, SDA 290.0 ns",
                      text)
        self.assertIn("Appendix", text)
        self.assertIn("Exclusion notes", text)
        self.assertIn("may differ from this report", text)
        self.assertIn("I2C Electrical Measurement v37.17</footer>",
                      text)
        self.assertNoCjk(text, "English v35 layout")

    def test_english_custom_subset_offline_no_cjk(self):
        i18n.set_language("en")
        reg = sp.apply_limit_edit(
            sp.original_registry(), "tLOW", "Fm", 1.5, None, 5.0)
        info = sp.spec_info("Customer A", True, reg, "Fm", 5.0)
        chosen = [i for i in p1.item_order()
                  if i not in ("tf", "tBUF")]
        results, _detail = sp.rejudge(
            make_results(), {}, reg, "Fm", 5.0)
        text = render(
            results=results,
            meta=make_meta(
                source="OFFLINE TEST DOUBLE (file)",
                channel_bandwidth={"requested": "offline"}),
            items=sp.items_for(reg, 5.0, "Fm"),
            spec_info=info, included_items=chosen,
            packets=[], decode_rows=[], traceability={})
        self.assertIn("OFFLINE TEST DOUBLE", text)
        self.assertIn("This report includes 11/13 items", text)
        self.assertIn("not included: tf, tBUF", text)
        self.assertIn("Custom spec: Customer A", text)
        self.assertIn("0 Packets Decoded", text)
        self.assertNoCjk(text, "English custom subset")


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
