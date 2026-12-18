#!/usr/bin/env python3
"""Phase 2 curvequery comparison + settings tests (the developer, 2026-12-10).

Covers the curvequery (tektronix/curvequery, archived 2023-08-25)
pattern borrowings in waveform_fetch.py — patterns only, never a
runtime dependency — and the TekHSI GUI-switch settings store
(settings.py, the project owner 2026-12-10 23:11):

  * Mode 1 — source discovery + pre-download check:
    DATa:SOUrce:AVAILable? (4-5-6 manual p.491) and
    DISPlay:GLOBal:CH<x>:STATE? (manual p.502). Warning-only; the
    fetch still runs (our flow turns channels on at step 3).
  * Mode 2 — XScale formula: curvequery's
    offset = XZERO - PT_OFF * XINCR must equal our build_time_axis.
    (PT_OFF must not be ignored — manual Appendix D example has
    PT_OFF 625.)
  * Mode 3 — chunked CURVe? download with a progress callback
    (DATa:STARt/STOP windows, manual p.492). No tqdm dependency:
    the callback prints plain text; a caller may wrap it in tqdm.
  * NOT borrowed: curvequery's YScale from CH<x>:SCALE?/POSITION?
    (display scale) — our volts come from the preamble
    (YMULT/YOFF/YZERO) and the two must never be mixed.
  * settings.py: defaults (waveform_source=curve, i.e. the GUI
    switch defaults OFF), save/load round-trip, corrupt-file
    fallback to defaults.

Run:  python3 -m unittest discover -s tests -v
from phase2/.
"""
import json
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

import i2c_phase1 as p1
from acquisition import Stage1Flow
from fake_session import FakeSession
from instrument import build_time_axis
from settings import (default_settings, load_settings,
                      remember_resource, save_settings)
from waveform_fetch import (fetch_both_channels, fetch_channel,
                            preflight_sources)

FILES = os.path.join(_GOAL, "files")
# The public repo ships no real example captures: generic
# offline/FakeSession tests fall back to the synthetic fixture
# (fixtures/synth_i2c.csv, see fixtures/make_synth_i2c.py) when the
# real capture is absent.  Tests asserting exact real-capture
# (golden) values gate on HAS_REAL_* and skip instead.
FIXTURE = os.path.join(_HERE, "fixtures", "synth_i2c.csv")
REAL_I2C_ALL = os.path.join(FILES, "example_waveforms", "i2c_ALL.csv")
HAS_REAL_I2C_ALL = os.path.isfile(REAL_I2C_ALL)
I2C_ALL = REAL_I2C_ALL if HAS_REAL_I2C_ALL else FIXTURE


def _load_csv(path):
    t, ch = p1.load_tek_merged(path)
    return t, ch[1], ch[2]


class TestPreflightSources(unittest.TestCase):
    def test_happy_path_no_warnings(self):
        t, scl, sda = _load_csv(I2C_ALL)
        res, warnings = preflight_sources(FakeSession(t, scl, sda))
        self.assertEqual(warnings, [])
        self.assertTrue(res[1]["available"])
        self.assertTrue(res[1]["display_on"])
        self.assertTrue(res[2]["available"])
        self.assertTrue(res[2]["display_on"])

    def test_missing_source_warns_but_does_not_block(self):
        t, scl, sda = _load_csv(I2C_ALL)
        fake = FakeSession(t, scl, sda, available_sources="CH1")
        res, warnings = preflight_sources(fake)
        self.assertFalse(res[2]["available"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("CH2 is not listed", warnings[0])
        # Warning-only: the fetch still runs and returns data.
        t2, ch, _, w = fetch_both_channels(fake, len(t))
        self.assertEqual(len(ch[2]), len(t))
        self.assertTrue(any("CH2 is not listed" in x for x in w))

    def test_display_off_warns_but_does_not_block(self):
        t, scl, sda = _load_csv(I2C_ALL)
        fake = FakeSession(t, scl, sda, display_off=(2,))
        res, warnings = preflight_sources(fake)
        self.assertTrue(res[2]["available"])
        self.assertFalse(res[2]["display_on"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("display is OFF", warnings[0])

    def test_headed_reply_tolerated(self):
        # HEADer ON replies prefix "DATA:SOURCE:AVAILABLE " — the
        # channel list is the last whitespace token.
        t, scl, sda = _load_csv(I2C_ALL)
        fake = FakeSession(t, scl, sda,
                           available_sources="DATA:SOURCE:AVAILABLE CH1,CH2")
        res, warnings = preflight_sources(fake)
        self.assertEqual(warnings, [])
        self.assertTrue(res[1]["available"])


class TestXScaleFormula(unittest.TestCase):
    def test_offset_matches_curvequery_formula(self):
        # Manual Appendix D example: XINCR 80 ns, PT_OFF 625,
        # XZERO 0 -> offset = XZERO - PT_OFF*XINCR = -50 us.
        preamble = {"NR_PT": 1000, "XINCR": 80e-9, "XZERO": 0.0,
                    "PT_OFF": 625}
        t = build_time_axis(preamble)
        offset = preamble["XZERO"] - preamble["PT_OFF"] \
            * preamble["XINCR"]
        self.assertAlmostEqual(offset, -50e-6, places=12)
        self.assertAlmostEqual(t[0], offset, places=15)
        # Algebraically identical to curvequery's offset + slope*i,
        # but the operation order differs, so allow 1 fs of float
        # association noise (1e-15 s — far below any time scale here).
        np.testing.assert_allclose(
            t, offset + preamble["XINCR"] * np.arange(1000),
            rtol=0, atol=1e-15)

    def test_pt_off_zero_is_identity(self):
        preamble = {"NR_PT": 10, "XINCR": 1e-6, "XZERO": -2e-6,
                    "PT_OFF": 0}
        t = build_time_axis(preamble)
        self.assertAlmostEqual(t[0], -2e-6, places=15)
        np.testing.assert_allclose(
            t, -2e-6 + 1e-6 * np.arange(10), rtol=0, atol=1e-15)


class TestChunkedFetch(unittest.TestCase):
    def test_chunked_equals_single_read(self):
        t, scl, sda = _load_csv(I2C_ALL)
        n = len(t)
        fake1 = FakeSession(t, scl, sda)
        t1, ch1, _, _ = fetch_both_channels(fake1, n)
        progress = []
        fake2 = FakeSession(t, scl, sda)
        t2, ch2, _, _ = fetch_both_channels(
            fake2, n, chunk_points=1000,
            on_progress=lambda c, d, tot: progress.append((c, d, tot)))
        np.testing.assert_array_equal(t2, t1)
        np.testing.assert_array_equal(ch2[1], ch1[1])
        np.testing.assert_array_equal(ch2[2], ch1[2])
        # Progress is monotonic per channel and ends at n.
        for ch in (1, 2):
            done = [d for c, d, _ in progress if c == ch]
            self.assertEqual(done[-1], n)
            self.assertTrue(all(b > a for a, b in zip(done, done[1:])))
        # The chunk windows were actually written (not one read).
        writes = [c for _, c in fake2.log if c.startswith("DATa:STARt")]
        self.assertIn("DATa:STARt 1001", writes)
        last_start = ((n - 1) // 1000) * 1000 + 1
        self.assertIn("DATa:STARt %d" % last_start, writes)

    def test_chunk_larger_than_record_is_single_read(self):
        t, scl, sda = _load_csv(I2C_ALL)
        n = len(t)
        progress = []
        fake = FakeSession(t, scl, sda)
        _, ch, _, _ = fetch_both_channels(
            fake, n, chunk_points=n + 100,
            on_progress=lambda c, d, tot: progress.append((c, d, tot)))
        self.assertEqual(len(ch[1]), n)
        # One progress call per channel, already at 100%.
        self.assertEqual(progress, [(1, n, n), (2, n, n)])

    def test_chunk_points_zero_rejected(self):
        t, scl, sda = _load_csv(I2C_ALL)
        with self.assertRaises(ValueError):
            fetch_channel(FakeSession(t, scl, sda), 1, len(t),
                          chunk_points=0)

    def test_chunked_flow_records_same_values(self):
        # The flow-level path (Stage1Flow step10) with chunking
        # measures identically to the single-read path.
        from capability import CapabilityProfile
        t, scl, sda = _load_csv(I2C_ALL)
        items = p1.load_profile(p1.PROFILE_PATH, 5.0, "Fm")
        res_single, _ = p1.measure(*_fetch(FakeSession(t, scl, sda), t),
                                   5.0, items)
        res_chunk, _ = p1.measure(*_fetch(
            FakeSession(t, scl, sda), t, chunk_points=997), 5.0, items)
        for item in res_single:
            self.assertEqual(res_chunk[item]["pass"],
                             res_single[item]["pass"], item)
            if res_single[item]["value"] is not None:
                self.assertAlmostEqual(
                    res_chunk[item]["value"],
                    res_single[item]["value"], places=6, msg=item)


def _fetch(session, t, chunk_points=None):
    from waveform_fetch import fetch_both_channels as fbc
    t2, ch, _, _ = fbc(session, len(t), chunk_points=chunk_points)
    return t2, ch[1], ch[2]


class TestSettings(unittest.TestCase):
    def test_missing_file_gives_defaults(self):
        settings, warnings = load_settings(
            os.path.join(tempfile.gettempdir(), "no-such-settings.json"))
        self.assertEqual(settings, {"waveform_source": "curve",
                                    "hsi_host": None,
                                    "last_resource": None})
        self.assertEqual(warnings, [])

    def test_save_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            saved = save_settings(
                path, {"waveform_source": "hsi",
                       "hsi_host": "192.0.2.10:5000",
                       "unexpected_key": True})
            self.assertNotIn("unexpected_key", saved)
            loaded, warnings = load_settings(path)
            self.assertEqual(warnings, [])
            self.assertEqual(loaded["waveform_source"], "hsi")
            self.assertEqual(loaded["hsi_host"],
                             "192.0.2.10:5000")

    def test_invalid_values_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"waveform_source": "warp_drive",
                           "hsi_host": 12345}, f)
            loaded, _ = load_settings(path)
            self.assertEqual(loaded["waveform_source"], "curve")
            self.assertIsNone(loaded["hsi_host"])

    def test_corrupt_file_falls_back_with_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{not json")
            loaded, warnings = load_settings(path)
            self.assertEqual(loaded, default_settings())
            self.assertEqual(len(warnings), 1)
            self.assertIn("unreadable", warnings[0])

    def test_remember_resource_round_trip(self):
        # run-report §33: last successful resource is remembered
        # for discovery extras; other settings survive.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            save_settings(path, {"waveform_source": "hsi",
                                 "hsi_host": "192.0.2.10:5000"})
            self.assertTrue(remember_resource(
                path, "TCPIP::192.0.2.10::INSTR"))
            loaded, warnings = load_settings(path)
            self.assertEqual(warnings, [])
            self.assertEqual(loaded["last_resource"],
                             "TCPIP::192.0.2.10::INSTR")
            self.assertEqual(loaded["waveform_source"], "hsi")
            self.assertEqual(loaded["hsi_host"],
                             "192.0.2.10:5000")

    def test_remember_resource_best_effort(self):
        # No path / no resource / unwritable path: False, no raise
        # (a settings hiccup must never fail a live run).
        self.assertFalse(remember_resource(None, "USB0::x::INSTR"))
        self.assertFalse(remember_resource("/tmp/x.json", None))
        self.assertFalse(remember_resource(
            os.path.join(tempfile.gettempdir(),
                         "no-such-dir-xyz", "settings.json"),
            "USB0::x::INSTR"))


if __name__ == "__main__":
    unittest.main()
