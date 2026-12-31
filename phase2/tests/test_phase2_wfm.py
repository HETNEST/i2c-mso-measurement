#!/usr/bin/env python3
"""Phase 2 WFM / tm_data_types tests (Developer, 2026-12-10).

Covers:
  * tm_data_types WFM reader (wfm_isf.read_wfm) parses a real WFM#003
    sample file; the old "refused without sample" behaviour is kept
    for garbage files and for a missing tm_data_types install.
  * LiveSession connect now clears a stale VISA output buffer
    (tm_devices practice), best-effort.
  * WFM fetch route (SAVe:WAVEform ALL -> READFile -> parse) and
    CLI fetch defaults (CURVe? default, --fetch wfm retained).

Run:  python3 -m unittest discover -s tests -v
from phase2/. WFM tests that need tm_data_types are skipped when the
package is absent (system python); run them with the reference venv:
  ~/workspace/venvs/tm-refs/bin/python -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1
import acquisition
import run_live
from acquisition import Stage1Flow, FlowError
from capability import CapabilityProfile
from fake_session import FakeSession
from live_session import LiveSession
from wfm_isf import (detect_format, read_wfm, UnsupportedFormatError,
                     TM_DATA_TYPES_INSTALL_HINT)

try:
    import tm_data_types  # noqa: F401
    HAS_TM_DATA_TYPES = True
except ImportError:
    HAS_TM_DATA_TYPES = False

FILES = os.path.join(_GOAL, "files")
I2C_ALL = os.path.join(FILES, "example_waveforms", "i2c_ALL.csv")
TEK000 = os.path.join(FILES, "example_waveforms", "Tek000_ALL.csv")
import glob as _glob
_sine_hits = _glob.glob(os.path.join(
    FILES, "reference-repos", "*", "examples", "sample_waveforms",
    "test_sine.wfm"))
SINE_WFM = _sine_hits[0] if _sine_hits else os.path.join(
    FILES, "reference-repos", "test_sine.wfm")


def _load_csv(path):
    t, ch = p1.load_tek_merged(path)
    return t, ch[1], ch[2]


@unittest.skipUnless(HAS_TM_DATA_TYPES,
                     "tm_data_types not installed (reference venv only)")
class TestWfmViaTmDataTypes(unittest.TestCase):
    def test_read_sine_wfm_sample(self):
        self.assertEqual(detect_format(SINE_WFM), "wfm")
        t, v = read_wfm(SINE_WFM)
        self.assertEqual(len(t), 1000)
        self.assertEqual(len(v), 1000)
        self.assertTrue(np.all(np.diff(t) > 0))
        # Sine fixture: +/-0.5 V, zero mean.
        self.assertAlmostEqual(float(np.max(v)), 0.5, places=6)
        self.assertAlmostEqual(float(np.min(v)), -0.5, places=6)
        self.assertAlmostEqual(float(np.mean(v)), 0.0, places=2)


class TestWfmRefusals(unittest.TestCase):
    def test_garbage_wfm_still_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.wfm")
            # Real .wfm layout: 2-byte endian marker, then the
            # 8-byte ":WFM#001" version string at offset 2 — the
            # garbage keeps a valid-looking header but no valid body.
            with open(path, "wb") as f:
                f.write(b"\x0f\x0f:WFM#001" + b"\x00" * 100)
            self.assertEqual(detect_format(path), "wfm")
            with self.assertRaises(UnsupportedFormatError):
                read_wfm(path)

    def test_missing_library_hint(self):
        # Without tm_data_types the error must name the install, not
        # fail with an ImportError traceback.
        if HAS_TM_DATA_TYPES:
            self.skipTest("tm_data_types is installed here")
        with self.assertRaises(UnsupportedFormatError) as ctx:
            read_wfm(SINE_WFM)
        self.assertIn("tm-data-types", str(ctx.exception))


class TestBufferClearOnConnect(unittest.TestCase):
    def _stub_pyvisa(self, stb_value=0x10, stb_raises=False):
        import live_session

        class StubResource:
            def __init__(self):
                self.timeout = None
                self.clears = 0
                self.closed = False

            def read_stb(self):
                if stb_raises:
                    raise RuntimeError("STB read failed (simulated)")
                return stb_value

            def clear(self):
                self.clears += 1

            def close(self):
                self.closed = True

        class StubRM:
            def __init__(self):
                self.inst = StubResource()

            def open_resource(self, resource):
                return self.inst

            def close(self):
                pass

        class StubPyvisa:
            def __init__(self):
                self.rm = StubRM()

            def ResourceManager(self, backend=None):
                return self.rm

        stub = StubPyvisa()
        return live_session, stub

    def test_stale_buffer_is_cleared(self):
        live_session, stub = self._stub_pyvisa(stb_value=0x10)
        orig = live_session.require_pyvisa
        live_session.require_pyvisa = lambda: stub
        try:
            with LiveSession("TCPIP::10.0.0.1::INSTR") as s:
                self.assertEqual(s._inst.clears, 1)
                self.assertTrue(any("stale data" in text
                                    for _, text in s.log))
        finally:
            live_session.require_pyvisa = orig

    def test_clean_buffer_still_cleared_and_no_stale_note(self):
        live_session, stub = self._stub_pyvisa(stb_value=0x00)
        orig = live_session.require_pyvisa
        live_session.require_pyvisa = lambda: stub
        try:
            with LiveSession("TCPIP::10.0.0.1::INSTR") as s:
                self.assertEqual(s._inst.clears, 1)
                self.assertFalse(any("stale data" in text
                                     for _, text in s.log))
        finally:
            live_session.require_pyvisa = orig

    def test_clear_failure_does_not_break_connect(self):
        live_session, stub = self._stub_pyvisa(stb_raises=True)
        orig = live_session.require_pyvisa
        live_session.require_pyvisa = lambda: stub
        try:
            with LiveSession("TCPIP::10.0.0.1::INSTR") as s:
                self.assertIsNotNone(s._inst)
                self.assertTrue(any("clear skipped" in text
                                    for _, text in s.log))
        finally:
            live_session.require_pyvisa = orig


class TestBackendNoneRegression(unittest.TestCase):
    """2026-12-11 S1 crash: LiveSession passed visa_backend=None
    straight into pyvisa.ResourceManager(None); pyvisa 1.16.2
    open_visa_library() rsplit()s the argument and raised
    AttributeError: 'NoneType' object has no attribute 'rsplit'.
    None must become a bare ResourceManager() call. The stub records
    the exact call args so a None argument cannot hide again."""

    def _stub_pyvisa(self):
        import live_session

        class StubResource:
            def __init__(self):
                self.timeout = None
                self.closed = False

            def read_stb(self):
                return 0x00

            def clear(self):
                pass

            def close(self):
                self.closed = True

        class StubRM:
            def __init__(self):
                self.inst = StubResource()

            def open_resource(self, resource):
                return self.inst

            def list_resources(self):
                return ["TCPIP::10.0.0.1::INSTR"]

            def close(self):
                pass

        class StubPyvisa:
            def __init__(self):
                self.rm = StubRM()
                self.calls = []

            def ResourceManager(self, *args):
                self.calls.append(args)
                return self.rm

        stub = StubPyvisa()
        return live_session, stub

    def _patched(self, live_session, stub):
        orig = live_session.require_pyvisa
        live_session.require_pyvisa = lambda: stub
        return orig

    def test_default_backend_calls_resource_manager_with_no_args(self):
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            with LiveSession("TCPIP::10.0.0.1::INSTR") as s:
                self.assertIsNotNone(s._inst)
            self.assertEqual(stub.calls, [()])
        finally:
            live_session.require_pyvisa = orig

    def test_explicit_backend_is_passed_through(self):
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            with LiveSession("TCPIP::10.0.0.1::INSTR",
                             visa_backend="@py") as s:
                self.assertIsNotNone(s._inst)
            self.assertEqual(stub.calls, [("@py",)])
        finally:
            live_session.require_pyvisa = orig

    def test_list_resources_default_calls_no_args(self):
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            res = live_session.list_resources()
            self.assertEqual(res, ["TCPIP::10.0.0.1::INSTR"])
            self.assertEqual(stub.calls, [()])
        finally:
            live_session.require_pyvisa = orig

    def test_list_resources_explicit_backend(self):
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            res = live_session.list_resources("@py")
            self.assertEqual(res, ["TCPIP::10.0.0.1::INSTR"])
            self.assertEqual(stub.calls, [("@py",)])
        finally:
            live_session.require_pyvisa = orig

    def test_no_call_ever_passes_none(self):
        # Belt and braces: even if the exact call list changes, a
        # None argument must never reach ResourceManager again.
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            with LiveSession("TCPIP::10.0.0.1::INSTR"):
                pass
            live_session.list_resources()
            for call in stub.calls:
                self.assertNotIn(None, call)
        finally:
            live_session.require_pyvisa = orig


class TestWfmFetchRoute(unittest.TestCase):
    """v15 WFM file route (Maintainer 2026-12-11 16:27, run-report
    §26): SAVe:WAVEform ALL -> Temp_ch1.WFM/Temp_ch2.WFM on the
    scope -> READFile to the PC -> parse -> measure. The parser
    is monkeypatched where a real MSO46B WFM would be needed
    (none exists yet — D-4); TestWfmViaTmDataTypes covers the
    real parser on the sample file."""

    def test_cli_fetch_defaults_to_curve(self):
        # Maintainer 2026-12-11 16:53: default stays CURVe?
        # (efficiency first); WFM retained as --fetch wfm.
        parser = run_live.build_arg_parser()
        self.assertEqual(parser.parse_args([]).fetch, "curve")
        self.assertEqual(
            parser.parse_args(["--fetch", "wfm"]).fetch, "wfm")

    def test_cli_chunk_points_rejected_with_wfm(self):
        for argv in (["run_live.py", "--resource", "TCPIP::x::INSTR",
                      "--fetch", "wfm",
                      "--chunk-points", "1000"],):
            with mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_live.main(), 2, argv)

    def test_install_hint_preserves_phase1_pins(self):
        self.assertIn("--no-deps tm-data-types==0.6.0",
                      TM_DATA_TYPES_INSTALL_HINT)
        self.assertIn("do NOT plain", TM_DATA_TYPES_INSTALL_HINT)

    def test_fake_session_filesystem_model(self):
        t, scl, sda = _load_csv(I2C_ALL)
        s = FakeSession(t, scl, sda,
                        wfm_files={1: b"WFM-CH1", 2: b"WFM-CH2"},
                        scope_dirs={"C:/"})
        s.write('FILESystem:MKDir "C:/Temp"')
        self.assertEqual(s.drain_errors(), [])
        s.write('FILESystem:CWD "C:/Temp"')
        s.write("SAVe:WAVEform:GATing NONe")
        s.write('SAVe:WAVEform ALL,"C:/Temp/Temp.WFM"')
        self.assertEqual(s.drain_errors(), [])
        listing = s.query("FILESystem:DIR?")
        self.assertIn('"Temp_ch1.WFM"', listing)
        self.assertIn('"Temp_ch2.WFM"', listing)
        self.assertEqual(
            s.query_binary('FILESystem:READFile '
                           '"C:/Temp/Temp_ch1.WFM"'), b"WFM-CH1")
        self.assertEqual(
            s.query_binary('FILESystem:READFile '
                           '"C:/Temp/Temp_ch2.WFM"'), b"WFM-CH2")
        s.write('FILESystem:DELEte "C:/Temp/Temp_ch1.WFM"')
        self.assertNotIn("Temp_ch1.WFM", s.query("FILESystem:DIR?"))
        # MKDir on an existing directory errors (the flow tolerates
        # it only after CWD+DIR? verification).
        s.write('FILESystem:MKDir "C:/Temp"')
        self.assertTrue(s.drain_errors())

    def _wfm_flow(self, tmp, wfm_files, **fake_kw):
        t, scl, sda = _load_csv(I2C_ALL)
        s = FakeSession(t, scl, sda, wfm_files=wfm_files, **fake_kw)
        flow = Stage1Flow(s, CapabilityProfile(), fetch_mode="wfm",
                          wfm_outdir=tmp, wfm_stem="live_S1_test")
        return s, flow, (t, scl, sda)

    def test_wfm_route_finish_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Stale files from a previous run must not satisfy the
            # DIR? confirmation or leak into the PC outputs.
            s, flow, (t, scl, sda) = self._wfm_flow(
                tmp, {1: b"NEW-WFM-CH1", 2: b"NEW-WFM-CH2"},
                scope_files={"C:/Temp/Temp_ch1.WFM": b"STALE",
                             "C:/Temp/Temp_ch2.WFM": b"STALE"})

            def fake_read_wfm(path):
                with open(path, "rb") as f:
                    data = f.read()
                return t, (scl if b"CH1" in data else sda)

            with mock.patch.object(acquisition, "read_wfm",
                                   fake_read_wfm):
                tt, ch = flow.run()
            flow.step13_disconnect()
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                out = run_live.finish_live_run(
                    flow, tt, ch, 5.0, "Fm", tmp,
                    source_label="LIVE (test double)",
                    stem="live_S1_test",
                    raw_waveform_files=flow.waveform_files,
                    write_waveform_csv_file=False)
            self.assertEqual(out["summary"], (10, 2, 1))
            self.assertTrue(os.path.exists(out["csv"]))
            self.assertTrue(os.path.exists(out["json"]))
            self.assertFalse(os.path.exists(
                os.path.join(tmp, "live_S1_test_waveform.csv")))
            for ch_no, want in ((1, b"NEW-WFM-CH1"),
                                (2, b"NEW-WFM-CH2")):
                path = os.path.join(
                    tmp, "live_S1_test_ch%d.WFM" % ch_no)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), want)
            with open(out["json"], encoding="utf-8") as f:
                meta = json.load(f)["live_meta"]
            self.assertEqual(meta["fetch_path"], "wfm")
            self.assertEqual(meta["waveform_files"],
                             ["live_S1_test_ch1.WFM",
                              "live_S1_test_ch2.WFM"])
            self.assertEqual(meta["fetch"]["scope_files"],
                             {"1": "Temp_ch1.WFM",
                              "2": "Temp_ch2.WFM"})
            timing = meta["fetch"]["timing_s"]
            for key in ("readback_s", "scope_setup_s",
                        "scope_save_s", "readfile_s",
                        "scope_cleanup_s", "parse_s", "total_s"):
                self.assertIn(key, timing)
                self.assertGreaterEqual(timing[key], 0.0)
            self.assertGreaterEqual(
                timing["total_s"],
                timing["scope_save_s"] + timing["readfile_s"]
                + timing["parse_s"])
            self.assertIn("fetch timing (wfm): total",
                          stdout.getvalue())
            self.assertIn("scope save", stdout.getvalue())
            self.assertIn("READFile+PC write", stdout.getvalue())
            self.assertIn("WFM parse", stdout.getvalue())
            # Scope temp files deleted, CWD restored.
            self.assertEqual(s.scope_files, {})
            self.assertEqual(s.scope_cwd, "C:/")
            writes = [c for d, c in s.log if d == ">"]
            order = [writes.index(c) for c in (
                "SAVe:WAVEform:GATing NONe",
                'SAVe:WAVEform ALL,"C:/Temp/Temp.WFM"')]
            reads = [c for d, c in s.log
                     if d == ">" and "READFile" in c]
            self.assertLess(order[0], order[1])
            self.assertEqual(
                reads,
                ['FILESystem:READFile "C:/Temp/Temp_ch1.WFM" '
                 '? (binary)',
                 'FILESystem:READFile "C:/Temp/Temp_ch2.WFM" '
                 '? (binary)'])

    def test_wfm_parse_failure_keeps_pc_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, flow, _ = self._wfm_flow(
                tmp, {1: b"not a wfm ch1", 2: b"not a wfm ch2"},
                scope_dirs={"C:/"})
            with self.assertRaises(FlowError) as cm:
                flow.run()
            msg = str(cm.exception)
            self.assertIn("live_S1_test_ch1.WFM", msg)
            self.assertIn("live_S1_test_ch2.WFM", msg)
            self.assertIn("measurement not run", msg)
            for ch_no in (1, 2):
                path = os.path.join(
                    tmp, "live_S1_test_ch%d.WFM" % ch_no)
                self.assertTrue(os.path.exists(path), path)
            self.assertEqual(s.scope_files, {})
            self.assertEqual(s.scope_cwd, "C:/")


if __name__ == "__main__":
    unittest.main(verbosity=2)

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
