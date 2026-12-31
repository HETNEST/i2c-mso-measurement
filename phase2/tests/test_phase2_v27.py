#!/usr/bin/env python3
"""v27 tests (Developer, 2026-12-23): MDO34 licence/event fix,
20 MHz channel bandwidth, GUI dark/light theme, HTML export.

Maintainer rulings covered:
  * Licence confirmation ignored on every model: LICense:LIST?
    is never queried (MDO3 has no such header: 113 + 420),
    capability by W0' functional trial, licence recorded
    unknown. Event queue drained at connect; informational
    system events (401 Power on etc.) never fatal; true command
    errors still fatal.
  * Channel bandwidth 不限制 (default) / 20 MHz, both channels,
    CH<x>:BANdwidth 20/FULl with BANdwidth? readback verified
    (~20.0000E+06 Hz), rejection/mismatch explicit, persisted.
  * GUI theme dark (default) / light, persisted; header title
    is the single 「I2C 電氣量測」 (no UM10204 Table 11 in the
    GUI header; the HTML limits-source line keeps it).
  * 結果頁「匯出 HTML 報告」: single-file HTML from the GUI
    result (live + offline), banner + setting detail incl.
    bandwidth actuals + Figure 38 overview + decode table;
    offline labelled OFFLINE TEST DOUBLE.

Headless: no tkinter window, no instrument. FakeSession only.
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

import i2c_phase1 as p1
import gui_app
import gui_model
from acquisition import Stage1Flow, FlowError
from capability import CapabilityProfile
from fake_session import FakeSession
from gui_model import MeasurementSettings
from live_session import (evmsg_is_info, split_event_messages)
from settings import load_settings, update_settings

I2C_ALL = os.path.join(_GOAL, "files", "example_waveforms",
                       "i2c_ALL.csv")


def _load():
    return p1.load_tek_merged(I2C_ALL)


def _run_flow(fake, **kw):
    kw.setdefault("trigger", "bus")
    kw.setdefault("window_us", 400)
    flow = Stage1Flow(fake, CapabilityProfile(), **kw)
    flow.run()
    flow.step13_disconnect()
    return flow


class TestInfoEventClassification(unittest.TestCase):
    def test_info_codes(self):
        for msg in ('401,"Power on"', '400,"Query event"',
                    '402,"Operation complete"',
                    '403,"User request"', '405,"Request control"',
                    '468,"Knob/Keypad value changed"',
                    '0,"No events to report - queue empty"'):
            self.assertTrue(evmsg_is_info(msg), msg)

    def test_error_codes_not_info(self):
        # 404/410/420/430/440 sit in the System Event table but
        # are annotated DDE/QYE there -- still errors. Warnings
        # (528+, EXE bit) and unparseable text are errors too.
        for msg in ('113,"Undefined header"',
                    '420,"Query UNTERMINATED"',
                    '404,"Power fail"', '410,"Query INTERRUPTED"',
                    '221,"Settings conflict"',
                    '241,"Hardware missing"',
                    '528,"Parameter out of range"',
                    'garbage with no code'):
            self.assertFalse(evmsg_is_info(msg), msg)
        info, errs = split_event_messages(
            ['401,"Power on"', '221,"Settings conflict"'])
        self.assertEqual(len(info), 1)
        self.assertEqual(len(errs), 1)


class TestMdo3LicenceAndQueue(unittest.TestCase):
    def test_mdo3_fake_flow_passes_no_licence_query(self):
        t, ch = _load()
        fake = FakeSession(t, ch[1], ch[2], mdo3=True)
        flow = _run_flow(fake)
        written = [c for d, c in fake.log if d == ">"]
        self.assertFalse(any("LICense" in c for c in written))
        # Stale queue drained at connect and recorded, ESR 36
        # (CME|QYE from 113+420) cleared, not fatal at 0.5.
        drain = flow.live_meta["connect_event_drain"]
        self.assertEqual(drain["esr_error_bits"], 36)
        self.assertTrue(any(m.startswith("113,")
                            for m in drain["events"]))
        self.assertTrue(any(m.startswith("401,")
                            for m in drain["events"]))
        # Licence unknown, W0' decided capability.
        self.assertEqual(flow.live_meta["licence_status"],
                         "unknown")
        self.assertIsNone(flow.live_meta["licenses_raw"])
        self.assertEqual(flow.live_meta["licenses"], [])
        self.assertTrue(flow.live_meta["bus_trigger"])
        self.assertEqual(
            flow.live_meta["trigger_license_source"], "unknown")

    def test_mdo3_fake_licence_query_queues_113_420(self):
        t, ch = _load()
        fake = FakeSession(t, ch[1], ch[2], mdo3=True)
        fake.drain_errors()
        fake.check_esr()
        self.assertEqual(fake.query("LICense:LIST?"), "")
        errs = fake.drain_errors()
        self.assertTrue(any(m.startswith("113,") for m in errs))
        self.assertTrue(any(m.startswith("420,") for m in errs))
        self.assertEqual(fake.check_esr(), 36)

    def test_info_event_mid_flow_not_fatal(self):
        t, ch = _load()
        fake = FakeSession(
            t, ch[1], ch[2],
            error_commands={"CH1:COUPling DC":
                            ('401,"Power on"', 0)})
        flow = _run_flow(fake)  # must not raise
        self.assertTrue(flow.live_meta["bus_trigger"])

    def test_true_error_still_fatal(self):
        t, ch = _load()
        fake = FakeSession(
            t, ch[1], ch[2],
            error_commands={"CH1:COUPling DC":
                            ('221,"Settings conflict"', 0x10)})
        with self.assertRaises(FlowError) as cm:
            _run_flow(fake)
        self.assertIn("221", str(cm.exception))
        self.assertIn("CH1:COUPling DC", str(cm.exception))


class TestChannelBandwidth(unittest.TestCase):
    def test_full_default(self):
        t, ch = _load()
        fake = FakeSession(t, ch[1], ch[2])
        flow = _run_flow(fake)
        written = [c for d, c in fake.log if d == ">"]
        self.assertIn("CH1:BANdwidth FULl", written)
        self.assertIn("CH2:BANdwidth FULl", written)
        bw = flow.live_meta["channel_bandwidth"]
        self.assertEqual(bw["requested"], "full")
        self.assertEqual(bw["ch1"]["readback_hz"], 500.0e6)
        self.assertEqual(bw["ch2"]["readback_hz"], 500.0e6)

    def test_20mhz_both_channels_readback(self):
        t, ch = _load()
        fake = FakeSession(t, ch[1], ch[2])
        flow = _run_flow(fake, channel_bandwidth="20mhz")
        written = [c for d, c in fake.log if d == ">"]
        self.assertIn("CH1:BANdwidth 20", written)
        self.assertIn("CH2:BANdwidth 20", written)
        self.assertNotIn("CH1:BANdwidth FULl", written)
        bw = flow.live_meta["channel_bandwidth"]
        self.assertEqual(bw["requested"], "20mhz")
        self.assertEqual(bw["ch1"]["readback_hz"], 20.0e6)
        self.assertEqual(bw["ch2"]["readback_hz"], 20.0e6)

    def test_rejection_is_explicit(self):
        t, ch = _load()
        fake = FakeSession(t, ch[1], ch[2],
                           bandwidth_reject=True)
        with self.assertRaises(FlowError) as cm:
            _run_flow(fake, channel_bandwidth="20mhz")
        self.assertIn("CH1:BANdwidth 20", str(cm.exception))

    def test_readback_mismatch_not_silent(self):
        t, ch = _load()
        fake = FakeSession(t, ch[1], ch[2],
                           bandwidth_hz={1: 500.0e6, 2: 20.0e6})
        with self.assertRaises(FlowError) as cm:
            _run_flow(fake, channel_bandwidth="20mhz")
        self.assertIn("does not match", str(cm.exception))

    def test_invalid_choice_rejected(self):
        t, ch = _load()
        with self.assertRaises(ValueError):
            Stage1Flow(FakeSession(t, ch[1], ch[2]),
                       CapabilityProfile(),
                       channel_bandwidth="50mhz")

    def test_settings_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            self.assertTrue(update_settings(
                path, channel_bandwidth="20mhz", theme="light"))
            loaded, _ = load_settings(path)
            self.assertEqual(loaded["channel_bandwidth"], "20mhz")
            self.assertEqual(loaded["theme"], "light")
            # Updating one key preserves the others.
            self.assertTrue(update_settings(path, theme="dark"))
            loaded, _ = load_settings(path)
            self.assertEqual(loaded["channel_bandwidth"], "20mhz")
            self.assertEqual(loaded["theme"], "dark")
            # Invalid values fall back to defaults.
            self.assertTrue(update_settings(
                path, channel_bandwidth="warp", theme="neon"))
            loaded, _ = load_settings(path)
            self.assertEqual(loaded["channel_bandwidth"], "full")
            self.assertEqual(loaded["theme"], "dark")

    def test_gui_model_bandwidth(self):
        s = MeasurementSettings()
        self.assertEqual(s.channel_bandwidth, "full")
        self.assertTrue(s.bandwidth_enabled)
        s.source = "offline"
        self.assertFalse(s.bandwidth_enabled)
        s.source = "live"
        s.connected = True
        s.resource = "USB0::x::INSTR"
        s.channel_bandwidth = "20mhz"
        self.assertEqual(s.validate(), [])
        self.assertIn("通道頻寬：20 MHz", s.summary_lines())
        s.channel_bandwidth = "bogus"
        self.assertTrue(any("通道頻寬" in e
                            for e in s.validate()))


def _contrast(fg, bg):
    def lum(hexcolor):
        vals = [int(hexcolor[i:i + 2], 16) / 255.0
                for i in (1, 3, 5)]
        vals = [v / 12.92 if v <= 0.03928
                else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
        return 0.2126 * vals[0] + 0.7152 * vals[1] \
            + 0.0722 * vals[2]
    lo, hi = sorted((lum(fg), lum(bg)))
    return (hi + 0.05) / (lo + 0.05)


class TestTheme(unittest.TestCase):
    def test_palettes_complete_and_default_dark(self):
        self.assertEqual(set(gui_app.THEMES), {"dark", "light"})
        self.assertEqual(set(gui_app.THEMES["dark"]),
                         set(gui_app.THEMES["light"]))
        # Dark palette is the v26 appearance, unchanged.
        self.assertEqual(gui_app.THEMES["dark"]["bg"], "#171B22")
        self.assertEqual(gui_app.THEMES["dark"]["sda"], "#FFC828")

    def test_light_contrast(self):
        light = gui_app.THEMES["light"]
        # Traces + judgement colours legible on light surfaces.
        for key in ("sda", "scl", "pass", "fail", "amber",
                    "text", "muted"):
            for bg in ("wave_bg", "panel", "bg"):
                self.assertGreaterEqual(
                    _contrast(light[key], light[bg]), 3.0,
                    "%s on %s" % (key, bg))
        # Light SDA is dark amber, not the dark theme's yellow.
        self.assertNotEqual(light["sda"],
                            gui_app.THEMES["dark"]["sda"])
        self.assertGreater(
            _contrast(light["sda"], light["wave_bg"]),
            _contrast(gui_app.THEMES["dark"]["sda"],
                      light["wave_bg"]))

    def test_single_gui_title(self):
        with open(os.path.join(_PHASE2, "gui_app.py"),
                  encoding="utf-8") as f:
            src = f.read()
        # v34 i18n: the single title string lives in i18n.py;
        # gui_app references it by key (zh value unchanged).
        # v37.2: the title follows the protocol via
        # gui_model.title_key (SMBus mode must not read I2C).
        self.assertIn("root.title(t(gui_model.title_key(", src)
        self.assertIn("text=t(gui_model.title_key(", src)
        # UM10204 Table 11 removed from the GUI header (the one
        # remaining mention is the explanatory comment).
        header = src.split("page_settings = ttk.Frame")[0]
        self.assertNotIn('text="  UM10204 Table 11"', header)
        self.assertNotIn('text="I2C",', header)


class TestGuiHtmlExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        settings = MeasurementSettings()
        settings.source = "offline"
        settings.file_path = I2C_ALL
        cls.settings = settings
        cls.result = gui_app.run_offline_measurement(
            settings, outdir=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_offline_html(self):
        out = os.path.join(self.tmp.name, "offline_report.html")
        gui_app.export_html_report(self.result, self.settings,
                                   out)
        with open(out, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("OFFLINE TEST DOUBLE", text)
        self.assertIn("banner", text)
        # v35 compact layout: banner counts + included X/13,
        # bandwidth in the channels row, no licence line.
        self.assertIn("本次報告包含 13/13 項", text)
        self.assertIn("頻寬限制 不適用（離線檔案）", text)
        self.assertNotIn("授權", text)
        self.assertIn("波形總覽", text)
        self.assertIn("SDA（上）、SCL（次）、解碼（最下）", text)
        self.assertIn("<h2>Decode</h2>", text)
        # v33 scope style: Write/Read split rows in the HTML
        # (i2c_ALL: A0 17 Sr A1 3E NACK -> 50:Write/17,
        # 50:Read/3E, Ack "--", 2 Packets Decoded).
        self.assertIn("2 Packets Decoded", text)
        self.assertIn(">50</span>", text)  # v37.8 segment spans
        self.assertIn(">Write</span>", text)
        self.assertIn(">Read</span>", text)
        self.assertIn(">17</span>", text)
        self.assertIn(">3E</span>", text)
        self.assertNotIn(">17 3E</span>", text)
        self.assertNotIn("17 A1 3E", text)
        self.assertNotIn("A0 17 A1 3E", text)
        self.assertIn("data:image/png;base64,", text)
        # Limits-source line retained (Maintainer 2026-12-23).
        self.assertIn("UM10204 Rev. 7.0 Table 11", text)

    def test_live_meta_html_bandwidth_actuals(self):
        result = dict(self.result)
        meta = dict(self.result["meta"])
        meta.update({
            "source": "LIVE (VISA TCPIP::10.0.0.1::INSTR)",
            "model": "MSO46B", "firmware": "2.28.19",
            "serial": "C000000", "licence_status": "unknown",
            "bus_trigger": True,
            "trigger_license_source": "unknown",
            "channel_bandwidth": {
                "requested": "20mhz",
                "ch1": {"requested": "20mhz",
                        "readback_raw": "2.0000E+07",
                        "readback_hz": 20.0e6},
                "ch2": {"requested": "20mhz",
                        "readback_raw": "2.0000E+07",
                        "readback_hz": 20.0e6}},
            "trigger": {"type": "bus", "address7": 0x50,
                        "data": [0x17], "direction": "NOCARE"},
        })
        result["meta"] = meta
        out = os.path.join(self.tmp.name, "live_report.html")
        gui_app.export_html_report(result, self.settings, out)
        with open(out, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("OFFLINE TEST DOUBLE", text)
        self.assertIn("頻寬限制 20 MHz（CH1 實際 20 MHz；"
                      "CH2 實際 20 MHz）", text)
        self.assertNotIn("授權", text)
        self.assertNotIn("DEMO-LICENCE", text)


class TestUnknownModelRefusal(unittest.TestCase):
    """Verifier F1-UX + v32 (Maintainer 2026-12-23): identify/model
    check runs BEFORE *RST — a model with no manual-family
    path (DPO1) is refused without being reset, with a
    Chinese message naming the reason and next step.
    Known-family models (MDO34/MSO58B) are NOT refused."""

    def test_unknown_model_no_rst_chinese_message(self):
        t, ch = _load()
        fake = FakeSession(
            t, ch[1], ch[2],
            idn="TEKTRONIX,DPO1,C000003,CF:91.1CT FV:v1.0.0")
        flow = Stage1Flow(fake, CapabilityProfile(),
                          trigger="bus", window_us=400)
        with self.assertRaises(FlowError) as cm:
            flow.run()
        self.assertIn("型號 DPO1 尚未支援", str(cm.exception))
        self.assertIn("指令手冊家族不明", str(cm.exception))
        self.assertIn("Programmer", str(cm.exception))
        written = [c for d, c in fake.log if d == ">"]
        self.assertNotIn("*RST", written)
        self.assertTrue(any("*IDN?" in c for c in written))

    def test_gui_connect_warning_helper(self):
        self.assertIn(
            "尚未支援",
            gui_model.unsupported_model_warning("DPO1"))
        self.assertIsNone(
            gui_model.unsupported_model_warning("MDO34"))
        self.assertIsNone(
            gui_model.unsupported_model_warning("MSO58B"))
        self.assertIsNone(
            gui_model.unsupported_model_warning("MSO46B"))
        self.assertIsNone(
            gui_model.unsupported_model_warning("MSO24"))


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
