#!/usr/bin/env python3
"""v34 tests (Developer, 2026-12-23): probe-check reminder,
Traditional Chinese / English language switch, and MDO34
series verification.

Maintainer rulings covered:
  * Before live acquisition, remind the operator to check
    probe compensation and attenuation for CH1 SCL / CH2 SDA;
    quick-confirm dialog, "do not show again" persisted,
    offline import never reminds.
  * GUI + HTML report switch zh/en immediately and persist
    the choice; default zh for existing users; technical
    terms stay English; CSV columns/marking do not change.
  * MDO34 is the verified 3 Series representative, so
    MDO32/MDO34 carry no unverified label.

The English scans assert no CJK ideographs or fullwidth
punctuation outside explicit user data. Fixtures therefore
use English custom-spec/file names; a Chinese custom name is
user data and is shown as entered by design.
"""
import csv
import json
import os
import re
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_PHASE2, "tools"))  # v37.7: probes moved
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1  # noqa: E402
import capability  # noqa: E402
import gui_model  # noqa: E402
import hislip_ab_timing  # noqa: E402
import html_report  # noqa: E402
import i18n  # noqa: E402
import spec_profiles as sp  # noqa: E402
from settings import (default_settings, load_settings,  # noqa: E402
                      save_settings)

CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\uff00-\uffef\u3000-\u303f]")
I2C_ALL = os.path.join(_GOAL, "files", "example_waveforms",
                       "i2c_ALL.csv")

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
        "tVD;ACK": _result(0.130, "tVD;ACK", excluded_count=3),
    }
    if tbuf_na:
        results["tBUF"] = _result(
            None, "tBUF",
            status_reason=(
                "本次擷取未包含 STOP → 下一個 START，無法量測 "
                "tBUF，請延長擷取時間或擷取含兩次交易的波形後"
                "重新量測"))
    else:
        results["tBUF"] = _result(260.106, "tBUF")
    tr_detail = [
        {"line": "SCL", "value": 235.7, "t0_us": 1.0,
         "t1_us": 1.236},
        {"line": "SCL", "value": 243.2, "t0_us": 2.0,
         "t1_us": 2.243},
        {"line": "SDA", "value": 257.5, "t0_us": 3.0,
         "t1_us": 3.258},
        {"line": "SDA", "value": 290.0, "t0_us": 4.0,
         "t1_us": 4.290},
    ]
    results["tr"] = _result(290.0, "tr", worst_line="SDA",
                            instance_detail=tr_detail)
    results["tr"]["worst"].update(
        instance_t_lo_us=4.0, instance_t_hi_us=4.290,
        instance_time_us=4.145)
    tf_detail = [
        {"line": "SCL", "value": 1.48, "t0_us": 5.0,
         "t1_us": 4.999},
        {"line": "SCL", "value": 1.36, "t0_us": 6.0,
         "t1_us": 5.999},
        {"line": "SDA", "value": 1.42, "t0_us": 7.0,
         "t1_us": 6.999},
        {"line": "SDA", "value": 0.77, "t0_us": 8.0,
         "t1_us": 7.999},
    ]
    results["tf"] = _result(0.77, "tf", worst_line="SDA",
                            instance_detail=tf_detail)
    results["tf"]["worst"].update(
        instance_t_lo_us=8.0, instance_t_hi_us=7.999,
        instance_time_us=7.9995)
    return results


def make_meta(**over):
    meta = {
        "model": "MDO34", "firmware": "1.0",
        "serial": "C000034", "verification_status": "verified",
        "licenses": ["BW3-1000"],
        "licenses_raw": '"BW3-1000:License"',
        "bus_trigger": True,
        "probe_ch1": '"C1";"TPP1000"',
        "probe_ch2": '"C2";"TPP1000"',
        "decode_threshold_v": 2.5, "dt_ns": 0.8,
        "timebase_s_per_div": 4e-5, "record_length": 500000,
        "samplerate_hz": 1.25e9,
        "capture_time": "2026-12-23 15:00:00",
        "channel_bandwidth": {"requested": "20mhz",
                              "applied": True},
        "connection": {
            "path": "LAN (VXI-11)",
            "fallback_reason": (
                "HiSLIP 連不上：儀器端可能只允許安全連線")},
        "trigger": {"type": "bus", "address7": 80,
                    "data": [23], "direction": "NOCARE"},
        "source": "LIVE (VISA TCPIP::10.0.0.1::INSTR)"}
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
        "packet_id": 0, "address_7bit": 0x50,
        "address_hex": "50", "rw": "WRITE",
        "data_hex": "A0 17", "ack_flags": "ACK ACK",
        "n_bytes": 2, "fail_items": ["tVD;DAT"],
        "scope_cross_check": "no_scope_decode"}])
    trace = kw.pop("traceability", {
        "tVD;DAT": {"worst_packet_id": 0,
                    "packet_address_7bit": 0x50,
                    "packet_data_summary": "A0 17",
                    "worst_ack": "ACK", "note": None}})
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "live_test_report.html")
        html_report.generate_html_report(
            out, "live_test", results, {}, items, "Fm", 5.0,
            meta, trace, packets, decode_rows, {}, **kw)
        with open(out, encoding="utf-8") as f:
            return f.read()


class LanguageTestCase(unittest.TestCase):
    def setUp(self):
        self._language = i18n.get_language()

    def tearDown(self):
        i18n.set_language(self._language)

    def assertNoCjk(self, values, label=""):
        if isinstance(values, str):
            values = [values]
        bad = [v for v in values
               if isinstance(v, str) and CJK_RE.search(v)]
        self.assertEqual(bad, [], "%s: %r" % (label, bad[:5]))


class TestI18nTable(LanguageTestCase):
    def test_table_complete_and_english_clean(self):
        self.assertGreater(len(i18n.STRINGS), 400)
        for key, entry in i18n.STRINGS.items():
            self.assertEqual(set(entry), {"zh", "en"}, key)
            self.assertTrue(entry["zh"].strip(), key)
            self.assertTrue(entry["en"].strip(), key)
            self.assertNoCjk(entry["en"], key)

    def test_placeholder_parity(self):
        pattern = re.compile(
            r"%[#0\- +]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa%]"
            r"|\{[A-Za-z_][A-Za-z0-9_]*\}")

        def placeholders(text):
            # The O1 registry note contains a literal percent
            # ("3.5% fast"), not a format placeholder.
            text = text.replace("3.5% ", "3.5%% ")
            return pattern.findall(text)

        for key, entry in i18n.STRINGS.items():
            self.assertEqual(placeholders(entry["zh"]),
                             placeholders(entry["en"]), key)

    def test_language_fallback_and_html_lang(self):
        self.assertEqual(i18n.set_language("en"), "en")
        self.assertEqual(i18n.html_lang(), "en")
        self.assertEqual(i18n.set_language("fr"), "zh")
        self.assertEqual(i18n.get_language(), "zh")
        self.assertEqual(i18n.html_lang(), "zh-Hant")
        self.assertEqual(i18n.set_language(None), "zh")

    def test_translate_composed_status_both_ways(self):
        zh = "已連線：MSO24（LAN）；已選擇（尚未連線，請按「連線」）"
        i18n.set_language("en")
        en = i18n.translate_text(zh)
        self.assertNoCjk(en)
        self.assertIn("Connected", en)
        self.assertIn("MSO24", en)
        i18n.set_language("zh")
        self.assertIn("已連線", i18n.translate_text(en))

    def test_zh_identity_strings_unchanged(self):
        i18n.set_language("zh")
        self.assertEqual(
            i18n.t("gui_app.i2c_electrical_measurement"),
            "I2C 電氣量測")
        self.assertEqual(gui_model.condition_labels()[0],
                         "開始條件 START")
        self.assertEqual(gui_model.bandwidth_label("full"),
                         "不限制")
        self.assertIn("尚未支援",
                      capability.unsupported_model_message(
                          "DPO14"))


class TestSettingsAndProbeGate(LanguageTestCase):
    def test_defaults_are_zh_and_reminder_on(self):
        settings = default_settings()
        self.assertEqual(settings["language"], "zh")
        self.assertIs(settings["probe_reminder_dismissed"],
                      False)

    def test_roundtrip_and_invalid_values(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "settings.json")
            save_settings(path, {
                "language": "en",
                "probe_reminder_dismissed": True})
            settings, warnings = load_settings(path)
            self.assertEqual(warnings, [])
            self.assertEqual(settings["language"], "en")
            self.assertIs(
                settings["probe_reminder_dismissed"], True)

            with open(path, "w", encoding="utf-8") as f:
                json.dump({"language": "fr",
                           "probe_reminder_dismissed": "yes"}, f)
            settings, _warnings = load_settings(path)
            self.assertEqual(settings["language"], "zh")
            self.assertIs(
                settings["probe_reminder_dismissed"], False)

    def test_probe_reminder_gate(self):
        self.assertTrue(
            gui_model.probe_reminder_needed("live", False))
        self.assertFalse(
            gui_model.probe_reminder_needed("live", True))
        self.assertFalse(
            gui_model.probe_reminder_needed("offline", False))
        self.assertFalse(
            gui_model.probe_reminder_needed("offline", True))

    def test_probe_reminder_copy(self):
        for lang in ("zh", "en"):
            i18n.set_language(lang)
            body = i18n.t("gui.probe_reminder_body")
            self.assertIn("CH1", body)
            self.assertIn("SCL", body)
            self.assertIn("CH2", body)
            self.assertIn("SDA", body)
            self.assertIn("probe compensation", body.lower())
            self.assertTrue(
                "衰減" in body or "attenuation" in body.lower())
        i18n.set_language("en")
        self.assertNoCjk([
            i18n.t("gui.probe_reminder_title"),
            i18n.t("gui.probe_reminder_body"),
            i18n.t("gui.probe_reminder_dont_show"),
            i18n.t("gui.probe_reminder_continue")])


class TestMdo34Verified(LanguageTestCase):
    def test_representatives_and_all_models_verified(self):
        self.assertEqual(
            set(capability.VERIFIED_REPRESENTATIVES),
            {"MSO24", "MSO46B", "MSO58B", "MDO34"})
        for model in capability.MODEL_TABLE:
            self.assertEqual(
                capability.verification_status(model),
                "verified", model)
            self.assertIsNone(
                capability.unverified_notice(model), model)
        self.assertTrue(
            capability.MODEL_TABLE["MDO34"]["verified_live"])
        self.assertTrue(
            capability.MODEL_TABLE["MDO32"]
            ["series_verified_live"])

    def test_gui_rows_and_result_notice_have_no_label(self):
        for lang in ("zh", "en"):
            i18n.set_language(lang)
            for model in ("MDO32", "MDO34"):
                rows = gui_model.instrument_rows([{
                    "model": model, "vendor": "TEKTRONIX",
                    "interface": "LAN",
                    "resource": "TCPIP0::%s::INSTR" % model,
                    "reachable": True, "primary": True}])
                self.assertTrue(rows[0]["supported"])
                self.assertNotIn("尚未實機驗證",
                                 rows[0]["label"])
                self.assertNotIn("not yet verified",
                                 rows[0]["label"].lower())
            self.assertIsNone(gui_model.result_unverified_notice({
                "model": "MDO34",
                "verification_status": "verified"}))

    def test_unsupported_message_language(self):
        i18n.set_language("en")
        message = capability.unsupported_model_message("DPO14")
        self.assertNoCjk(message)
        self.assertIn("MDO32/MDO34", message)
        i18n.set_language("zh")
        self.assertIn("MDO32／MDO34",
                      capability.unsupported_model_message(
                          "DPO14"))


class TestEnglishGuiStringSet(LanguageTestCase):
    def test_gui_strings_have_no_cjk_in_english(self):
        i18n.set_language("en")
        values = list(i18n.all_strings("en"))
        values += gui_model.condition_labels()
        values += [gui_model.condition_label(code)
                   for _label, code, _a, _d
                   in gui_model.TRIGGER_CONDITIONS]
        values += [gui_model.bandwidth_label("full"),
                   gui_model.bandwidth_label("20mhz")]

        settings = gui_model.MeasurementSettings()
        settings.source = "live"
        settings.connected = True
        settings.resource = "USB0::x::INSTR"
        settings.trigger_label = "ADDRess"
        settings.address_text = "50"
        values += settings.validate()
        values += settings.summary_lines()
        settings.source = "offline"
        settings.file_path = ""
        values += settings.validate()
        settings.file_path = "capture.csv"
        values += settings.summary_lines()

        for model, vendor in (("MDO34", "TEKTRONIX"),
                              ("DPO14", "TEKTRONIX"),
                              ("DSOX1204G", "KEYSIGHT")):
            values += [row["label"] for row in
                       gui_model.instrument_rows([{
                           "model": model, "vendor": vendor,
                           "interface": "LAN",
                           "resource": "TCPIP0::x::INSTR",
                           "reachable": True,
                           "primary": True}])]

        rows = gui_model.result_rows(
            make_results(tbuf_na=True), ITEMS, "Fm")
        for row in rows:
            values += [str(row.get(key) or "") for key in (
                "label", "parameter", "min", "max", "value",
                "pass_text", "fail_reason", "na_prompt")]
            for child in row["children"]:
                values += [str(child.get(key) or "")
                           for key in ("label", "fail_reason",
                                       "na_prompt")]

        values += [
            gui_model.capture_window_warning_text({
                "capture_window": {
                    "degraded": True,
                    "requested_window_us": 400,
                    "actual_record_length": 500000,
                    "target_record_length": 625000,
                    "actual_dt_ns": 0.8,
                    "target_dt_ns": 0.64}}),
            gui_model.decode_count_text(0, 0, ""),
            gui_model.decode_count_text(0, 10, "50"),
            gui_model.decode_count_text(2, 10, "50"),
            gui_model.classify_manual_host("bad", [])["message"],
            gui_model.classify_manual_host(
                "10.0.0.1", [])["message"],
            capability.unsupported_model_message("DPO14"),
            hislip_ab_timing.hislip_hint(),
        ]

        store = sp.ProfileStore(tempfile.mkdtemp())
        values.append(store.original().label)
        reg = sp.apply_limit_edit(
            sp.original_registry(), "tLOW", "Fm", 1.5, None, 5.0)
        profile = sp.SpecProfile(
            "customer-a", "Customer A", reg, True)
        values.append(profile.label)
        values.append(profile.banner_text("Fm", 5.0))
        values.append(sp.modified_note(
            "tLOW", sp.modified_map(reg, "Fm", 5.0)["tLOW"],
            "us"))
        self.assertNoCjk(values, "GUI string set")


class TestHtmlLanguage(LanguageTestCase):
    def test_english_live_report_no_cjk_and_mdo34(self):
        i18n.set_language("en")
        text = render(
            results=make_results(tbuf_na=True),
            execution_log={"steps": [
                {"step": "0-connect", "status": "done",
                 "detail": "resource opened"},
                {"step": "8-acquire", "status": "failed",
                 "detail": "not triggered"}]},
            cross_check={"python_bytes": 2, "scope_bytes": 2,
                         "bytes_match": True,
                         "mismatches": []},
            sampling_uncertainty={
                "dt_ns": 0.8,
                "items": {"tr": {"status": "inconclusive"},
                          "tf": {"status": "direction_only"}}},
            attached_files=[
                ("a.csv", html_report.ATTACHED_CSV_MAY_DIFFER),
                ("a.json",
                 html_report.ATTACHED_JSON_MAY_DIFFER)])
        self.assertIn('<html lang="en">', text)
        self.assertIn("I2C Electrical Verification Report", text)
        self.assertIn("MDO34", text)
        # v35: series-verified boast removed from the report;
        # only an unverified label would show (MDO34: none).
        self.assertNotIn("representative models", text)
        self.assertNotIn("not yet been verified", text)
        self.assertNoCjk(text, "English HTML")

    def test_english_custom_subset_offline_report(self):
        i18n.set_language("en")
        reg = sp.apply_limit_edit(
            sp.original_registry(), "tLOW", "Fm", 1.5, None, 5.0)
        info = sp.spec_info("Customer A", True, reg, "Fm", 5.0)
        chosen = [item for item in p1.item_order()
                  if item != "tf"]
        text = render(
            meta=make_meta(
                source=("OFFLINE TEST DOUBLE "
                        "(offline file capture.csv)"),
                channel_bandwidth={"requested": "offline"}),
            items=sp.items_for(reg, 5.0, "Fm"),
            spec_info=info, included_items=chosen,
            packets=[], decode_rows=[], traceability={})
        self.assertIn('<html lang="en">', text)
        self.assertIn("OFFLINE TEST DOUBLE", text)
        self.assertIn("Customer A", text)
        self.assertIn("12/13", text)
        self.assertNoCjk(text, "English custom HTML")

    def test_chinese_report_lang_title_and_mdo34(self):
        i18n.set_language("zh")
        text = render(results=make_results(tbuf_na=True))
        self.assertIn('<html lang="zh-Hant">', text)
        self.assertIn("I2C 電氣驗證報告", text)
        self.assertNotIn("代表機型", text)
        self.assertNotIn("此型號尚未實機驗證", text)

    def test_csv_unchanged_by_language(self):
        reg = sp.apply_limit_edit(
            sp.original_registry(), "tLOW", "Fm", 1.5, None, 5.0)
        info = sp.spec_info("Customer A", True, reg, "Fm", 5.0)
        chosen = [item for item in p1.item_order()
                  if item != "tf"]
        outputs = []
        for lang in ("zh", "en"):
            i18n.set_language(lang)
            with tempfile.TemporaryDirectory() as td:
                path = os.path.join(td, "out.csv")
                sp.write_result_csv(
                    path, make_results(),
                    sp.items_for(reg, 5.0, "Fm"), "Fm", "out",
                    included=chosen, spec=info)
                with open(path, newline="",
                          encoding="utf-8") as f:
                    outputs.append(list(csv.reader(f)))
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0][0], p1.RESULT_COLUMNS)
        tlow = [row for row in outputs[1]
                if row[0] == "tLOW"][0]
        self.assertIn("自訂規格：Customer A", tlow[1])
        self.assertIn("Min 已修改", tlow[1])


class TestGuiLanguageSwitchAndProbeDialog(LanguageTestCase):
    """Real Tk widgets when a display exists (Xvfb on the VM,
    Maintainer' PC otherwise); skipped headless like v31's GUI test.
    The string-set/HTML scans above remain the headless gate."""

    def test_switch_scan_and_probe_dialog(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:
            self.skipTest("no display for tkinter: %s" % e)
        self.addCleanup(root.destroy)
        import gui_app

        settings_path = gui_app.SETTINGS_PATH
        existed = os.path.exists(settings_path)
        original = None
        if existed:
            with open(settings_path, "rb") as f:
                original = f.read()

        def restore_settings():
            if existed:
                with open(settings_path, "wb") as f:
                    f.write(original)
            elif os.path.exists(settings_path):
                os.remove(settings_path)
        self.addCleanup(restore_settings)

        handles = gui_app.main(root)
        root.update_idletasks()
        root.update()

        if os.path.isfile(I2C_ALL):
            settings = handles["settings"]
            settings.source = "offline"
            settings.file_path = I2C_ALL
            with tempfile.TemporaryDirectory() as td:
                result = gui_app.run_offline_measurement(
                    settings, outdir=td)
            handles["show_results"](result)
            root.update_idletasks()
            root.update()

        handles["set_language"]("en")
        root.update_idletasks()
        root.update()
        self.assertEqual(handles["language_var"].get(), "en")
        with open(settings_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["language"], "en")
        self.assertNoCjk(root.title(), "GUI title")

        texts = []

        def walk(widget):
            try:
                text = widget.cget("text")
            except Exception:
                text = None
            if text:
                texts.append(str(text))
            try:
                values = widget.cget("values")
            except Exception:
                values = None
            if values:
                texts.extend(str(v) for v in values)
            for child in widget.winfo_children():
                walk(child)
        walk(root)
        for tree in (handles["tree"], handles["decode_tree"]):
            for col in tree["columns"]:
                texts.append(tree.heading(col)["text"])
        canvas = handles["canvas"]
        for item in canvas.find_all():
            if canvas.type(item) == "text":
                texts.append(canvas.itemcget(item, "text"))
        self.assertNoCjk(texts, "Tk widget text")

        def interact(check_dont_show, button_text):
            def act():
                dialogs = [w for w in root.winfo_children()
                           if isinstance(w, tk.Toplevel)]
                self.assertTrue(dialogs)
                widgets = []

                def collect(widget):
                    widgets.append(widget)
                    for child in widget.winfo_children():
                        collect(child)
                collect(dialogs[-1])
                dialog_texts = []
                for widget in widgets:
                    try:
                        dialog_texts.append(
                            str(widget.cget("text")))
                    except Exception:
                        pass
                self.assertNoCjk(dialog_texts, "probe dialog")
                if check_dont_show:
                    for widget in widgets:
                        if widget.winfo_class() == "TCheckbutton":
                            widget.invoke()
                            break
                for widget in widgets:
                    try:
                        if str(widget.cget("text")) == button_text:
                            widget.invoke()
                            return
                    except Exception:
                        continue
                self.fail("button %r not found" % button_text)
            root.after(50, act)

        handles["state"]["probe_reminder_dismissed"] = False
        interact(False, i18n.t("gui_app.cancel"))
        self.assertFalse(handles["show_probe_reminder"]())
        self.assertFalse(
            handles["state"]["probe_reminder_dismissed"])

        interact(True, i18n.t("gui.probe_reminder_continue"))
        self.assertTrue(handles["show_probe_reminder"]())
        self.assertTrue(
            handles["state"]["probe_reminder_dismissed"])
        with open(settings_path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["language"], "en")
        self.assertIs(saved["probe_reminder_dismissed"], True)

        handles["set_language"]("zh")
        root.update_idletasks()
        root.update()
        self.assertEqual(root.title(), "I2C 電氣量測")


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
