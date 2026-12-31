#!/usr/bin/env python3
"""v37.2 tests (2026-12-29): offline level normalization.

Maintainer' SMBus reference waveforms Tek000_ref1.wfm (SMBDAT) /
Tek000_ref2.wfm (SMBCLK) store a clean 100 kHz signal at
-0.57/+0.57 V levels (WFM scale 3.90625e-05 V/count, offset
0.0): neither channel crosses VIL 0.8 V, so v37.1 import gave
0 packets / 14 n/a with no explanation. v37.2 detects the
levels, warns with the numbers, and -- only when the user
opts in -- maps detected low/high to 0/rail for timing and
decode verification, stated in meta and the HTML report.
These tests reproduce the real file's level signature
synthetically (the .wfm pair itself is not shipped)."""
import os
import sys
import tempfile
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import offline_levels  # noqa: E402
from smbus_pack import SMBusProtocolPack  # noqa: E402


def offset_signal(volts, low_v=-0.57, high_v=0.57, rail_v=3.3):
    """Map a 0/rail signal onto offset levels like the real
    reference WFM pair."""
    return low_v + np.asarray(volts, dtype=float) / rail_v * (
        high_v - low_v)


class DetectLevelsTest(unittest.TestCase):
    def test_offset_levels_detected(self):
        v = np.concatenate([np.full(5000, -0.57),
                            np.full(5000, 0.57)])
        low, high = offline_levels.detect_levels(v)
        self.assertAlmostEqual(low, -0.57, places=6)
        self.assertAlmostEqual(high, 0.57, places=6)

    def test_flat_line_not_normalizable(self):
        self.assertIsNone(
            offline_levels.detect_levels(np.full(5000, 0.1)))

    def test_assess_crossing(self):
        scl = np.concatenate([np.full(5000, -0.57),
                              np.full(5000, 0.57)])
        a = offline_levels.assess_pair(scl, scl, 0.8, 2.1)
        self.assertFalse(a["crosses"])
        self.assertTrue(a["normalizable"])
        ok = np.concatenate([np.zeros(5000), np.full(5000, 3.3)])
        self.assertTrue(
            offline_levels.assess_pair(ok, ok, 0.8, 2.1)["crosses"])

    def test_normalize_maps_levels(self):
        scl = np.concatenate([np.full(5000, -0.57),
                              np.full(5000, 0.57)])
        a = offline_levels.assess_pair(scl, scl, 0.8, 2.1)
        n_scl, _n_sda, record = offline_levels.normalize_pair(
            scl, scl, a, 3.3)
        self.assertAlmostEqual(float(np.median(n_scl[:5000])),
                               0.0, places=6)
        self.assertAlmostEqual(float(np.median(n_scl[5000:])),
                               3.3, places=6)
        self.assertEqual(record["rail_v"], 3.3)


class OfflineRunnerLevelsTest(unittest.TestCase):
    """End-to-end through run_offline_measurement with an
    offset-level SMBus capture (merged CSV form)."""

    @classmethod
    def setUpClass(cls):
        pack = SMBusProtocolPack()
        t, scl, sda = pack.synth_waveform({"dt_us": 0.05})
        cls.tmp = tempfile.TemporaryDirectory()
        cls.csv_path = os.path.join(cls.tmp.name, "offset_smbus.csv")
        with open(cls.csv_path, "w", encoding="utf-8") as f:
            f.write("TIME,CH1,CH2\n")
            for ti, a, b in zip(t, offset_signal(scl),
                                offset_signal(sda)):
                f.write("%.9g,%.6g,%.6g\n" % (ti, a, b))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _settings(self, normalize):
        from gui_model import MeasurementSettings
        s = MeasurementSettings()
        s.source = "offline"
        s.protocol = "smbus"
        s.smbus_speed = "400k"
        s.smbus_vih = "legacy"
        s.file_path = self.csv_path
        s.offline_normalize_levels = normalize
        return s

    def test_without_normalization_warns_and_no_packets(self):
        import gui_app
        with tempfile.TemporaryDirectory() as tmp:
            out = gui_app.run_offline_measurement(
                self._settings(False), outdir=tmp)
        self.assertIsNotNone(out["level_warning"])
        self.assertIn("VIL 0.80", out["level_warning"])
        self.assertEqual(out["decode_table"], [])
        self.assertTrue(all(
            r["value"] is None for r in out["results"].values()))
        self.assertIn("level_warning", out["meta"])

    def test_with_normalization_measures_and_decodes(self):
        import gui_app
        with tempfile.TemporaryDirectory() as tmp:
            out = gui_app.run_offline_measurement(
                self._settings(True), outdir=tmp)
        self.assertIsNone(out["level_warning"])
        self.assertIsNotNone(out["level_normalization"])
        self.assertEqual(
            out["meta"]["level_normalization"]["rail_v"], 3.3)
        self.assertTrue(out["decode_table"])
        valued = [k for k, r in out["results"].items()
                  if r["value"] is not None]
        # All timing items measure; stretch items may stay
        # n/a only via the incomplete-segment rule.
        self.assertGreaterEqual(len(valued), 12)
        # The customer HTML report states the mapping.
        import html_report
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "report.html")
            html_report.generate_html_report(
                path, "offset", out["results"], out["detail"],
                out["items"], "400k", 5.0, out["meta"], {},
                None, out["decode_table"], {},
                protocol="smbus",
                registry=SMBusProtocolPack().registry(),
                vih_v=2.1)
            with open(path, encoding="utf-8") as f:
                html = f.read()
        self.assertIn("電位正規化", html)

    def test_normal_levels_untouched_by_opt_in(self):
        # Opt-in must not alter a capture that already crosses
        # the thresholds (no silent rescaling of good data).
        pack = SMBusProtocolPack()
        t, scl, sda = pack.synth_waveform({"dt_us": 0.05})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "normal_smbus.csv")
            with open(path, "w", encoding="utf-8") as f:
                f.write("TIME,CH1,CH2\n")
                for ti, a, b in zip(t, scl, sda):
                    f.write("%.9g,%.6g,%.6g\n" % (ti, a, b))
            import gui_app
            s = self._settings(True)
            s.file_path = path
            out = gui_app.run_offline_measurement(s, outdir=tmp)
        self.assertIsNone(out["level_normalization"])
        self.assertIsNone(out["level_warning"])
        self.assertTrue(out["decode_table"])


class ProtocolTitleSpecTest(unittest.TestCase):
    """Maintainer 2026-12-29: SMBus mode still showed the I2C title
    and the UM10204 spec dropdown."""

    def test_title_key_follows_protocol(self):
        import gui_model
        import i18n
        self.assertEqual(
            i18n.STRINGS[gui_model.title_key("smbus")]["zh"],
            "SMBus 電氣量測")
        self.assertEqual(
            i18n.STRINGS[gui_model.title_key("i2c")]["zh"],
            "I2C 電氣量測")
        self.assertIn("SMBus",
                      i18n.STRINGS[gui_model.title_key("smbus")]["en"])

    def test_smbus_spec_label_bilingual(self):
        import i18n
        entry = i18n.STRINGS["gui_app.smbus_spec_original_label"]
        self.assertIn("SMBus Specification 3.3.1", entry["zh"])
        self.assertIn("SMBus Specification 3.3.1", entry["en"])
        self.assertNotIn("UM10204", entry["zh"] + entry["en"])

    def test_html_export_uses_result_protocol(self):
        # Measure SMBus, then switch settings back to I2C and
        # export: the report title/standard must stay SMBus.
        import gui_app
        from gui_model import MeasurementSettings
        pack = SMBusProtocolPack()
        t, scl, sda = pack.synth_waveform({"dt_us": 0.05})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "smbus.csv")
            with open(path, "w", encoding="utf-8") as f:
                f.write("TIME,CH1,CH2\n")
                for ti, a, b in zip(t, scl, sda):
                    f.write("%.9g,%.6g,%.6g\n" % (ti, a, b))
            s = MeasurementSettings()
            s.source = "offline"
            s.protocol = "smbus"
            s.smbus_speed = "400k"
            s.file_path = path
            out = gui_app.run_offline_measurement(s, outdir=tmp)
            s.protocol = "i2c"  # user switches after measuring
            html_path = os.path.join(tmp, "report.html")
            gui_app.export_html_report(out, s, html_path)
            with open(html_path, encoding="utf-8") as f:
                html = f.read()
        self.assertIn("SMBus", html)
        self.assertIn("3.3.1", html)
        self.assertNotIn("UM10204", html)


class ResultSummaryLineTest(unittest.TestCase):
    """Source line follows the result meta, not current
    settings (Maintainer 2026-12-29 screenshot, top-right)."""

    def test_smbus_meta_line(self):
        import gui_model
        meta = {"source": "OFFLINE TEST DOUBLE (offline file x)",
                "protocol": "smbus", "mode": "100k",
                "smbus_speed": "100k", "smbus_vih": "legacy"}
        line = " · ".join(gui_model.result_summary_lines(meta))
        self.assertIn("SMBus", line)
        self.assertIn("100 kHz", line)
        self.assertIn("2.10", line)
        self.assertNotIn("Fm", line)
        self.assertNotIn("VDD", line)

    def test_i2c_meta_line(self):
        import gui_model
        meta = {"source": "LIVE (VISA x)", "protocol": "i2c",
                "mode": "Fm", "vdd": 5.0, "window_us": 400}
        line = " · ".join(gui_model.result_summary_lines(meta))
        self.assertIn("I2C", line)
        self.assertIn("Fm", line)
        self.assertIn("5.00", line)
        self.assertNotIn("SMBus", line)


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
