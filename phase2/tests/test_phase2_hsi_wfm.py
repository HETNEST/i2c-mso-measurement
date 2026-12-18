#!/usr/bin/env python3
"""Phase 2 TekHSI / tm_data_types comparison tests (the developer, 2026-12-10).

Covers the tm_devices + TekHSI + tm_data_types comparison work:
  * TekHSI fetch adapter (hsi_fetch.py) returns the same contract
    as VISA CURVe? (waveform_fetch.py) and the same measurement
    values on real captures, via a FakeTekHSI offline double.
  * Capability gating: MSO46B (MSO4B) may use HSI, MSO24 may not;
    DPO1/MSO2/MDO3 never take the HSI path.
  * Degradation: an HSI runtime failure falls back to CURVe? and is
    logged; an explicit HSI request on an unsupported model is a
    hard error, not a silent downgrade.
  * tm_data_types WFM reader (wfm_isf.read_wfm) parses a real WFM#003
    sample file; the old "refused without sample" behaviour is kept
    for garbage files and for a missing tm_data_types install.
  * LiveSession connect now clears a stale VISA output buffer
    (tm_devices practice), best-effort.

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
from fake_session import FakeSession, DEFAULT_IDN, DEFAULT_LICENSES
from hsi_fetch import (fetch_both_channels_hsi, host_from_resource,
                       hsi_supported, HSI_DEFAULT_PORT)
from live_session import LiveSession
from waveform_fetch import fetch_both_channels
from wfm_isf import (detect_format, read_wfm, UnsupportedFormatError,
                     TM_DATA_TYPES_INSTALL_HINT)

try:
    import tm_data_types  # noqa: F401
    HAS_TM_DATA_TYPES = True
except ImportError:
    HAS_TM_DATA_TYPES = False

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
REAL_TEK000 = os.path.join(FILES, "example_waveforms", "Tek000_ALL.csv")
HAS_REAL_TEK000 = os.path.isfile(REAL_TEK000)
TEK000 = REAL_TEK000 if HAS_REAL_TEK000 else FIXTURE
SINE_WFM = os.path.join(
    FILES, "reference-repos", "TekHSI", "examples", "sample_waveforms",
    "test_sine.wfm")

MSO24_IDN = "TEKTRONIX,MSO24,C000001,CF:91.1CT FV:2.0.0-release.1"


class FakeAnalogWaveform:
    """Minimal AnalogWaveform stand-in: only the attributes
    hsi_fetch reads (the same duck-type TekHSIConnect.get_data
    returns)."""

    def __init__(self, t, volts, name):
        self.normalized_horizontal_values = np.asarray(t, dtype=float)
        self.normalized_vertical_values = np.asarray(volts, dtype=float)
        self.x_axis_spacing = float(np.median(np.diff(self.normalized_horizontal_values))) \
            if len(t) > 1 else 0.0
        self.source_name = name


class FakeTekHSI:
    """Offline double for TekHSIConnect. Mirrors real TekHSI
    semantics: the time axis starts at 0 (first sample), unlike the
    CURVe? path which starts at XZERO (trigger-relative)."""

    def __init__(self, t, scl_v, sda_v, fail=False):
        t = np.asarray(t, dtype=float)
        self.t0 = t - t[0]
        self.waves = {"ch1": np.asarray(scl_v, dtype=float),
                      "ch2": np.asarray(sda_v, dtype=float)}
        self.fail = fail

    @contextlib.contextmanager
    def access_stopped_data(self):
        if self.fail:
            raise RuntimeError("HSI server unreachable (simulated)")
        yield self

    def get_data(self, name):
        if self.fail:
            raise RuntimeError("HSI server unreachable (simulated)")
        return FakeAnalogWaveform(self.t0, self.waves[name], name)


def _load_csv(path):
    t, ch = p1.load_tek_merged(path)
    return t, ch[1], ch[2]


def _measure_counts(results):
    n_pass = sum(1 for r in results.values() if r["pass"] is True)
    n_fail = sum(1 for r in results.values() if r["pass"] is False)
    n_na = sum(1 for r in results.values() if r["pass"] is None)
    return n_pass, n_fail, n_na


class TestHostParsing(unittest.TestCase):
    def test_tcpip_variants(self):
        self.assertEqual(host_from_resource("TCPIP::192.0.2.10::INSTR"),
                         "192.0.2.10")
        self.assertEqual(
            host_from_resource("TCPIP0::192.0.2.10::inst0::INSTR"),
            "192.0.2.10")

    def test_usb_and_empty_have_no_host(self):
        self.assertIsNone(host_from_resource(
            "USB::0x0699::0x0527::C000000::INSTR"))
        self.assertIsNone(host_from_resource(""))
        self.assertIsNone(host_from_resource(None))

    def test_default_port(self):
        self.assertEqual(HSI_DEFAULT_PORT, 5000)


class TestHSIGate(unittest.TestCase):
    def _identified_cap(self, idn, licenses=""):
        cap = CapabilityProfile()
        cap.identify(idn, licenses)
        return cap

    def test_mso46b_supported(self):
        cap = self._identified_cap(DEFAULT_IDN, DEFAULT_LICENSES)
        self.assertEqual(cap.model, "MSO46B")
        self.assertTrue(hsi_supported(cap))
        self.assertTrue(cap.hsi_supported())

    def test_mso24_not_supported(self):
        cap = self._identified_cap(MSO24_IDN)
        self.assertEqual(cap.model, "MSO24")
        self.assertFalse(hsi_supported(cap))
        self.assertFalse(cap.hsi_supported())

    def test_unidentified_capability_is_not_supported(self):
        self.assertFalse(hsi_supported(CapabilityProfile()))


class TestHSIFetch(unittest.TestCase):
    def _both_paths(self, csv_path):
        t, scl, sda = _load_csv(csv_path)
        fake = FakeSession(t, scl, sda)
        t_c, ch_c, _, _ = fetch_both_channels(fake, len(t))
        hsi = FakeTekHSI(t, scl, sda)
        t_h, ch_h, pre_h, w_h = fetch_both_channels_hsi(hsi)
        return (t, scl, sda), (t_c, ch_c), (t_h, ch_h, pre_h, w_h)

    def test_hsi_matches_curve_arrays_and_measurements(self):
        # Tek000 is (11, 2, 0) since the tVD;ACK ACK-only rule
        # (the project owner 2026-12-11 11:23): the old NACK worst failed, the
        # ACK-only worst passes.
        # Without the real Tek000, TEK000 is the synthetic fixture
        # (10/2/1 like i2c_ALL); the HSI-vs-CURVe? equality below
        # is the point of the test either way.
        tek000_expected = (11, 2, 0) if HAS_REAL_TEK000 else (10, 2, 1)
        for csv_path, expected in ((I2C_ALL, (10, 2, 1)),
                                   (TEK000, tek000_expected)):
            (t, scl, sda), (t_c, ch_c), (t_h, ch_h, pre_h, w_h) = \
                self._both_paths(csv_path)
            # Same voltages within the 16-bit CURVe? round-trip
            # (FakeSession re-encodes to BYT_NR 2 codes: 1 LSB is
            # ~7.6e-05 V at this scaling); time axes differ only by
            # the origin (HSI starts at 0, CURVe? at XZERO).
            np.testing.assert_allclose(ch_h[1], ch_c[1], rtol=0,
                                       atol=1e-4)
            np.testing.assert_allclose(ch_h[2], ch_c[2], rtol=0,
                                       atol=1e-4)
            np.testing.assert_allclose(t_h - t_h[0], t_c - t_c[0],
                                       rtol=0, atol=1e-12)
            self.assertEqual(t_h[0], 0.0)
            self.assertLess(t_c[0], 0.0)
            self.assertEqual(pre_h[1]["SOURCE"], "tekhsi")
            self.assertEqual(w_h, [])
            # Same measurement values on both paths. The CURVe?
            # round-trip quantises voltages to 16-bit codes (1 LSB
            # ~76 uV); that shifts the interpolated 30%/70% crossing
            # times by a few ps, so compare in SI units with an
            # absolute tolerance of 0.05 ns for times (1 Hz for
            # frequencies) — far below any limit or margin, and
            # Pass/Fail is asserted exactly below.
            items = p1.load_profile(p1.PROFILE_PATH, 5.0, "Fm")
            res_c, _ = p1.measure(t_c, ch_c[1], ch_c[2], 5.0, items)
            res_h, _ = p1.measure(t_h, ch_h[1], ch_h[2], 5.0, items)
            self.assertEqual(set(res_h), set(res_c))
            _SI = {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1.0,
                   "Hz": 1.0, "kHz": 1e3, "MHz": 1e6}
            for item in res_c:
                self.assertEqual(res_h[item]["pass"],
                                 res_c[item]["pass"], item)
                if res_c[item]["value"] is None:
                    self.assertIsNone(res_h[item]["value"], item)
                else:
                    unit = items[item]["unit"]
                    scale = _SI[unit]
                    atol_si = 5e-11 if unit in ("ns", "us", "ms", "s") \
                        else 1.0
                    np.testing.assert_allclose(
                        res_h[item]["value"] * scale,
                        res_c[item]["value"] * scale,
                        rtol=1e-6, atol=atol_si, err_msg=item)
            self.assertEqual(_measure_counts(res_h), expected)

    def test_hsi_flow_happy_path_records_fetch_path(self):
        t, scl, sda = _load_csv(TEK000)
        flow = Stage1Flow(FakeSession(t, scl, sda), CapabilityProfile(),
                          fetch_mode="hsi",
                          hsi=FakeTekHSI(t, scl, sda))
        t_out, ch = flow.run()
        self.assertEqual(flow.live_meta["fetch_path"], "tekhsi")
        self.assertEqual(t_out[0], 0.0)
        self.assertEqual(len(ch[1]), len(t))

    def test_hsi_runtime_failure_falls_back_to_curve(self):
        t, scl, sda = _load_csv(TEK000)
        flow = Stage1Flow(FakeSession(t, scl, sda), CapabilityProfile(),
                          fetch_mode="hsi",
                          hsi=FakeTekHSI(t, scl, sda, fail=True))
        t_out, ch = flow.run()
        self.assertEqual(flow.live_meta["fetch_path"], "curve")
        degraded = [s for s in flow.log.steps
                    if s["step"] == "10-fetch"
                    and s["status"] == "degraded"]
        self.assertTrue(any("falling back to VISA CURVe?" in
                            (s["detail"] or "") for s in degraded))
        # CURVe? round-trip quantises to 16-bit codes (1 LSB).
        np.testing.assert_allclose(ch[1], scl, rtol=0, atol=1e-4)

    def test_hsi_on_unsupported_model_is_hard_error(self):
        t, scl, sda = _load_csv(TEK000)
        fake = FakeSession(t, scl, sda, idn=MSO24_IDN, licenses="")
        flow = Stage1Flow(fake, CapabilityProfile(), fetch_mode="hsi",
                          hsi=FakeTekHSI(t, scl, sda))
        flow.step1_identify()
        self.assertEqual(flow.cap.model, "MSO24")
        with self.assertRaises(FlowError):
            flow.step10_fetch()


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
            with LiveSession("TCPIP::192.0.2.10::INSTR") as s:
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
            with LiveSession("TCPIP::192.0.2.10::INSTR") as s:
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
            with LiveSession("TCPIP::192.0.2.10::INSTR") as s:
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
                return ["TCPIP::192.0.2.10::INSTR"]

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
            with LiveSession("TCPIP::192.0.2.10::INSTR") as s:
                self.assertIsNotNone(s._inst)
            self.assertEqual(stub.calls, [()])
        finally:
            live_session.require_pyvisa = orig

    def test_explicit_backend_is_passed_through(self):
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            with LiveSession("TCPIP::192.0.2.10::INSTR",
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
            self.assertEqual(res, ["TCPIP::192.0.2.10::INSTR"])
            self.assertEqual(stub.calls, [()])
        finally:
            live_session.require_pyvisa = orig

    def test_list_resources_explicit_backend(self):
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            res = live_session.list_resources("@py")
            self.assertEqual(res, ["TCPIP::192.0.2.10::INSTR"])
            self.assertEqual(stub.calls, [("@py",)])
        finally:
            live_session.require_pyvisa = orig

    def test_no_call_ever_passes_none(self):
        # Belt and braces: even if the exact call list changes, a
        # None argument must never reach ResourceManager again.
        live_session, stub = self._stub_pyvisa()
        orig = self._patched(live_session, stub)
        try:
            with LiveSession("TCPIP::192.0.2.10::INSTR"):
                pass
            live_session.list_resources()
            for call in stub.calls:
                self.assertNotIn(None, call)
        finally:
            live_session.require_pyvisa = orig


class TestWfmFetchRoute(unittest.TestCase):
    """v15 WFM file route (the project owner 2026-12-11 16:27, run-report
    §26): SAVe:WAVEform ALL -> Temp_ch1.WFM/Temp_ch2.WFM on the
    scope -> READFile to the PC -> parse -> measure. The parser
    is monkeypatched where a real MSO46B WFM would be needed
    (none exists yet — D-4); TestWfmViaTmDataTypes covers the
    real parser on the sample file."""

    def test_cli_fetch_defaults_to_curve(self):
        # the project owner 2026-12-11 16:53: default stays CURVe?
        # (efficiency first); WFM retained as --fetch wfm.
        parser = run_live.build_arg_parser()
        self.assertEqual(parser.parse_args([]).fetch, "curve")
        self.assertEqual(
            parser.parse_args(["--fetch", "wfm"]).fetch, "wfm")

    def test_cli_hsi_fetch_conflict_and_chunk_rejected(self):
        for argv in (["run_live.py", "--resource", "TCPIP::x::INSTR",
                      "--hsi", "--fetch", "curve"],
                     ["run_live.py", "--resource", "TCPIP::x::INSTR",
                      "--fetch", "wfm",
                      "--chunk-points", "1000"]):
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
