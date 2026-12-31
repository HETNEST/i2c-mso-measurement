#!/usr/bin/env python3
"""v37.5 tests (2026-12-30): segment timing + channel dialog.

Maintainer ruled "add segment timing first, see where the PC is
slow" instead of guessing at optimisation, and corrected the
offline-import channel dialog to ask Clock vs Data directly
(Yes = Clock, No = Data; SMBCLK/SMBDAT under SMBus). Timing
is diagnostics only: it must not enter the HTML customer
report and must not change any measurement value.
"""
import json
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i18n  # noqa: E402
import timing_log  # noqa: E402


class TimingRecorderTest(unittest.TestCase):
    def setUp(self):
        self._lang = i18n.get_language()
        timing_log.reset_session_path()

    def tearDown(self):
        i18n.set_language(self._lang)
        timing_log.reset_session_path()

    def test_segments_total_and_slowest(self):
        rec = timing_log.TimingRecorder()
        rec.add("file_load", 0.5).add("measure_core", 2.0)
        rec.add("decode_build", 0.25).add("write_outputs", 0.1)
        self.assertAlmostEqual(rec.total_s, 2.85)
        self.assertEqual(
            [s["name"] for s in rec.slowest(3)],
            ["measure_core", "file_load", "decode_build"])
        d = rec.to_dict()
        self.assertEqual(d["total_s"], 2.85)
        self.assertEqual(len(d["segments"]), 4)

    def test_segment_context_manager(self):
        rec = timing_log.TimingRecorder()
        with rec.segment("measure_core"):
            pass
        self.assertEqual(rec.segments[0]["name"], "measure_core")
        self.assertGreaterEqual(rec.segments[0]["seconds"], 0.0)

    def test_summary_bilingual(self):
        rec = timing_log.TimingRecorder()
        rec.add("measure_core", 1.234).add("file_load", 0.5)
        i18n.set_language("zh")
        zh = rec.summary()
        self.assertIn("計時 總計 1.73 s", zh)
        self.assertIn("量測核心 1.23 s", zh)
        i18n.set_language("en")
        en = rec.summary()
        self.assertIn("Timing total 1.73 s", en)
        self.assertIn("measurement core 1.23 s", en)

    def test_every_segment_label_bilingual(self):
        for name, key in timing_log.SEGMENT_LABEL_KEYS.items():
            entry = i18n.STRINGS[key]
            self.assertTrue(entry["zh"] and entry["en"], name)

    def test_record_file_jsonl_structure(self):
        with tempfile.TemporaryDirectory() as tmp:
            timing_log.record_event(tmp, "startup", 1.5)
            rec = timing_log.TimingRecorder()
            rec.add("file_load", 0.4).add("measure_core", 0.9)
            path = timing_log.record_measurement(
                tmp, "offline", rec, protocol="smbus",
                points=220800, packets=311, mode="400k")
            self.assertTrue(os.path.isfile(path))
            self.assertTrue(
                os.path.basename(path).startswith("timing_"))
            lines = [json.loads(x) for x in
                     open(path, encoding="utf-8")]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["kind"], "startup")
        meas = lines[1]
        self.assertEqual(meas["kind"], "offline")
        self.assertEqual(meas["protocol"], "smbus")
        self.assertEqual(meas["points"], 220800)
        self.assertEqual(meas["packets"], 311)
        self.assertAlmostEqual(meas["total_s"], 1.3)
        self.assertIn("timestamp", meas)


class ChannelDialogWordingTest(unittest.TestCase):
    def test_dialog_asks_clock_or_data_bilingual(self):
        entry = i18n.STRINGS[
            "gui_app.cannot_tell_from_the_file_name_which"]
        self.assertEqual(
            entry["zh"] % ("Tek000_ref2.wfm", "SCL", "SDA"),
            "無法由檔名判定 Tek000_ref2.wfm 是 Clock 還是 "
            "Data，請確認：\n「是」= Clock（SCL）\n"
            "「否」= Data（SDA）")
        self.assertIn("Yes = Clock (SMBCLK)",
                      entry["en"] % ("f.wfm", "SMBCLK", "SMBDAT"))
        self.assertIn("No = Data (SMBDAT)",
                      entry["en"] % ("f.wfm", "SMBCLK", "SMBDAT"))

    def test_wfm_isf_wording_clock_data(self):
        entry = i18n.STRINGS[
            "wfm_isf.cannot_tell_from_the_file_name_whether"]
        self.assertIn("Clock 還是 Data", entry["zh"])
        self.assertIn("Clock or Data", entry["en"])
        self.assertNotIn("CH1", entry["zh"])


class OfflineTimingEndToEndTest(unittest.TestCase):
    """run_offline_measurement emits segments + timing file
    and leaves results untouched."""

    def setUp(self):
        timing_log.reset_session_path()

    def tearDown(self):
        timing_log.reset_session_path()

    def test_offline_segments_and_file(self):
        import gui_app
        from gui_model import MeasurementSettings
        from smbus_pack import SMBusProtocolPack
        pack = SMBusProtocolPack()
        t, scl, sda = pack.synth_waveform({"dt_us": 0.05})
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "smbus_synth.csv")
            with open(csv_path, "w", encoding="utf-8") as f:
                f.write("TIME,CH1,CH2\n")
                for ti, a, b in zip(t, scl, sda):
                    f.write("%.9g,%.6g,%.6g\n" % (ti, a, b))
            s = MeasurementSettings()
            s.source = "offline"
            s.protocol = "smbus"
            s.smbus_speed = "400k"
            s.file_path = csv_path
            out = gui_app.run_offline_measurement(s, outdir=tmp)
            names = [seg["name"]
                     for seg in out["timing_segments"]]
            self.assertEqual(
                names,
                ["file_load", "level_normalize", "measure_core",
                 "write_outputs", "decode_build"])
            self.assertTrue(os.path.isfile(out["timing_file"]))
            lines = [json.loads(x) for x in
                     open(out["timing_file"], encoding="utf-8")]
            meas = [x for x in lines if x["kind"] == "offline"]
            self.assertEqual(len(meas), 1)
            self.assertEqual(meas[0]["protocol"], "smbus")
            self.assertEqual(meas[0]["points"], len(t))
            self.assertEqual(meas[0]["packets"],
                             len(out["decode_table"]))
            self.assertGreater(meas[0]["total_s"], 0)
            # Timing never enters the customer report meta.
            self.assertNotIn("timing", out["meta"])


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
