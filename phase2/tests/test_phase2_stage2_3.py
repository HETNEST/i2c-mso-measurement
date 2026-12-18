#!/usr/bin/env python3
"""
Phase 2 Stage 2 + Stage 3 tests (the developer, 2026-12-10).

Offline only (FakeSession + real offline CSVs). Nothing here
connects to an instrument.

Coverage:
  F1  statistics std is the SAMPLE std (n-1), n=1 -> None;
      independent recomputation over the three captures
      (TC-STA-01 / TC-STA-04).
  F3  cross_capture_worst matches the reviewer §4 expected values
      (TC-STA-02).
  F2  sampling_uncertainty flags Tek001 tr (inconclusive) and tf
      (direction_only).
  W0' G2 functional verification: pass path (bus trigger allowed,
      source SUP4-SREMBD), fail path (degraded fallback), blocked
      path (W0' not run -> FlowError).
  Stage 2 event table: fetch -> discover -> parse -> cross-check
      (bytes + boundaries match on Tek000).
  Stage 2 built-in cross-check: 6/6 match on Tek000 medians;
      a deliberately offset value is flagged, never a flow failure.
  Stage 3 traceability acceptance: Tek000 tVD;ACK 0.118 us (ACK-only
      pool, the project owner 2026-12-11 11:23) -> packet 0x50 (A0 17 A1 3E,
      direct); Tek001 tVD;DAT 3.553 us -> its packet (direct).
  Stage 3 decode table: Tek000 has packets 0x50 + 0x79; full-text
      search (D-5) finds by address / data / NACK; CSV round-trip.
  Stage 3 HTML report: values identical to the result CSV
      (TC-HTML-01); no external references (TC-HTML-03).
  Cursors: commands carry the G5-fallback verification flag and a
      BPosition + DELTa? fallback (live 2026-12-11: APOSition write
      accepted, WAVEform readbacks are the 9.91E+37 sentinel).
  Real event table (G6-2): the live TEK000.CSV export (399 lines)
      parses to 393 rows with the true header at row 4; 10-bit
      addresses kept raw; Latin-1 µ times recovered.
  Reference-example cross-check (2026-12-10): 5 Series HardCopy
  (SAVe:IMAGe -> *OPC? -> READFile -> DELEte) and MDO SimplePlot
  (single acquisition, WFMOutpre? + CURVe?, preamble conversion,
  HEADer 0, no AUTOSet) against instrument.py / waveform_fetch.py /
  acquisition.py / cursors.py.
"""
import collections
import csv
import json
import os
import shutil
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import numpy as np  # noqa: E402
import i2c_phase1 as p1  # noqa: E402
import statistics as p2stats  # noqa: E402
from capability import CapabilityProfile  # noqa: E402
from fake_session import FakeSession  # noqa: E402
from acquisition import (Stage2Flow, FlowError,  # noqa: E402
                         parse_trigger_state)
from instrument import parse_wfmoutpre  # noqa: E402
from live_measure import sampling_uncertainty  # noqa: E402
import builtin_check  # noqa: E402
import cursors  # noqa: E402
import decode_table  # noqa: E402
import event_table  # noqa: E402
from trigger import (verify_bus_trigger_functional,  # noqa: E402
                     degraded_trigger_plan)

FILES = os.path.join(_GOAL, "files", "example_waveforms")
# The public repo ships no real example captures: generic
# offline/FakeSession tests fall back to the synthetic fixture
# (fixtures/synth_i2c.csv, see fixtures/make_synth_i2c.py) when the
# real capture is absent.  Tests asserting exact real-capture
# (golden) values gate on HAS_REAL_* and skip instead.
FIXTURE = os.path.join(_HERE, "fixtures", "synth_i2c.csv")
REAL_CAPTURES = {
    "i2c_ALL": os.path.join(FILES, "i2c_ALL.csv"),
    "Tek000": os.path.join(FILES, "Tek000_ALL.csv"),
    "Tek001": os.path.join(FILES, "Tek001_ALL.csv"),
}
HAS_REAL_CAPTURE = {name: os.path.isfile(path)
                    for name, path in REAL_CAPTURES.items()}
HAS_ALL_REAL_CAPTURES = all(HAS_REAL_CAPTURE.values())
# Generic flow tests may run on the fixture in place of i2c_ALL /
# Tek000; Tek001 (16 ns sampling, golden values) has no fixture
# stand-in, so tests needing it gate on HAS_REAL_CAPTURE["Tek001"].
CAPTURES = {
    "i2c_ALL": (REAL_CAPTURES["i2c_ALL"]
                if HAS_REAL_CAPTURE["i2c_ALL"] else FIXTURE),
    "Tek000": (REAL_CAPTURES["Tek000"]
               if HAS_REAL_CAPTURE["Tek000"] else FIXTURE),
    "Tek001": REAL_CAPTURES["Tek001"],
}

# the reviewer §4 cross-capture worst expected values (margin-smallest
# across the three captures). Values are (capture, value, margin)
# in the item's unit; tBUF n=2 (i2c_ALL n/a excluded).
LIZ_CROSS_WORST = {
    "fSCL": ("i2c_ALL", 207.3378, 192.6622),
    "tHD;STA": ("Tek001", 2.487, 1.887),
    "tLOW": ("Tek001", 2.382, 1.082),
    "tHIGH": ("Tek001", 2.168, 1.568),
    "tSU;STA": ("Tek001", 2.189, 1.589),
    "tHD;DAT": ("Tek001", 0.110, 0.110),
    "tSU;DAT": ("Tek001", 1232.0, 1132.0),
    "tr": ("Tek001", 297.8, 2.2),
    "tf": ("Tek000", 1.386, -16.8),
    "tSU;STO": ("Tek001", 2.504, 1.904),
    "tBUF": ("Tek001", 24.202, 22.902),
    "tVD;DAT": ("Tek001", 3.553, -2.653),
    "tVD;ACK": ("Tek001", 1.262, -0.362),
}

_cache = {}


def _measure(name):
    if name not in _cache:
        t, ch = p1.load_tek_merged(CAPTURES[name])
        items = p1.load_profile(p1.PROFILE_PATH, 5.0, "Fm")
        results, detail = p1.measure(t, ch[1], ch[2], 5.0, items)
        _cache[name] = (t, ch, items, results, detail)
    return _cache[name]


def _stage2_run(testcase, name, bus_trigger_ok=True, outdir=None):
    t, ch, items, _r, _d = _measure(name)
    if outdir is None:
        # F8: a run leaves ~2 MB (Tek000) to ~23 MB (Tek001, the
        # 20 MB measurements JSON) in its temp dir. Register cleanup
        # on the test case so the dir is removed when the test ends
        # (even on failure) instead of accumulating in /tmp.
        outdir = tempfile.mkdtemp(prefix="stage2_%s_" % name)
        testcase.addCleanup(shutil.rmtree, outdir, ignore_errors=True)
    _t, _ch, _i, results_pre, detail_pre = _measure(name)
    ev_text = event_table.build_scope_style_csv(detail_pre)
    pyv = builtin_check.python_values(results_pre)
    builtin_values = {mtype: pyv[key]
                      for _s, mtype, key in builtin_check.SLOTS
                      if pyv.get(key) is not None}
    cap = CapabilityProfile()
    fake = FakeSession(t, ch[1], ch[2], bus_trigger_ok=bus_trigger_ok,
                       event_table_text=ev_text,
                       builtin_values=builtin_values)
    flow = Stage2Flow(fake, cap, vdd=5.0, mode="Fm",
                      record_length=len(t), timebase_s_per_div=40e-6,
                      trigger="bus")
    res = flow.run_full(outdir, name, items=items,
                        source_label="OFFLINE TEST DOUBLE")
    return res, flow, cap


class TestStatisticsF1F3(unittest.TestCase):
    @unittest.skipUnless(
        HAS_ALL_REAL_CAPTURES,
        "three real captures absent (cross-capture golden "
        "statistics; not shipped in the public repo)")
    def test_sample_std_independent(self):
        """F1 (TC-STA-01/04): std is the sample std (n-1), n=1 None.
        Independent recomputation over the three captures."""
        per_capture = []
        for name in ("i2c_ALL", "Tek000", "Tek001"):
            _t, _ch, _i, results, _d = _measure(name)
            per_capture.append({"name": name, "results": results})
        stats = p2stats.aggregate(per_capture)
        for item in p1.TABLE11_ORDER:
            vals = [c["results"][item]["value"] for c in per_capture
                    if c["results"][item]["value"] is not None]
            n = len(vals)
            s = stats[item]
            self.assertEqual(s["n"], n, item)
            if n >= 2:
                mean = sum(vals) / n
                var = sum((v - mean) ** 2 for v in vals) / (n - 1)
                self.assertAlmostEqual(s["std"], var ** 0.5, places=9,
                                       msg=item)
                # Population std would be systematically smaller.
                pop = (sum((v - mean) ** 2 for v in vals) / n) ** 0.5
                self.assertGreater(s["std"], pop, item)
            else:
                self.assertIsNone(s["std"], item)
        # tBUF: n=2 (i2c_ALL n/a excluded, never 0).
        self.assertEqual(stats["tBUF"]["n"], 2)
        self.assertIsNotNone(stats["tBUF"]["std"])

    @unittest.skipUnless(
        HAS_ALL_REAL_CAPTURES,
        "three real captures absent (cross-capture golden worst "
        "values; not shipped in the public repo)")
    def test_cross_capture_worst_matches_liz(self):
        """F3 (TC-STA-02): cross-capture worst == the reviewer §4 values."""
        per_capture = []
        for name in ("i2c_ALL", "Tek000", "Tek001"):
            _t, _ch, _i, results, _d = _measure(name)
            per_capture.append({"name": name, "results": results})
        worst = p2stats.cross_capture_worst(per_capture)
        items = p1.load_profile(p1.PROFILE_PATH, 5.0, "Fm")
        for item, (cap_name, value, margin) in \
                LIZ_CROSS_WORST.items():
            w = worst[item]
            # the reviewer's values are rounded (tSU;DAT to whole ns);
            # tolerance is 1 ns for ns items, 0.01 otherwise.
            delta = 1.0 if items[item]["unit"] == "ns" else 0.01
            self.assertEqual(w["capture"], cap_name, item)
            self.assertAlmostEqual(w["value"], value, delta=delta,
                                   msg=item)
            self.assertAlmostEqual(w["margin"], margin, delta=delta,
                                   msg=item)


class TestSamplingUncertaintyF2(unittest.TestCase):
    @unittest.skipUnless(
        HAS_REAL_CAPTURE["Tek001"],
        "real Tek001 capture absent (16 ns sampling-uncertainty "
        "golden; not shipped in the public repo)")
    def test_tek001_tr_tf_flags(self):
        """F2: Tek001 (16 ns) tr is inconclusive, tf direction_only;
        the engine judgment itself is unchanged."""
        _t, _ch, _i, results, _d = _measure("Tek001")
        unc = sampling_uncertainty(16.0, results)
        self.assertEqual(unc["items"]["tr"]["status"], "inconclusive")
        self.assertEqual(unc["items"]["tf"]["status"], "direction_only")
        # Judgment untouched: tr still Pass, tf still Fail.
        self.assertTrue(results["tr"]["pass"])
        self.assertFalse(results["tf"]["pass"])


# Real LICense:LIST? reply (the project owner, MSO46B, 2026-12-10 17:19).
REAL_LICENSES = (
    "BW-OPTION:License; 1.5 GHz bandwidth on 4 Series oscilloscope; "
    "Node Locked,DEMO-LICENCE:License; demo unit "
    "software license; turns on designated hardware and software "
    "features for indefinite period; Node Locked")


class TestW0Prime(unittest.TestCase):
    def test_real_license_list_parses(self):
        """The real list has NO SUP4-SREMBD — only BW-OPTION and
        DEMO-LICENCE. The parser must return exactly those two names
        (the old ';'-split shredded the descriptions)."""
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO46B,C000000,CF:91.1CT "
                     "FV:2.28.19-release.113", REAL_LICENSES)
        self.assertEqual(cap.licenses, ["BW-OPTION", "DEMO-LICENCE"])
        self.assertEqual(cap.licenses_raw, REAL_LICENSES)
        self.assertTrue(cap.has_decode_option())

    def test_pass_path(self):
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO46B,C000000,CF:91.1CT "
                     "FV:2.28.19-release.113", REAL_LICENSES)
        fake = FakeSession(np.arange(10, dtype=float) * 3.2e-9,
                           np.zeros(10), np.zeros(10),
                           bus_trigger_ok=True)
        rep = verify_bus_trigger_functional(fake, cap)
        self.assertEqual(rep["w0prime"], "passed")
        self.assertTrue(rep["bus_trigger"])
        # No SUP4-SREMBD in the real list: the source is DEMO-LICENCE,
        # with the caveat that this does NOT prove SUP4-SREMBD
        # itself contains the trigger (Phase 3, P3-2).
        self.assertEqual(rep["trigger_license_source"], "DEMO-LICENCE")
        self.assertIn("DEMO-LICENCE", rep["note"])
        self.assertTrue(cap.bus_trigger)
        self.assertEqual(degraded_trigger_plan(cap)[0], "bus")

    def test_fail_path_degraded(self):
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO46B,C000000,CF:91.1CT "
                     "FV:2.28.19-release.113", REAL_LICENSES)
        fake = FakeSession(np.arange(10, dtype=float) * 3.2e-9,
                           np.zeros(10), np.zeros(10),
                           bus_trigger_ok=False)
        rep = verify_bus_trigger_functional(fake, cap)
        self.assertEqual(rep["w0prime"], "failed")
        self.assertFalse(rep["bus_trigger"])
        self.assertIsNone(rep["trigger_license_source"])
        self.assertFalse(cap.bus_trigger)
        mode, reason = degraded_trigger_plan(cap)
        self.assertEqual(mode, "degraded")
        self.assertIn("START", reason)

    def test_real_empty_queue_esr_opc_passes(self):
        """Real-instrument W0'-3 (the project owner, Windows PC, 2026-12-10 17:52):
        the empty queue answers
        1,"No events to report - new events pending *ESR?" and *ESR?
        is 1 (OPC only). Neither is an error: W0' must pass with
        source DEMO-LICENCE. (Old code read the '1,' reply as a queued
        error and any non-zero ESR as a failure.)"""
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO46B,C000000,CF:91.1CT "
                     "FV:2.28.19-release.113", REAL_LICENSES)
        fake = FakeSession(np.arange(10, dtype=float) * 3.2e-9,
                           np.zeros(10), np.zeros(10),
                           bus_trigger_ok=True,
                           evmsg_empty='1,"No events to report - new '
                           'events pending *ESR?"',
                           esr=1)
        rep = verify_bus_trigger_functional(fake, cap)
        self.assertEqual(rep["w0prime"], "passed")
        self.assertTrue(rep["bus_trigger"])
        self.assertEqual(rep["trigger_license_source"], "DEMO-LICENCE")
        self.assertTrue(cap.bus_trigger)
        self.assertEqual(cap.trigger_license_source, "DEMO-LICENCE")

    def test_real_error_or_esr_bit_fails(self):
        """(b1) a real queued error fails W0'; (b2) an ESR error bit
        (EXE 0x10) fails W0' even with an empty queue and OPC set."""
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO46B,C000000,CF:91.1CT "
                     "FV:2.28.19-release.113", REAL_LICENSES)
        fake = FakeSession(np.arange(10, dtype=float) * 3.2e-9,
                           np.zeros(10), np.zeros(10),
                           bus_trigger_ok=True)
        fake._errors.append('221,"Settings conflict"')
        rep = verify_bus_trigger_functional(fake, cap)
        self.assertEqual(rep["w0prime"], "failed")
        self.assertFalse(rep["bus_trigger"])
        self.assertIsNone(rep["trigger_license_source"])
        cap2 = CapabilityProfile()
        cap2.identify("TEKTRONIX,MSO46B,C000000,CF:91.1CT "
                      "FV:2.28.19-release.113", REAL_LICENSES)
        fake2 = FakeSession(np.arange(10, dtype=float) * 3.2e-9,
                            np.zeros(10), np.zeros(10),
                            bus_trigger_ok=True, esr=0x11)  # EXE + OPC
        rep2 = verify_bus_trigger_functional(fake2, cap2)
        self.assertEqual(rep2["w0prime"], "failed")
        self.assertFalse(rep2["bus_trigger"])

    def test_live_session_drain_and_esr(self):
        """Direct unit test of LiveSession.drain_errors/check_esr with
        a scripted query stub (no instrument, no PyVISA): the real
        empty-queue reply drains to [] and ESR=1 (OPC) masks to 0;
        a queued error is returned and ESR=0x20 (CME) stays 0x20."""
        from live_session import LiveSession
        sess = LiveSession("TCPIP::192.0.2.10::INSTR")
        empty = ('1,"No events to report - new events pending *ESR?"')
        sess.query = lambda cmd: "1" if cmd == "*ESR?" else empty
        self.assertEqual(sess.drain_errors(), [])
        self.assertEqual(sess.check_esr(), 0)
        queued = ['221,"Settings conflict"']

        def _stub(cmd):
            if cmd == "EVMsg?":
                return queued.pop(0) if queued else empty
            return "32"  # CME 0x20

        sess.query = _stub
        self.assertEqual(sess.drain_errors(),
                         ['221,"Settings conflict"'])
        self.assertEqual(sess.check_esr(), 0x20)

    def test_blocked_path(self):
        cap = CapabilityProfile()
        self.assertEqual(cap.bus_trigger, "unknown")
        mode, _reason = degraded_trigger_plan(cap)
        self.assertEqual(mode, "blocked")
        # A Stage 2 flow that never ran W0' must refuse Bus trigger.
        fake = FakeSession(np.arange(10, dtype=float) * 3.2e-9,
                           np.zeros(10), np.zeros(10))
        flow = Stage2Flow(fake, cap, trigger="bus")
        with self.assertRaises(FlowError):
            flow.step7_trigger()


class TestEventTableSchemaF5(unittest.TestCase):
    def test_time_us_header_resolves_and_parses(self):
        """F5: discover_schema must recognise the helper's (and the
        scope export's) "Time (us)" header — the parenthesised unit
        suffix used to leave time unresolved and every parsed event
        with t_us=None."""
        _t, _ch, _i, _r, detail = _measure("Tek000")
        text = event_table.build_scope_style_csv(detail)
        schema = event_table.discover_schema_text(text)
        self.assertEqual(schema["unresolved"], [])
        self.assertEqual(schema["mapping"]["time"], "Time (us)")
        rows = event_table.parse_event_table_text(text,
                                                  schema["mapping"])
        data_rows = [r for r in rows if r["kind"] == "DATA"]
        self.assertTrue(data_rows)
        self.assertTrue(all(r["t_us"] is not None for r in data_rows))
        # Tek000: 2 packets x 4 bytes; the synthetic fixture that
        # stands in for it in the public repo: 1 packet x 4 bytes.
        self.assertEqual(len(data_rows),
                         8 if HAS_REAL_CAPTURE["Tek000"] else 4)


class TestStage2Offline(unittest.TestCase):
    def test_tek000_full_flow(self):
        res, flow, cap = _stage2_run(self, "Tek000")
        self.assertTrue(cap.bus_trigger)
        # Real list has no SUP4-SREMBD: source is DEMO-LICENCE.
        self.assertEqual(cap.trigger_license_source, "DEMO-LICENCE")
        self.assertEqual(cap.licenses, ["BW-OPTION", "DEMO-LICENCE"])
        self.assertEqual(res["live_meta"]["trigger"]["type"], "bus")
        cc = res["cross_check"]
        self.assertTrue(cc["bytes_match"])
        self.assertTrue(cc["boundaries_match"])
        self.assertEqual(cc["status"], "match")
        bi = res["builtin"]
        self.assertEqual(bi["status"], "match")
        self.assertEqual(bi["n_match"], 6)
        self.assertEqual(bi["n_flagged"], 0)
        # Values unchanged vs Phase 1 golden (13/13). Compared on
        # the CSV cells, not raw floats: the FakeSession 16-bit
        # re-encoding shifts crossing interpolations by sub-LSB
        # amounts (fSCL differs in the 5th decimal), which is below
        # the CSV display precision and is not a measurement change.
        # Golden value-for-value check only where the real Tek000
        # + Phase 1 golden exist (not in the public repo).
        golden_csv = os.path.join(
            _GOAL, "phase1", "output", "tek000", "tek000_result.csv")
        if HAS_REAL_CAPTURE["Tek000"] and os.path.isfile(golden_csv):
            from run_live import compare_with_golden
            n_eq, n_diff, diffs = compare_with_golden(res["csv"],
                                                       golden_csv)
            self.assertEqual((n_eq, n_diff), (13, 0), diffs)
        # F6: the structured per-item built-in comparison must be
        # stored in the measurements JSON (not just a log summary).
        with open(res["json"], encoding="utf-8") as f:
            payload = json.load(f)
        bc = payload.get("builtin_comparison")
        self.assertIsNotNone(bc)
        self.assertEqual(bc["status"], "match")
        self.assertEqual(bc["n_match"], 6)
        self.assertEqual(len(bc["comparisons"]), 6)
        self.assertEqual([c["type"] for c in bc["comparisons"]],
                         ["FREQUENCY", "PERIOD", "HIGHTIME", "LOWTIME",
                          "RISETIME", "FALLTIME"])
        self.assertTrue(all(c["status"] == "match"
                            for c in bc["comparisons"]))

    def test_bus_and_degraded_outputs_kept_separately(self):
        """F4: bus and degraded runs of the same capture into the
        SAME outdir must not overwrite each other — the degraded
        run writes live_<name>_degraded_* files."""
        from run_live import run_stage2_offline
        with tempfile.TemporaryDirectory() as outdir:
            bus = run_stage2_offline(CAPTURES["Tek000"], "Tek000",
                                     outdir=outdir, bus_trigger_ok=True)
            deg = run_stage2_offline(CAPTURES["Tek000"], "Tek000",
                                     outdir=outdir,
                                     bus_trigger_ok=False)
            self.assertTrue(os.path.exists(bus["csv"]))
            self.assertTrue(os.path.exists(deg["csv"]))
            self.assertNotEqual(bus["csv"], deg["csv"])
            self.assertTrue(bus["csv"].endswith(
                "live_Tek000_result.csv"))
            self.assertTrue(deg["csv"].endswith(
                "live_Tek000_degraded_result.csv"))
            self.assertEqual(bus["live_meta"]["trigger"]["type"],
                             "bus")
            self.assertEqual(deg["live_meta"]["trigger"]["type"],
                             "edge")

    def test_degraded_flow_falls_back(self):
        res, flow, cap = _stage2_run(self, "Tek000", bus_trigger_ok=False)
        self.assertFalse(cap.bus_trigger)
        self.assertEqual(res["live_meta"]["trigger"]["type"], "edge")
        degraded = [s for s in res["log"]["steps"]
                    if s["status"] == "degraded"]
        self.assertTrue(any("7-trigger" in s["step"]
                            for s in degraded))
        # Measurement still runs; golden CSV match (13/13) is
        # checked only where the real Tek000 + golden exist.
        golden_csv = os.path.join(
            _GOAL, "phase1", "output", "tek000", "tek000_result.csv")
        if HAS_REAL_CAPTURE["Tek000"] and os.path.isfile(golden_csv):
            from run_live import compare_with_golden
            n_eq, n_diff, diffs = compare_with_golden(res["csv"],
                                                       golden_csv)
            self.assertEqual((n_eq, n_diff), (13, 0), diffs)


class TestBuiltinCheck(unittest.TestCase):
    def test_offset_value_flagged_not_fatal(self):
        _t, _ch, _i, results, _d = _measure("Tek000")
        pyv = builtin_check.python_values(results)
        scope = dict(pyv)
        # Offset HIGHTIME by 10 us — far beyond 2*dt (6.4 ns).
        scope["hightime_s"] = pyv["hightime_s"] + 10e-6
        rep = builtin_check.compare(scope, pyv, 3.2)
        self.assertEqual(rep["n_flagged"], 1)
        flagged = [c for c in rep["comparisons"]
                   if c["status"] == "flagged"]
        self.assertEqual(flagged[0]["type"], "HIGHTIME")
        self.assertEqual(rep["n_match"], 5)


class TestTraceabilityAcceptance(unittest.TestCase):
    def test_tek000_tvd_ack_to_50h(self):
        """Stage 3 acceptance: Tek000 tVD;ACK 0.118 us (ACK-only pool,
        the project owner 2026-12-11 11:23) -> packet 0x50 (A0 17 A1 3E), direct
        attribution. The old worst 1.584 us was a NACK instance
        (packet 0x79) and is now excluded from the pool."""
        res, _flow, _cap = _stage2_run(self, "Tek000")
        tr = res["traceability"]["tVD;ACK"]
        # 0.118 us on the real Tek000; 0.120 us on the synthetic
        # fixture that stands in for it in the public repo.  The
        # packet attribution below is identical either way.
        self.assertAlmostEqual(
            res["results"]["tVD;ACK"]["value"],
            0.118 if HAS_REAL_CAPTURE["Tek000"] else 0.120, places=3)
        self.assertEqual(tr["attribution"], "direct")
        self.assertEqual(tr["packet_address_7bit"], 0x50)
        self.assertEqual(tr["packet_data_summary"], "A0 17 A1 3E")
        self.assertEqual(tr["worst_ack"], "ACK")

    @unittest.skipUnless(HAS_REAL_CAPTURE["Tek001"], "real Tek001 capture absent (golden traceability acceptance; not shipped in the public repo)")
    def test_tek001_tvd_dat_traced(self):
        """Stage 3 acceptance: Tek001 tVD;DAT 3.553 us -> its packet,
        direct attribution (packet address/data recorded)."""
        res, _flow, _cap = _stage2_run(self, "Tek001")
        tr = res["traceability"]["tVD;DAT"]
        self.assertAlmostEqual(res["results"]["tVD;DAT"]["value"],
                               3.553, places=3)
        # Anchor time per the PM §3.3 case B: 30020.183 us.
        self.assertAlmostEqual(tr["anchor_time_us"], 30020.183,
                               places=2)
        self.assertEqual(tr["attribution"], "direct")
        self.assertIsNotNone(tr["worst_packet_id"])
        self.assertIsNotNone(tr["packet_address_7bit"])
        self.assertTrue(tr["packet_data_summary"])

    @unittest.skipUnless(HAS_REAL_CAPTURE["Tek000"], "real Tek000 capture absent (golden tBUF dual-pointer acceptance; not shipped in the public repo)")
    def test_tek000_tbuf_dual_pointer(self):
        """the PM §3.3 case C: Tek000 tBUF 302.127 us points at BOTH
        packets (0x50 before, 0x79 after)."""
        res, _flow, _cap = _stage2_run(self, "Tek000")
        tr = res["traceability"]["tBUF"]
        self.assertAlmostEqual(res["results"]["tBUF"]["value"],
                               302.127, places=3)
        self.assertEqual(tr["packet_before"], 0)
        self.assertEqual(tr["packet_after"], 1)
        self.assertEqual(tr["packet_before_address_7bit"], 0x50)
        self.assertEqual(tr["packet_after_address_7bit"], 0x79)


class TestDecodeTableSearch(unittest.TestCase):
    @unittest.skipUnless(HAS_REAL_CAPTURE["Tek000"], "real Tek000 capture absent (golden two-packet decode table; not shipped in the public repo)")
    def test_tek000_two_packets_and_search(self):
        res, _flow, _cap = _stage2_run(self, "Tek000")
        rows = res["decode_table"]
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["address_hex"] for r in rows],
                         ["50", "79"])
        # the PM §2.1: address byte shown alongside the 7-bit address.
        self.assertEqual([r["address_byte"] for r in rows],
                         ["A0", "F2"])
        self.assertEqual(rows[0]["data_hex"], "A0 17 A1 3E")
        self.assertEqual(rows[1]["data_hex"], "F2 02 F3 BE")
        # Packet 0 has an Sr segment (write -> read).
        self.assertIn("Sr@", rows[0]["segments"])
        # the PM §2.2: offline -> no_scope_decode on every row.
        self.assertTrue(all(r["scope_cross_check"] == "no_scope_decode"
                            for r in rows))
        # D-5 full-text search: address, address byte, data, NACK.
        self.assertEqual([r["packet_id"]
                          for r in decode_table.search(rows, "79")],
                         [1])
        self.assertEqual([r["packet_id"]
                          for r in decode_table.search(rows, "F2")],
                         [1])
        self.assertEqual([r["packet_id"]
                          for r in decode_table.search(rows, "nack")],
                         [0, 1])  # packet 0's 3Eh is NACK too
        self.assertEqual([r["packet_id"]
                          for r in decode_table.search(rows, "50")],
                         [0])
        # the PM §2.4: "A0" finds the address byte, "3E" only the
        # packet whose data contains 3Eh.
        self.assertEqual([r["packet_id"]
                          for r in decode_table.search(rows, "A0")],
                         [0])
        self.assertEqual([r["packet_id"]
                          for r in decode_table.search(rows, "3E")],
                         [0])
        # TC-SRCH-03: no match -> empty list, never the full table.
        self.assertEqual(decode_table.search(rows, "FF"), [])
        # TC-SRCH-04: search + filter intersect.
        hits = decode_table.query_decode_table(
            rows, query="79", only_fail_related=True)
        self.assertEqual([r["packet_id"] for r in hits], [1])
        # CSV round-trip preserves the rows.
        back = decode_table.read_decode_table_csv(res["decode_csv"])
        self.assertEqual(len(back), 2)
        self.assertEqual(back[1]["data_hex"], "F2 02 F3 BE")
        self.assertEqual(back[1]["address_byte"], "F2")
        # Only tVD;DAT still fails in packet 1: tVD;ACK's old worst
        # 1.584 us (NACK) is excluded from the ACK-only pool
        # (the project owner 2026-12-11 11:23); its new worst lives in packet 0.
        self.assertEqual(back[1]["fail_items"],
                         ["tVD;DAT"])


class TestHtmlReport(unittest.TestCase):
    def test_values_match_csv(self):
        """TC-HTML-01: every result-table cell in the HTML equals
        the result CSV cell."""
        res, _flow, _cap = _stage2_run(self, "Tek000")
        with open(res["csv"], newline="") as f:
            csv_rows = {r["Item"]: r for r in csv.DictReader(f)}
        with open(res["html"]) as f:
            html_text = f.read()
        for item, row in csv_rows.items():
            for col in ("Measurement value", "Margin", "Min", "Max",
                        "Pass/Fail"):
                self.assertIn(row[col], html_text,
                              "%s %s=%r not in HTML"
                              % (item, col, row[col]))

    def test_no_external_references(self):
        """TC-HTML-03: the report opens offline — no http(s) or
        CDN references; images are embedded data URIs."""
        res, _flow, _cap = _stage2_run(self, "Tek000")
        with open(res["html"]) as f:
            html_text = f.read()
        self.assertNotIn("http://", html_text)
        self.assertNotIn("https://", html_text)
        self.assertIn("data:image/png;base64,", html_text)
        for section in ("量測條件", "結果表", "Worst 實例詳情",
                        "Decode table 摘要", "執行紀錄與不確定度",
                        "附錄"):
            self.assertIn(section, html_text)


class TestCursors(unittest.TestCase):
    def test_g5_flag_and_fallback(self):
        _t, _ch, _i, results, _d = _measure("Tek000")
        rep = cursors.cursor_commands_for_item(
            "tVD;ACK", results["tVD;ACK"]["worst"], 5.0)
        self.assertEqual(rep["verification"], "G5-fallback")
        self.assertIn("9.91E+37", rep["note"])
        self.assertIn("BPosition", rep["note"])
        self.assertTrue(any("VBArs:APOSition" in c
                            for c in rep["commands"]))
        self.assertTrue(any("VBArs:BPOSition" in c
                            for c in rep["fallback"]))
        self.assertTrue(any("DELTa?" in q for q in rep["readbacks"]))

    def test_waveform_readback_sentinel(self):
        # Live 2026-12-11: WAVEform:AV/BVPOSition? return 9.91E+37
        # (no-value sentinel) — unverifiable, not a position.
        self.assertTrue(cursors.readback_is_no_value("9.91E+37"))
        self.assertTrue(cursors.readback_is_no_value("9.91E+38"))
        self.assertFalse(cursors.readback_is_no_value("5.0E-6"))
        self.assertFalse(cursors.readback_is_no_value("1.5"))
        self.assertFalse(cursors.readback_is_no_value(""))


REAL_EVENT_TABLE = os.path.join(_GOAL, "files", "event_table_TEK000.csv")


class TestRealEventTable(unittest.TestCase):
    """G6-2: parse the real live export (the project owner, 2026-12-11).

    The file is the actual TEK000.CSV fetched from the MSO46B
    (399 lines / 24,399 bytes). The tests run the same
    discover_schema_text -> parse_event_table_text path the live
    test_event_table.py script uses.
    """

    def _rows(self):
        with open(REAL_EVENT_TABLE, encoding="utf-8") as f:
            text = f.read()
        schema = event_table.discover_schema_text(text)
        self.assertEqual(schema["header_row"], 4)
        self.assertEqual(schema["unresolved"], [])
        self.assertTrue(schema["kind_derived"])
        self.assertEqual(schema["mapping"]["time"], "Start Time")
        self.assertEqual(schema["mapping"]["address"], "Address(h)")
        self.assertEqual(schema["mapping"]["data"], "Data(h)")
        self.assertEqual(schema["mapping"]["ack"], "Ack(h)")
        return event_table.parse_event_table_text(text,
                                                  schema["mapping"])

    @unittest.skipUnless(
        os.path.isfile(REAL_EVENT_TABLE),
        "real scope event-table export absent (golden 393-row "
        "parse; not shipped in the public repo)")
    def test_393_rows_all_columns(self):
        rows = self._rows()
        self.assertEqual(len(rows), 393)
        first = rows[0]
        self.assertEqual(first["address_raw"], "50")
        self.assertEqual(first["direction"], "Write")
        self.assertEqual(first["address"], 0x50)
        self.assertEqual(first["address_7bit"], 0x50)
        self.assertEqual(first["data"], [0x00])
        self.assertAlmostEqual(first["t_us"], -99776.13, places=1)
        self.assertAlmostEqual(first["t_stop_us"], -99677.84, places=1)
        self.assertEqual(first["kind"], "DATA")
        self.assertTrue(all(r["t_us"] is not None for r in rows))
        self.assertTrue(all(rows[i]["t_us"] <= rows[i + 1]["t_us"]
                            for i in range(len(rows) - 1)))

    @unittest.skipUnless(
        os.path.isfile(REAL_EVENT_TABLE),
        "real scope event-table export absent (golden 393-row "
        "parse; not shipped in the public repo)")
    def test_10bit_addresses_kept_raw(self):
        rows = self._rows()
        row153 = [r for r in rows if r["address_raw"] == "153"][0]
        self.assertEqual(row153["address"], 0x153)
        self.assertIsNone(row153["address_7bit"])
        self.assertEqual(row153["direction"], "Write")
        self.assertEqual(row153["data"], [0xBE, 0xEB])
        self.assertEqual(row153["ack_list"], ["NACK"] * 3)
        self.assertEqual(row153["kind"], "ERROR")
        ten_bit = [r for r in rows
                   if r["address"] is not None and r["address"] >= 128]
        self.assertEqual(len(ten_bit), 84)

    @unittest.skipUnless(
        os.path.isfile(REAL_EVENT_TABLE),
        "real scope event-table export absent (golden 393-row "
        "parse; not shipped in the public repo)")
    def test_nack_error_rows_and_00h(self):
        rows = self._rows()
        kinds = collections.Counter(r["kind"] for r in rows)
        self.assertEqual(kinds["DATA"], 251)
        self.assertEqual(kinds["ERROR"], 142)
        err = [r for r in rows if r["kind"] == "ERROR"][0]
        self.assertEqual(err["ack"], "NACK")
        self.assertIn("Unexpected NACK", err["error"])
        self.assertEqual(
            len([r for r in rows if r["address_raw"] == "00"]), 20)

    @unittest.skipUnless(
        os.path.isfile(REAL_EVENT_TABLE),
        "real scope event-table export absent (golden 393-row "
        "parse; not shipped in the public repo)")
    def test_latin1_mu_times_recovered(self):
        # 5 rows carry the µ as U+FFFD ('�s') because the live
        # fetch decoded Latin-1 0xB5 as UTF-8 with errors='replace'.
        rows = self._rows()
        self.assertAlmostEqual(rows[197]["t_us"], -587.2949, places=3)
        self.assertAlmostEqual(rows[197]["t_stop_us"], -489.1351,
                               places=3)
        self.assertAlmostEqual(rows[201]["t_us"], 915.9542, places=3)
        self.assertAlmostEqual(rows[201]["t_stop_us"], 1014.305,
                               places=2)

    def test_cross_check_real_format_branch(self):
        def _bits(byts):
            out = []
            for b in byts:
                for i in range(7, -1, -1):
                    out.append((0.0, (b >> i) & 1, False))
                out.append((0.0, 0, True))
            return out

        events = [
            {"t_us": 0.0, "t_stop_us": 10.0, "address": 0x50,
             "address_raw": "50", "address_7bit": 0x50,
             "direction": "Write", "data": [0x00], "ack": None,
             "ack_list": [], "kind": "DATA", "error": None,
             "unknown_unframed": None},
            {"t_us": 20.0, "t_stop_us": 30.0, "address": 0x50,
             "address_raw": "50", "address_7bit": 0x50,
             "direction": "Read", "data": [0xBE], "ack": "NACK",
             "ack_list": ["NACK"], "kind": "ERROR",
             "error": "Unexpected NACK on Data",
             "unknown_unframed": None},
            {"t_us": 40.0, "t_stop_us": 50.0, "address": 0x153,
             "address_raw": "153", "address_7bit": None,
             "direction": "Write", "data": [0xBE, 0xEB],
             "ack": "NACK", "ack_list": ["NACK"] * 3,
             "kind": "ERROR",
             "error": "Unexpected NACK on Addr(2); "
                      "Unexpected NACK on Data",
             "unknown_unframed": None},
        ]
        detail = {"decoded_bits": _bits(
            [0xA0, 0x00, 0xA1, 0xBE, 0xF2, 0xBE, 0xEB]),
            "starts_us": [0.0, 20.0, 40.0],
            "stops_us": [10.0, 30.0, 50.0], "sr_us": []}
        rep = event_table.cross_check(events, detail)
        self.assertTrue(rep["bytes_match"])
        self.assertTrue(rep["boundaries_match"])
        self.assertTrue(rep["sr_unknown"])
        self.assertIsNone(rep["scope_sr"])
        self.assertEqual(rep["skipped_10bit_address_bytes"], 0)
        self.assertEqual(rep["mapped_reserved_address_bytes"], 1)
        self.assertEqual(rep["parsed_10bit_addresses"], 0)


class TestEventTableScript(unittest.TestCase):
    def test_no_dir_filename_query(self):
        # 2026-12-11 live: FILESystem:DIR? "TEK000.CSV" passed a
        # filename where DIR? wants a directory path -> EVMsg 108
        # (CME) + VISA timeout. The existence check was removed;
        # READFile itself is the verification. (The script's
        # comments may still mention DIR? historically — the test
        # asserts no code SENDS such a query.)
        with open(os.path.join(_PHASE2, "test_event_table.py"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("query(\"FILESystem:DIR?", src)
        self.assertNotIn("query('FILESystem:DIR?", src)
        self.assertIn("FILESystem:READFile", src)


class TestReferenceExamples(unittest.TestCase):
    """Cross-check vs Tektronix reference examples (2026-12-10).

    5 Series HardCopy:
      github.com/tkzilla/Tek_Forum/blob/master/5_Series_MSO_HardCopy.py
    MDO SimplePlot:
      files/reference-examples/mdo_simple_plot.py
    """

    def test_wfmoutpre_with_header_prefix_parses(self):
        # HEADer ON reply starts ":WFMOUTPRE:BYT_NR 2;..." (manual
        # Appendix D, pp.1840-1843, shows the prefix). The parser
        # must strip it; the old code raised KeyError on BYT_NR.
        reply = (':WFMOUTPRE:BYT_NR 2;BIT_NR 16;ENCDG BIN;BN_FMT RI;'
                 'BYT_OR MSB;WFID "CH1";NR_PT 1000;PT_FMT Y;'
                 'XUNIT "s";XINCR 4.0E-9;XZERO 0.0;PT_OFF 500;'
                 'YUNIT "V";YMULT 4.0E-3;YOFF 0.0;YZERO 0.0')
        pre = parse_wfmoutpre(reply)
        self.assertEqual(pre["BYT_NR"], 2)
        self.assertEqual(pre["NR_PT"], 1000)
        self.assertAlmostEqual(pre["XINCR"], 4.0e-9)
        self.assertEqual(pre["PT_OFF"], 500)

    def test_wfmoutpre_bare_reply_still_parses(self):
        reply = ('BYT_NR 2;BIT_NR 16;ENCDG BIN;BN_FMT RI;BYT_OR LSB;'
                 'WFID "CH1";NR_PT 100;PT_FMT Y;XUNIT "s";'
                 'XINCR 1.0E-8;XZERO 0.0;PT_OFF 0;YUNIT "V";'
                 'YMULT 1.0E-3;YOFF 0;YZERO 0.0')
        pre = parse_wfmoutpre(reply)
        self.assertEqual(pre["BYT_NR"], 2)
        self.assertEqual(pre["BYT_OR"], "LSB")

    def test_trigger_state_variants(self):
        self.assertEqual(parse_trigger_state("TRIGGER"), "triggered")
        self.assertEqual(parse_trigger_state("TRIG'D"), "triggered")
        self.assertEqual(parse_trigger_state("STOP"), "stopped")
        # HEADer ON / VERBose OFF forms: only the last token counts.
        self.assertEqual(parse_trigger_state(":TRIGGER:STATE TRIGGER"),
                         "triggered")
        self.assertEqual(parse_trigger_state(":TRIG:STAT TRIG"),
                         "triggered")
        self.assertEqual(parse_trigger_state(":TRIGGER:STATE STOP"),
                         "stopped")
        self.assertEqual(parse_trigger_state("READY"), "other")
        self.assertEqual(parse_trigger_state(""), "other")

    def test_header_zero_is_first_write(self):
        # MDO SimplePlot sets `header 0` before any query; the flow
        # must do the same (step 0) so every reply is a bare value.
        _res, flow, _cap = _stage2_run(self, "Tek000")
        writes = [c for d, c in flow.s.log if d == ">"]
        self.assertTrue(writes)
        self.assertEqual(writes[0], "HEADer 0")

    def test_screenshot_round_trip(self):
        # 5 Series HardCopy pattern: SAVe:IMAGe -> *OPC? ->
        # READFile -> DELEte; the image must reach the PC outdir.
        # Offline the file content is the fake's canned event-table
        # bytes, not a real PNG — the test proves the round-trip
        # path, not the image format.
        _res, flow, _cap = _stage2_run(self, "Tek000")
        shot = flow.stage2["cursors"]["screenshot"]
        self.assertEqual(shot["status"], "done")
        self.assertTrue(os.path.isfile(shot["local_path"]))
        self.assertEqual(shot["bytes"],
                         os.path.getsize(shot["local_path"]))
        self.assertGreater(shot["bytes"], 0)
        log = [c for d, c in flow.s.log if d == ">"]
        self.assertIn('SAVe:IMAGe "C:/Temp.png"', log)
        # query_binary entries are logged with a " ? (binary)" suffix.
        self.assertTrue(any('FILESystem:READFile "C:/Temp.png"' in c
                            for c in log))
        self.assertIn('FILESystem:DELEte "C:/Temp.png"', log)

    def test_fetch_scope_image_strips_ieee_block(self):
        from live_session import build_ieee488_block
        _t, ch, _i, _r, _d = _measure("Tek000")
        fake = FakeSession(_t, ch[1], ch[2],
                           event_table_text="Time (us),Data\n1.0,AA\n")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "shot.png")
            n = cursors.fetch_scope_image(fake, "C:/Temp.png", path)
            self.assertEqual(n, len(b"Time (us),Data\n1.0,AA\n"))
            with open(path, "rb") as f:
                self.assertEqual(f.read(), b"Time (us),Data\n1.0,AA\n")
        # IEEE 488.2 block form is stripped the same way.
        fake2 = FakeSession(_t, ch[1], ch[2],
                            event_table_text="ignored")
        fake2.query_binary = lambda cmd, timeout_s=None: (
            build_ieee488_block(b"\x89PNG\r\n"))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "shot.png")
            n = cursors.fetch_scope_image(fake2, "C:/Temp.png", path)
            self.assertEqual(n, 6)  # b"\x89PNG\r\n" is 6 bytes
            with open(path, "rb") as f:
                self.assertEqual(f.read(), b"\x89PNG\r\n")

    def test_autoset_only_in_sanctioned_places(self):
        # REVERSAL (the project owner 2026-12-11, run-report §21): S1 now runs
        # AUTOSet EXECute after the trigger setup — the old
        # "no AUTOSet anywhere" rule is gone. The guard is now
        # PLACEMENT: autoset may only appear in the command builder
        # (instrument.py), the flow step that verifies what autoset
        # left behind and re-applies what it broke
        # (acquisition.py), the test double that models autoset
        # (fake_session.py), and the live probe
        # (test_trigger_probe.py). It must never appear in the
        # measurement / fetch path, where a scale change would
        # silently corrupt results.
        import glob
        allowed = {"instrument.py", "acquisition.py",
                   "fake_session.py", "test_trigger_probe.py"}
        for path in glob.glob(os.path.join(_PHASE2, "*.py")):
            with open(path, encoding="utf-8") as f:
                src = f.read()
            if os.path.basename(path) in allowed:
                continue
            self.assertNotIn("AUTOSet", src, path)
            self.assertNotIn("autoset", src, path)
        # The guard is not silently satisfied by deleting the
        # feature: the sanctioned places do use it (either case —
        # the command string is "AUTOSet", the Python names are
        # lowercase "autoset").
        for name in allowed:
            with open(os.path.join(_PHASE2, name),
                      encoding="utf-8") as f:
                src = f.read()
            self.assertTrue("AUTOSet" in src or "autoset" in src,
                            name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
