#!/usr/bin/env python3
"""Phase 2 Stage 0 + Stage 1 offline tests (Developer, 2026-12-10).

Everything here runs on this Linux VM with NO instrument and NO
PyVISA. The live path is exercised through FakeSession, which replays
scripted SCPI replies and re-encodes a REAL capture CSV into the
exact binary form the instrument would return.

Run:  python3 -m unittest discover -s tests -v
from phase2/ (or: python3 tests/test_phase2_stage1.py)
"""
import csv
import contextlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import types
import unittest

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1
from live_session import (parse_ieee488_block, build_ieee488_block,
                          timeout_for_bytes)
from capability import (CapabilityProfile, UnknownModelError,
                        parse_idn, parse_license_list)
from instrument import (parse_wfmoutpre, binary_to_volts,
                        build_time_axis, ref_levels, decode_threshold,
                        cmd_setup_i2c_trigger, cmd_clear_state)
from fake_session import FakeSession, scope_binstr
from acquisition import Stage1Flow, Stage2Flow, FlowError
from live_measure import measure_live, summarize
import statistics as p2stats
import event_table
from wfm_isf import (detect_format, read_isf, read_wfm,
                     UnsupportedFormatError)
from run_live import (run_offline, compare_with_golden, CAPTURES,
                      finish_live_run, live_run_stem)

FILES = os.path.join(_GOAL, "files")
I2C_ALL = os.path.join(FILES, "example_waveforms", "i2c_ALL.csv")
TEK000 = os.path.join(FILES, "example_waveforms", "Tek000_ALL.csv")


class TestIEEEBlock(unittest.TestCase):
    def test_roundtrip(self):
        payload = bytes(range(256)) * 4
        block = build_ieee488_block(payload)
        out, used = parse_ieee488_block(block)
        self.assertEqual(out, payload)
        self.assertEqual(used, len(block))

    def test_truncated_rejected(self):
        block = build_ieee488_block(b"12345678")
        with self.assertRaises(ValueError):
            parse_ieee488_block(block[:-3])

    def test_no_header_rejected(self):
        with self.assertRaises(ValueError):
            parse_ieee488_block(b"hello world")

    def test_timeout_scales_with_size(self):
        self.assertGreater(timeout_for_bytes(25_000_000),
                           timeout_for_bytes(300_000))


class TestWfmoutpre(unittest.TestCase):
    PRE = ('BYT_NR 2; BIT_NR 16; ENCDG BIN; BN_FMT RI; BYT_OR LSB; '
           'WFID "Ch1"; NR_PT 4; PT_FMT Y; XUNIT "s"; XINCR 3.2e-09; '
           'XZERO -2.5e-04; PT_OFF 0; YUNIT "V"; YMULT 0.001; '
           'YOFF 0; YZERO 0.0')

    def test_parse(self):
        pre = parse_wfmoutpre(self.PRE)
        self.assertEqual(pre["NR_PT"], 4)
        self.assertAlmostEqual(pre["XINCR"], 3.2e-9)
        self.assertEqual(pre["BN_FMT"], "RI")

    def test_missing_key_raises(self):
        with self.assertRaises(KeyError):
            parse_wfmoutpre("BYT_NR 2; NR_PT 4")

    # Verbatim live reply that failed S1 step 10 on 2026-12-11 15:27
    # (MSO46B FW v2.28.19, HEADer 0): 25 bare tokens, no keys.
    LIVE_BARE = ('2;16;BINARY;RI;INTEGER;LSB;"Ch1, DC coupling, '
                 '640mV/div, 40us/div, 625000 points, Sample mode";'
                 '625000;Y;LINEAR;"s";640.00E-12;555.000E-12;312500;'
                 '"V";100.0000E-6;0.0E+0;2.3380;TIME;ANALOG;0.0E+0;'
                 '0.0E+0;0.0E+0;1;VECTOR')

    def test_bare_live_reply_parses(self):
        pre = parse_wfmoutpre(self.LIVE_BARE)
        self.assertEqual(pre["BYT_NR"], 2)
        self.assertEqual(pre["BIT_NR"], 16)
        self.assertEqual(pre["ENCDG"], "BINARY")
        self.assertEqual(pre["BN_FMT"], "RI")
        self.assertEqual(pre["ASC_FMT"], "INTEGER")
        self.assertEqual(pre["BYT_OR"], "LSB")
        self.assertEqual(pre["NR_PT"], 625000)
        self.assertEqual(pre["PT_FMT"], "Y")
        self.assertEqual(pre["PT_ORDER"], "LINEAR")
        self.assertAlmostEqual(pre["XINCR"], 640e-12)
        self.assertAlmostEqual(pre["XZERO"], 555e-12)
        self.assertEqual(pre["PT_OFF"], 312500)
        self.assertAlmostEqual(pre["YMULT"], 100e-6)
        self.assertAlmostEqual(pre["YOFF"], 0.0)
        self.assertAlmostEqual(pre["YZERO"], 2.3380)
        self.assertEqual(pre["DOMAIN"], "TIME")
        self.assertEqual(pre["WFMTYPE"], "ANALOG")
        # Cross-checks against the acquisition (run-report §23):
        # 65536 levels x 100 uV = 6.55 V full scale, covering the
        # 640 mV/div x 10 div = 6.4 V window; XINCR is exactly
        # 1 / 1.5625 GS/s (the Autoset-retained sample rate).
        self.assertAlmostEqual(65536 * pre["YMULT"], 6.5536, places=4)
        self.assertAlmostEqual(pre["XINCR"], 1.0 / 1.5625e9)

    def test_bare_short_reply_without_optional_fields(self):
        # Manual p.1748 example shape, bare: no ASC_FMT, no
        # PT_ORDER, no trailing DOMAIN/WFMTYPE — the optional
        # fields are detected by value, never assumed.
        reply = ('2;16;BINARY;RI;MSB;"Ch1";1000;Y;"s";80.0E-9;0.0;'
                 '625;"V";31.25E-6;0.0;0.0')
        pre = parse_wfmoutpre(reply)
        self.assertEqual(pre["NR_PT"], 1000)
        self.assertEqual(pre["BYT_OR"], "MSB")
        self.assertAlmostEqual(pre["XINCR"], 80e-9)
        self.assertEqual(pre["PT_OFF"], 625)
        self.assertNotIn("ASC_FMT", pre)
        self.assertNotIn("PT_ORDER", pre)

    def test_bare_misaligned_byte_order_raises(self):
        # BYT_OR must be LSB/MSB: a reply whose fields are shifted
        # fails loudly instead of converting with the wrong byte
        # order.
        reply = self.LIVE_BARE.replace(";LSB;", ";XXXX;")
        with self.assertRaises(ValueError):
            parse_wfmoutpre(reply)

    def test_binary_to_volts(self):
        pre = parse_wfmoutpre(self.PRE)
        raw = struct.pack("<4h", 0, 1000, -1000, 4000)
        v = binary_to_volts(raw, pre)
        np.testing.assert_allclose(v, [0.0, 1.0, -1.0, 4.0])

    def test_time_axis(self):
        pre = parse_wfmoutpre(self.PRE)
        t = build_time_axis(pre)
        np.testing.assert_allclose(t, [-250e-6, -250e-6 + 3.2e-9,
                                       -250e-6 + 6.4e-9,
                                       -250e-6 + 9.6e-9])

    def test_ref_levels_and_decode_threshold_separate(self):
        # Two threshold systems, never shared (design R-8).
        self.assertEqual(ref_levels(5.0)["rise_low"], 1.5)
        self.assertEqual(ref_levels(5.0)["rise_high"], 3.5)
        self.assertEqual(decode_threshold(5.0), 2.5)


class TestCapability(unittest.TestCase):
    def test_parse_idn(self):
        ident = parse_idn("TEKTRONIX,MSO46B,C012345,CF:91.1CT FV:v2.28.19")
        self.assertEqual(ident["model"], "MSO46B")
        self.assertEqual(ident["firmware"], "v2.28.19")

    def test_identify_mso46b_demo(self):
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO46B,C012345,CF:91.1CT FV:v2.28.19",
                     "SUP4-SREMBD,DEMO-LICENCE")
        self.assertEqual(cap.model, "MSO46B")
        self.assertEqual(cap.bus_trigger, "unknown")  # tri-state default
        self.assertEqual(cap.trigger_mode(), "blocked")
        self.assertTrue(cap.has_decode_option())
        self.assertIn("DEMO-LICENCE", cap.licenses)
        self.assertEqual(cap.licenses_raw, "SUP4-SREMBD,DEMO-LICENCE")

    def test_unknown_model_refused(self):
        cap = CapabilityProfile()
        with self.assertRaises(UnknownModelError):
            cap.identify("TEKTRONIX,MSO99X,C000001,CF:91.1CT FV:v9.9.9",
                         "SUP4-SREMBD")

    def test_bus_trigger_tristate_and_source(self):
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO46B,C012345,CF:91.1CT FV:v2.28.19",
                     "SUP4-SREMBD,DEMO-LICENCE")
        cap.set_bus_trigger(True, source="DEMO-LICENCE")
        self.assertEqual(cap.trigger_mode(), "bus")
        self.assertEqual(cap.trigger_license_source, "DEMO-LICENCE")
        cap.set_bus_trigger(False)
        self.assertEqual(cap.trigger_mode(), "degraded")

    def test_mso24_table(self):
        cap = CapabilityProfile()
        cap.identify("TEKTRONIX,MSO24,C000002,CF:91.1CT FV:v1.0.0",
                     "2-SERIAL")
        self.assertFalse(cap.model_entry()["probe_query"])
        self.assertTrue(cap.has_decode_option())

    def test_license_parse(self):
        self.assertEqual(parse_license_list("SUP4-SREMBD, DEMO-LICENCE"),
                         ["SUP4-SREMBD", "DEMO-LICENCE"])


class TestFakeSessionRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t, cls.ch = p1.load_tek_merged(I2C_ALL)

    def test_preamble_and_curve_roundtrip(self):
        from waveform_fetch import fetch_both_channels
        sess = FakeSession(self.t, self.ch[1], self.ch[2])
        t_out, ch_out, _, warnings = fetch_both_channels(
            sess, len(self.t))
        np.testing.assert_allclose(t_out, self.t, rtol=0, atol=1e-12)
        # 16-bit quantisation: within 1 LSB (10 V / 65536).
        for ch in (1, 2):
            np.testing.assert_allclose(ch_out[ch], self.ch[ch],
                                       atol=10.0 / 65536 + 1e-9)
        self.assertEqual(warnings, [])

    def test_fake_preamble_is_bare_not_keyed(self):
        # The fake must mirror the HEADer-0 live reply (run-report
        # §23): bare values, no "KEY value" pairs — the keyed form
        # was the test-double mismatch that hid the step-10 bug.
        sess = FakeSession(self.t, self.ch[1], self.ch[2])
        reply = sess._preamble(1)
        self.assertNotIn("BYT_NR", reply)
        self.assertNotIn("NR_PT", reply)
        pre = parse_wfmoutpre(reply)
        self.assertEqual(pre["NR_PT"], len(self.t))
        self.assertEqual(pre["BYT_OR"], "LSB")
        self.assertEqual(pre["PT_ORDER"], "LINEAR")

    def test_fetch_uses_preamble_nr_pt_not_request(self):
        # Requested record length != preamble NR_PT (the S1 v11
        # live case: asked 250000, scope holds 625000): the fetch
        # re-writes DATa:STOP to NR_PT and returns the full record.
        from waveform_fetch import fetch_channel
        sess = FakeSession(self.t, self.ch[1], self.ch[2])
        t_out, v_out, pre, warnings = fetch_channel(
            sess, 1, record_length=1000)
        self.assertEqual(len(t_out), len(self.t))
        self.assertEqual(len(v_out), len(self.t))
        self.assertEqual(pre["NR_PT"], len(self.t))
        written = [c for d, c in sess.log if d == ">"]
        self.assertIn("DATa:STOP %d" % len(self.t), written)
        self.assertTrue(any("not the requested 1000" in w
                            for w in warnings))

    def test_fetch_chunked_uses_preamble_nr_pt(self):
        from waveform_fetch import fetch_channel
        sess = FakeSession(self.t, self.ch[1], self.ch[2])
        t_out, v_out, pre, _ = fetch_channel(
            sess, 1, record_length=1000, chunk_points=2000)
        self.assertEqual(len(t_out), len(self.t))
        self.assertEqual(len(v_out), len(self.t))
        np.testing.assert_allclose(v_out, self.ch[1],
                                   atol=10.0 / 65536 + 1e-9)


class TestStage1Flow(unittest.TestCase):
    def test_i2c_all_matches_phase1_golden(self):
        """Stage 1 flow (FakeSession) + unchanged Phase 1 engine must
        reproduce the Phase 1 golden result CSV value-for-value."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            res = run_offline(I2C_ALL, "i2c_ALL", outdir=tmp)
            self.assertEqual(res["summary"], (10, 2, 1))
            golden = os.path.join(_GOAL, "phase1", "output",
                                  "real_result.csv")
            n_eq, n_diff, diffs = compare_with_golden(res["csv"], golden)
            self.assertEqual((n_eq, n_diff), (13, 0), diffs)
            # No flow step failed.
            failed = [s for s in res["log"]["steps"]
                      if s["status"] == "failed"]
            self.assertEqual(failed, [])
            # Licence ignored (Maintainer 2026-12-23): never queried,
            # recorded unknown -- not a confirmed licence.
            self.assertEqual(res["live_meta"]["licence_status"],
                             "unknown")
            self.assertIsNone(res["live_meta"]["licenses_raw"])
            self.assertEqual(res["live_meta"]["licenses"], [])
            self.assertIn("OFFLINE TEST DOUBLE",
                          res["live_meta"]["source"])

    def test_bus_trigger_gate(self):
        """Stage 2 Bus trigger is refused while G2 is 'unknown'."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        cap = CapabilityProfile()
        flow = Stage1Flow(FakeSession(t, ch[1], ch[2]), cap)
        with self.assertRaises(Exception):
            flow.step7_trigger_bus(address7=0x50, data=[0x17])


class TestStep2CleanupRegression(unittest.TestCase):
    """Regression for the S1 step-2 CME (Developer, 2026-12-11,
    run-report §17).

    Maintainer ran S1 with v6 and step 2-cleanup failed with
    FlowError: step 2-cleanup: instrument error EVMsg?=[] ESR=32.
    Root cause: cmd_clear_state() sent bare "MEASUrement:DELete";
    the 4-5-6 manual p.744 requires DELete <QString>, so the scope
    rejected it with CME (ESR 0x20). The old step-2 code also
    swallowed the EVMsg? text ("pre-existing errors noted, not
    fatal") and then failed on the still-set ESR bit, hiding which
    command caused it.
    """

    def _flow(self, fake):
        return Stage1Flow(fake, CapabilityProfile())

    def test_clear_state_commands_produce_no_cme(self):
        """cmd_clear_state() must be accepted by a manual-syntax
        validating fake scope: no queued error, ESR error bits 0,
        and step2_cleanup() completes with status done."""
        self.assertEqual(cmd_clear_state(),
                         ["*CLS", "MEASUrement:DELETEALL"])
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        flow.step2_cleanup()  # must not raise
        done = [s for s in flow.log.steps
                if s["step"] == "2-cleanup" and s["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(fake._errors, [])
        self.assertEqual(fake.check_esr(), 0)

    def test_bare_delete_is_cme_in_fake(self):
        """The fake scope validates DELete syntax per manual p.744:
        the OLD bare command must produce a CME, so the test above
        would have caught the bug before it reached Maintainer' PC.
        DELETEALL (the fix) is accepted with no error."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        fake.write("MEASUrement:DELete")
        errs = fake.drain_errors()
        self.assertEqual(len(errs), 1)
        self.assertIn("DELete", errs[0])
        self.assertEqual(fake.check_esr(), 0x20)
        fake.write("MEASUrement:DELETEALL")
        self.assertEqual(fake.drain_errors(), [])
        self.assertEqual(fake.check_esr(), 0)

    def test_step2_own_error_is_fatal_with_message_text(self):
        """If a step-2 command itself errors, the FlowError must
        carry the EVMsg? text — the old code swallowed it and
        reported only EVMsg?=[] ESR=32."""

        class RejectingSession(FakeSession):
            def write(self, cmd):
                super().write(cmd)
                if cmd == "MEASUrement:DELETEALL":
                    self._errors.append(
                        '222, "Data out of range; '
                        'MEASUrement:DELETEALL"')
                    self.esr |= 0x20

        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = RejectingSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        with self.assertRaises(FlowError) as ctx:
            flow.step2_cleanup()
        self.assertIn("222", str(ctx.exception))
        self.assertIn("DELETEALL", str(ctx.exception))
        failed = [s for s in flow.log.steps
                  if s["step"] == "2-cleanup"]
        self.assertEqual(failed[0]["status"], "failed")
        self.assertIn("222", failed[0]["detail"])

    def test_step2_clears_preexisting_errors(self):
        """Stale errors from a previous session are cleared by *CLS
        and must not fail step 2."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        fake._errors.append('221, "Settings conflict"')
        fake.esr |= 0x20
        flow = self._flow(fake)
        flow.step2_cleanup()  # must not raise
        self.assertEqual(fake._errors, [])
        self.assertEqual(fake.check_esr(), 0)


class TestStep3ChannelsRegression(unittest.TestCase):
    """Regression for the S1 step-3 EXE (Developer, 2026-12-11,
    run-report §18).

    Maintainer ran S1 with v7 and step 3-channels failed with
    FlowError: step 3-channels: instrument error EVMsg?=[] ESR=16.
    Two defects: (a) step 3 wrote 10 commands as one batch and
    checked errors only at the end, so nothing said WHICH command
    raised EXE (0x10); (b) the EVMsg? text was missing at first
    drain although ESR showed EXE -- the scope queues the message
    text asynchronously. Fixes: per-command checking in
    step3_channels (failure names the command) and a retry drain
    in _check_errors when the queue is empty but ESR is non-zero.
    The command itself is NOT changed here: all five are legal per
    the 4-5-6 manual pp.445-468 and the values are in range per the
    4 Series MSO datasheet (offset +/-100 V at 1 V/div, 1 MOhm);
    which command the real scope rejects is what test_step3_probe.py
    (shipped with v8) is for -- see run-report §18.
    """

    def _flow(self, fake):
        return Stage1Flow(fake, CapabilityProfile())

    def test_step3_exe_names_command_and_keeps_text(self):
        """A step-3 command rejected with EXE must raise a FlowError
        naming that exact command and carrying its EVMsg? text --
        the v7 failure reported only 'EVMsg?=[] ESR=16' for the
        whole 10-command batch.

        NOTE (run-report §20): this test models the rejection of a
        command the flow DOES write, so it runs against a NO-PROBE
        fake (probe_ids empty): with a probe attached the fake
        itself rejects the TERmination write with 241, which would
        mix into the drained errors alongside the injected 222 and
        blur what this test isolates."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(
            t, ch[1], ch[2],
            probe_ids=("", ""),
            error_commands={
                "CH2:TERmination 1.0E6": (
                    '222, "Data out of range; CH2:TERmination 1.0E6"',
                    0x10)})
        flow = self._flow(fake)
        flow.step1_identify()
        with self.assertRaises(FlowError) as ctx:
            flow.step3_channels()
        self.assertIn("CH2:TERmination 1.0E6", str(ctx.exception))
        self.assertIn("222", str(ctx.exception))
        failed = [s for s in flow.log.steps
                  if s["step"] == "3-channels"]
        self.assertEqual(failed[0]["status"], "failed")
        self.assertIn("CH2:TERmination 1.0E6", failed[0]["detail"])
        self.assertIn("222", failed[0]["detail"])
        # Per-command checking stops at the failing command: CH1's
        # five writes plus CH2's first two are in the session log,
        # CH2's remaining three were never sent.
        written = [c for d, c in fake.log if d == ">"]
        self.assertIn("CH1:OFFSet 2.5", written)
        self.assertIn("CH2:COUPling DC", written)
        self.assertNotIn("CH2:SCAle 1", written)

    def test_step3_delayed_evmsg_text_recovered_by_retry(self):
        """Models the live symptom exactly: the EVMsg? text is NOT
        in the queue at the first drain after the failing command,
        but ESR already shows EXE (0x10). The _check_errors retry
        (settle, drain again) must recover the text so the
        FlowError names the command AND its message."""

        class DelayedErrorSession(FakeSession):
            def write(self, cmd):
                super().write(cmd)
                if cmd == "CH1:OFFSet 2.5":
                    self._errors.append(
                        '222, "Data out of range; CH1:OFFSet 2.5"')
                    self.esr |= 0x10
                    self._delay_next_drain = True

            def drain_errors(self):
                if getattr(self, "_delay_next_drain", False):
                    self._delay_next_drain = False
                    return []
                return super().drain_errors()

        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = DelayedErrorSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        # Step 1 first (real sequence). The TERmination writes are
        # rejected with 241 by the fake (probe attached) and
        # tolerated by the flow (run-report §20), so the injected
        # OFFSet error is the one that must surface.
        flow.step1_identify()
        with self.assertRaises(FlowError) as ctx:
            flow.step3_channels()
        self.assertIn("CH1:OFFSet 2.5", str(ctx.exception))
        self.assertIn("222", str(ctx.exception))

    def test_step3_happy_path_unchanged(self):
        """Normal fake scope: step 3 completes, no errors, ESR 0.

        Step 1 runs first (real sequence). Both TERmination writes
        are rejected with 241 by the fake (TPP1000 attached) and
        tolerated by the flow; the 250 kOhm readbacks are recorded
        in live_meta (run-report §20)."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        flow.step1_identify()
        flow.step3_channels()  # must not raise
        done = [s for s in flow.log.steps
                if s["step"] == "3-channels" and s["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(fake._errors, [])
        self.assertEqual(fake.check_esr(), 0)
        written = [c for d, c in fake.log if d == ">"]
        self.assertIn("CH1:TERmination 1.0E6", written)
        self.assertIn("CH2:TERmination 1.0E6", written)
        self.assertEqual(flow.live_meta["termination"]["CH1"]["mode"],
                         "skipped-241")
        self.assertEqual(flow.live_meta["termination"]["CH2"]["mode"],
                         "skipped-241")
        self.assertEqual(
            flow.live_meta["termination"]["CH1"]["readback_ohm"],
            250000.0)
        self.assertEqual(
            flow.live_meta["termination"]["CH2"]["readback_ohm"],
            250000.0)


class TestStep3Termination241Regression(unittest.TestCase):
    """Regression for the S1 step-3 TERmination 241 (Developer, 2026-12-11,
    run-report §20).

    Maintainer' probe run (2026-12-11 11:43) located the v7 step-3 EXE:
    only CH1/CH2:TERmination 1.0E6 failed, both with EVMsg 241
    "Hardware missing; Invalid termination value" / ESR 0x10, while
    both channels had TPP1000 attached and TERmination? read back
    250 kOhm before and after. Manual p.468: available arguments
    depend on the attached accessories; error 241 is "Hardware
    missing" (manual p.1772). Fix (PROBE-INDEPENDENT, Maintainer
    2026-12-11 11:48): the flow always tries the write and
    tolerates exactly error 241 -- it logs the 241 text, reads
    TERmination? back and continues with the readback value. No
    probe query is involved: MSO 2 HAS the TERmination command
    (manual p.2-197, same accessory note) but NO probe SCPI at
    all, so a PRObe:ID? branch would fail there. The skip is
    NEVER conditioned on "readback == 1 MOhm" either: the live
    readback is 250 kOhm, so that test would never fire.
    """

    def _flow(self, fake):
        return Stage1Flow(fake, CapabilityProfile())

    def test_termination_241_tolerated_and_readback_recorded(self):
        """TPP1000 on both channels: the TERmination writes are
        sent, rejected with 241, tolerated; both 250 kOhm readbacks
        land in live_meta and step 3 passes with ESR 0. This is
        the live probe outcome replayed."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        flow.step1_identify()
        flow.step3_channels()  # must not raise
        written = [c for d, c in fake.log if d == ">"]
        self.assertIn("CH1:TERmination 1.0E6", written)
        self.assertIn("CH2:TERmination 1.0E6", written)
        # The other eight step-3 commands are still written.
        self.assertIn("CH1:COUPling DC", written)
        self.assertIn("CH2:OFFSet 2.5", written)
        # The tolerated 241 is logged as a degraded note, not a
        # failure, and the step still records exactly one done.
        degraded = [s for s in flow.log.steps
                    if s["step"] == "3-channels"
                    and s["status"] == "degraded"]
        self.assertEqual(len(degraded), 2)
        self.assertIn("241", degraded[0]["detail"])
        done = [s for s in flow.log.steps
                if s["step"] == "3-channels" and s["status"] == "done"]
        self.assertEqual(len(done), 1)
        term = flow.live_meta["termination"]
        for ch_no in (1, 2):
            self.assertEqual(term["CH%d" % ch_no]["mode"],
                             "skipped-241")
            # Readback is 250 kOhm, NOT 1 MOhm -- and the write
            # was still attempted first: the decision is the 241
            # error itself, never the readback value.
            self.assertEqual(term["CH%d" % ch_no]["readback_ohm"],
                             250000.0)
        self.assertEqual(fake.check_esr(), 0)

    def test_no_probe_write_accepted(self):
        """No probe attached (PRObe:ID? empty): the TERmination
        1.0E6 writes are accepted and recorded as written."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2], probe_ids=("", ""))
        flow = self._flow(fake)
        flow.step1_identify()
        flow.step3_channels()  # must not raise
        written = [c for d, c in fake.log if d == ">"]
        self.assertIn("CH1:TERmination 1.0E6", written)
        self.assertIn("CH2:TERmination 1.0E6", written)
        term = flow.live_meta["termination"]
        self.assertEqual(term["CH1"]["mode"], "written")
        self.assertEqual(term["CH2"]["mode"], "written")
        self.assertEqual(term["CH1"]["value_ohm"], 1.0e6)
        self.assertEqual(fake.check_esr(), 0)

    def test_termination_non241_error_stays_fatal(self):
        """The toleration is 241-specific: a 222 EXE on the
        TERmination write must still fail the flow, naming the
        command and carrying the text. (No probe here, so the
        fake's built-in 241 rejection does not mix in.)"""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(
            t, ch[1], ch[2], probe_ids=("", ""),
            error_commands={
                "CH1:TERmination 1.0E6": (
                    '222, "Data out of range; CH1:TERmination 1.0E6"',
                    0x10)})
        flow = self._flow(fake)
        flow.step1_identify()
        with self.assertRaises(FlowError) as ctx:
            flow.step3_channels()
        self.assertIn("CH1:TERmination 1.0E6", str(ctx.exception))
        self.assertIn("222", str(ctx.exception))
        self.assertNotIn("241", str(ctx.exception))

    def test_fake_rejects_termination_write_when_probe_attached(self):
        """The offline double models the real scope: writing
        TERmination while a probe is attached queues 241/EXE.
        This is the guard that would have caught the S1 defect
        offline -- the old fake silently accepted the write."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        fake.write("CH1:TERmination 1.0E6")
        self.assertEqual(fake.check_esr(), 0x10)
        self.assertTrue(any("241" in m for m in fake.drain_errors()))
        # Same write with no probe attached is accepted.
        fake2 = FakeSession(t, ch[1], ch[2], probe_ids=("", ""))
        fake2.write("CH1:TERmination 1.0E6")
        self.assertEqual(fake2.check_esr(), 0)
        self.assertEqual(fake2.drain_errors(), [])

    def test_cmd_setup_channel_unchanged(self):
        """cmd_setup_channel still emits the five legacy commands
        including 'CH<x>:TERmination 1.0E6' -- the 241 decision
        lives in the flow (acquisition._write_termination), not in
        the command builder."""
        from instrument import cmd_setup_channel
        cmds = cmd_setup_channel(1, 5.0)
        self.assertEqual(cmds, [
            "CH1:COUPling DC",
            "CH1:TERmination 1.0E6",
            "CH1:BANdwidth FULl",
            "CH1:SCAle 1",
            "CH1:OFFSet 2.5",
        ])

    def test_is_termination_241_predicate(self):
        """_is_termination_241: only a pure 241/EXE is tolerable."""
        from acquisition import _is_termination_241
        self.assertTrue(_is_termination_241(
            ['241, "Hardware missing; Invalid termination value; '
             'CH1:TERmination 1.0E6"'], 0x10))
        self.assertFalse(_is_termination_241(
            ['222, "Data out of range"'], 0x10))
        self.assertFalse(_is_termination_241([], 0x10))
        self.assertFalse(_is_termination_241(
            ['241, "Hardware missing"'], 0x20))
        self.assertFalse(_is_termination_241(
            ['241, "Hardware missing"',
             '222, "Data out of range"'], 0x10))


class TestStep8TimeoutRegression(unittest.TestCase):
    """Regression for the S1 step-8 timeout (Developer, 2026-12-11,
    run-report §21).

    S1 v9 passed steps 0-7 but step 8 raised "not triggered within
    10 s" with no record of what the scope was doing — the message
    could not tell a sparse-burst DUT (waiting for a burst that
    never came) from a wrong trigger condition. DUT traffic is
    bursty: the live screenshot's first half-window is all idle and
    one burst is only 2 packets; Tek000's fSCL pool is n=65 vs
    Tek001 n=10,371. Fix: default timeout 10 s -> 60 s (flow
    default + run_live.py --timeout), step 7 records the trigger
    level readback in live_meta (S1 never wrote TRIGger:A:LEVel,
    so the level was the residual 2.32 V), and the step-8 timeout
    records the last polled TRIGger:STATE?, its parsed form, and
    every distinct state seen — in the log, in live_meta, and in
    the FlowError itself.
    """

    def _flow(self, fake, timeout_s=60.0):
        return Stage1Flow(fake, CapabilityProfile(),
                          timeout_s=timeout_s)

    def test_timeout_records_last_state_and_live_meta(self):
        """Fake scope still waiting (TRIGger:STATE? = READY): a
        0.3 s timeout raises FlowError naming the last state, and
        live_meta + log keep the full record — not a bare
        'not triggered' message."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2], trigger_state="READY")
        flow = self._flow(fake, timeout_s=0.3)
        with self.assertRaises(FlowError) as ctx:
            flow.step8_acquire()
        self.assertIn("READY", str(ctx.exception))
        self.assertIn("not triggered within 0 s", str(ctx.exception))
        rec = flow.live_meta["acquire_timeout"]
        self.assertEqual(rec["last_trigger_state"], "READY")
        self.assertEqual(rec["last_trigger_state_parsed"], "other")
        self.assertEqual(rec["states_seen"], ["READY"])
        self.assertEqual(rec["timeout_s"], 0.3)
        self.assertGreaterEqual(rec["n_polls"], 1)
        failed = [s for s in flow.log.steps
                  if s["step"] == "8-acquire"
                  and s["status"] == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertIn("READY", failed[0]["detail"])
        self.assertIn("NOT reused", failed[0]["detail"])

    def test_timeout_default_60_and_cli_option(self):
        """Default is 60 s now (was 10 s): flow default, CLI
        default, --timeout override, and the flow honours the
        value it is constructed with."""
        from run_live import build_arg_parser
        t, ch = p1.load_tek_merged(I2C_ALL)
        self.assertEqual(Stage1Flow(
            FakeSession(t, ch[1], ch[2]),
            CapabilityProfile()).timeout_s, 60.0)
        parser = build_arg_parser()
        self.assertEqual(parser.parse_args([]).timeout, 60.0)
        self.assertEqual(parser.parse_args(
            ["--timeout", "45"]).timeout, 45.0)
        t, ch = p1.load_tek_merged(I2C_ALL)
        flow = self._flow(FakeSession(t, ch[1], ch[2]), timeout_s=45.0)
        self.assertEqual(flow.timeout_s, 45.0)

    def test_step7_records_trigger_level(self):
        """EDGE trigger: step 7 reads TRIGger:A:LEVel:CH1? back
        (2.32 V, the live residual) into live_meta; START trigger
        has no independent level, so it records None."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        flow.step7_trigger()  # must not raise
        self.assertEqual(flow.live_meta["trigger"]["level_v"], 2.32)
        self.assertEqual(flow.live_meta["trigger_level_raw"],
                         "2.320000E+0")
        done = [s for s in flow.log.steps
                if s["step"] == "7-trigger" and s["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertIn("2.32", done[0]["detail"])
        start_flow = Stage1Flow(fake, CapabilityProfile(),
                                trigger="start")
        start_flow.step7_trigger()
        self.assertIsNone(start_flow.live_meta["trigger"]["level_v"])

    def test_step8_success_path_unchanged(self):
        """Happy path: the fake answers TRIGGER at once, step 8
        completes and logs done — the timeout rewrite did not
        change a passing acquisition."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        flow.step8_acquire()  # must not raise
        done = [s for s in flow.log.steps
                if s["step"] == "8-acquire" and s["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertIn("TRIGGER", done[0]["detail"])

    def test_step8_save_counts_as_acquired(self):
        """SAVE is the post-acquisition resting state (manual p.1732:
        'in save mode and is not acquiring data'), so step 8 must
        complete on it — the v10 probe run showed the scope reaching
        SAVE on DUT bursts while the TRIG/STOP-only poller reported
        NO trigger. The fake answers SAVE at once: step 8 completes
        and logs done, no timeout."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2], trigger_state="SAVE")
        flow = self._flow(fake)
        flow.step8_acquire()  # must not raise
        done = [s for s in flow.log.steps
                if s["step"] == "8-acquire" and s["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertIn("SAVE", done[0]["detail"])
        self.assertNotIn("acquire_timeout", flow.live_meta)


class TestBusTriggerS1Regression(unittest.TestCase):
    """Regression for the S1 new direction (Maintainer 2026-12-11 14:14,
    run-report §21): default setup -> CH1/CH2 enable -> bus B1
    I2C -> Bus Address/Data trigger 0x50/0x17 -> Autoset ->
    conditional re-apply -> acquire (60 s). This replaces the EDGE
    fallback route (the v9 step-8 timeout showed a 10 s wait on an
    edge trigger misses sparse bursts) and reverses two §13.2
    decisions: the flow now DOES reset the instrument (*RST) and
    DOES run Autoset — with verification + re-application answering
    the old objection instead of ignoring Autoset.
    """

    def _flow(self, fake, **kw):
        kw.setdefault("trigger", "bus")
        kw.setdefault("record_length", len(fake.t))
        return Stage1Flow(fake, CapabilityProfile(), **kw)

    def test_bus_flow_end_to_end_offline(self):
        """Full Stage1Flow.run() with trigger='bus' on FakeSession:
        *RST first, channels enabled, W0' passed, Bus trigger
        written (0x50/0x17), Autoset run, no re-apply needed (the
        fake's readbacks match the targets), step 8 triggers, fetch
        completes — and the measurement still matches the Phase 1
        golden value-for-value (the new setup order changes how the
        capture is triggered, not what is measured)."""
        import tempfile
        from live_measure import (measure_live, write_live_outputs,
                                  worst_traceability_stub)
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        try:
            t_live, ch_live = flow.run()
        finally:
            flow.step13_disconnect()
        written = [c for d, c in fake.log if d == ">"]
        self.assertEqual(written[0], "HEADer 0")
        # Connect-time event-queue drain (Maintainer 2026-12-23)
        # sits between HEADer 0 and identify (EVMsg?; the fake's
        # check_esr does not log its *ESR? query). Identify /
        # model check runs BEFORE *RST (Verifier F1-UX 2026-12-23)
        # so an unsupported model is never reset first.
        self.assertEqual(written[1], "EVMsg? ?")
        self.assertLess(written.index("*IDN? ?"),
                        written.index("*RST"))
        self.assertEqual(written.count("HEADer 0"), 2)  # re-written
        self.assertLess(written.index("*RST"),
                        written.index("CH1:COUPling DC"))
        self.assertIn("DISPlay:GLOBal:CH1:STATE ON", written)
        self.assertIn("DISPlay:GLOBal:CH2:STATE ON", written)
        self.assertIn('TRIGger:A:BUS:B1:I2C:ADDRess:VALue "1010000"',
                      written)
        self.assertIn('TRIGger:A:BUS:B1:I2C:DATa:VALue "00010111"',
                      written)
        self.assertIn("AUTOSet EXECute", written)
        self.assertEqual(flow.live_meta["w0prime"], "passed")
        self.assertEqual(flow.live_meta["trigger"]["type"], "bus")
        self.assertEqual(flow.live_meta["trigger"]["level_v"], 2.32)
        self.assertEqual(flow.live_meta["autoset"]["trigger_type"],
                         "BUS")
        self.assertNotIn("reapply_reasons",
                         flow.live_meta["autoset"])
        self.assertEqual([s for s in flow.log.steps
                          if s["status"] == "failed"], [])
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        results, detail = measure_live(t_live, ch_live[1], ch_live[2],
                                       5.0, "Fm", items)
        live_meta = dict(flow.live_meta)
        live_meta.update({"source": "OFFLINE TEST DOUBLE",
                          "offline_csv": "i2c_ALL.csv", "vdd": 5.0,
                          "mode": "Fm"})
        with tempfile.TemporaryDirectory() as tmp:
            csv_out, _ = write_live_outputs(
                "live_i2c_ALL", tmp, results, detail, items, "Fm",
                live_meta, flow.log.to_dict(),
                worst_traceability_stub(results, detail))
            golden = os.path.join(_GOAL, "phase1", "output",
                                  "real_result.csv")
            n_eq, n_diff, diffs = compare_with_golden(csv_out, golden)
            self.assertEqual((n_eq, n_diff), (13, 0), diffs)

    def test_step10_records_actual_record_length(self):
        """Step 10 reads back the actual HORizontal:RECOrdlength? /
        SAMPLERate? at fetch time into live_meta["fetch"]
        (run-report §23) — the scope may hold a different record
        than asked for (S1 v11: asked 250000, scope holds 625000).
        Offline the fake reports len(t), matching the request."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = self._flow(fake)
        try:
            flow.run()
        finally:
            flow.step13_disconnect()
        fetch = flow.live_meta["fetch"]
        self.assertEqual(fetch["record_length_readback"], len(t))
        self.assertEqual(fetch["preamble_nr_pt"], {1: len(t),
                                                   2: len(t)})
        self.assertEqual(fetch["n_points"], len(t))

    def test_bus_trigger_gate_still_blocks(self):
        """Bus trigger unavailable (fake rejects TRIGger:A:BUS):
        W0' fails, step 7 raises the gate FlowError, and the flow
        never reaches step 8 or the fetch — no silent EDGE
        fallback, no waveform taken."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2], bus_trigger_ok=False)
        flow = self._flow(fake)
        with self.assertRaises(FlowError) as ctx:
            flow.run()
        self.assertIn("Bus trigger", str(ctx.exception))
        steps = [s["step"] for s in flow.log.steps]
        self.assertIn("W0'-g2", steps)
        self.assertNotIn("8-acquire", steps)
        written = [c for d, c in fake.log if d == ">"]
        self.assertNotIn("CURVe?", [c.rsplit(" ", 1)[0]
                                    for c in written])

    def test_autoset_mismatch_reapplies(self):
        """Fake Autoset leaves a short timebase (10 us/div -> 100 us
        window, too short for a full 0x50 transaction) and a wrong
        scale (2 V/div): the flow detects the short window, ignores
        the scale (record rule §22: Autoset's scale/offset stay),
        re-applies ONLY the horizontal setup (7c-reapply), and
        still completes the run. The re-apply reason names the
        window; channels are not re-applied."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2], autoset_overrides={
            "HORizontal:SCAle?": "1.000000E-05",
            "CH1:SCAle?": "2.000000E+00"})
        flow = self._flow(fake)
        try:
            flow.run()
        finally:
            flow.step13_disconnect()
        reasons = flow.live_meta["autoset"]["reapply_reasons"]
        self.assertEqual(len(reasons), 1)
        self.assertTrue(any("window" in r for r in reasons))
        self.assertFalse(any("scale" in r for r in reasons))
        reapplied = [s for s in flow.log.steps
                     if s["step"] == "7c-reapply"
                     and s["status"] == "done"]
        self.assertEqual(len(reapplied), 1)
        # Step 3 ran once (first pass only — channels are never
        # re-applied after Autoset); step 4 ran twice (first pass
        # + re-apply).
        done3 = [s for s in flow.log.steps
                 if s["step"] == "3-channels" and s["status"] == "done"]
        done4 = [s for s in flow.log.steps
                 if s["step"] == "4-horizontal"
                 and s["status"] == "done"]
        self.assertEqual(len(done3), 1)
        self.assertEqual(len(done4), 2)
        self.assertEqual([s for s in flow.log.steps
                          if s["status"] == "failed"], [])

    def test_channel_enable_flips_display_off(self):
        """CH2 display off at the start (as *RST leaves it): step 3
        turns it on and the readback proves it."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2], display_off=(2,))
        self.assertEqual(fake.query("DISPlay:GLOBal:CH2:STATE?"), "0")
        flow = self._flow(fake)
        flow.step1_identify()
        flow.step3_channels()  # must not raise
        self.assertEqual(fake.query("DISPlay:GLOBal:CH2:STATE?"), "1")
        self.assertEqual(fake.query("DISPlay:GLOBal:CH1:STATE?"), "1")

    def test_autoset_needs_reapply_unit(self):
        """_autoset_needs_reapply (record rule §22): matching
        readbacks pass; a short window, a coarse dt, and an
        unreadable readback each name themselves. Scale and record
        length are NOT criteria — Autoset's scale stays, and the
        record length only matters through dt and the window."""
        from acquisition import _autoset_needs_reapply
        cap = CapabilityProfile()
        good = {"scale": {1: 0.64, 2: 0.68},
                "timebase_s_per_div": 40e-6, "record_length": 250000,
                "dt_s": 1.6e-9}
        self.assertEqual(_autoset_needs_reapply(good, cap), [])
        # Autoset's scale is kept, however far from 1 V/div.
        wrong_scale = dict(good, scale={1: 2.0, 2: 1.0})
        self.assertEqual(_autoset_needs_reapply(wrong_scale, cap), [])
        # Record length is not compared either.
        wrong_rl = dict(good, record_length=None)
        self.assertEqual(_autoset_needs_reapply(wrong_rl, cap), [])
        # 10 us/div -> 100 us window < 400 us minimum.
        short_window = dict(good, timebase_s_per_div=10e-6)
        reasons = _autoset_needs_reapply(short_window, cap)
        self.assertEqual(len(reasons), 1)
        self.assertIn("window", reasons[0])
        # A long window is fine even though it differs from the
        # 40 us/div target (the criterion is the window, not an
        # exact timebase match).
        long_window = dict(good, timebase_s_per_div=100e-6)
        self.assertEqual(_autoset_needs_reapply(long_window, cap), [])
        bad_dt = dict(good, dt_s=1e-6)
        self.assertTrue(any("sampling" in r for r in
                            _autoset_needs_reapply(bad_dt, cap)))
        bad_tb = dict(good, timebase_s_per_div=None)
        self.assertTrue(any("timebase" in r for r in
                            _autoset_needs_reapply(bad_tb, cap)))
        bad_dt_none = dict(good, dt_s=None)
        self.assertTrue(any("samplerate" in r for r in
                            _autoset_needs_reapply(bad_dt_none, cap)))

    def test_flow_defaults_horizontal_targets(self):
        """Stage 1/2 defaults are the record's horizontal targets
        (40 us/div + 250000 pts, dt 1.6 ns, 400 us window),
        not the old 50 us/div + 312500 pts (run-report §22)."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        cap = CapabilityProfile()
        f1 = Stage1Flow(FakeSession(t, ch[1], ch[2]), cap)
        self.assertEqual(f1.record_length, 250000)
        self.assertEqual(f1.timebase, 40e-6)
        f2 = Stage2Flow(FakeSession(t, ch[1], ch[2]), cap)
        self.assertEqual(f2.record_length, 250000)
        self.assertEqual(f2.timebase, 40e-6)

    def test_stage1_run_omits_ref_levels(self):
        """S1 run() does not set the scope's measurement reference
        levels (run-report §22): the engine thresholds the fetched
        waveform in Python, and Maintainer' recorded manual operation
        leaves them at defaults. The full offline bus run completes
        with no '5-ref-levels' step and no ref_levels in live_meta.
        (Stage 2 keeps step 5 for its step-11 built-in cross-check;
        see test_phase2_stage2_3.)"""
        t, ch = p1.load_tek_merged(I2C_ALL)
        flow = self._flow(FakeSession(t, ch[1], ch[2]))
        try:
            flow.run()
        finally:
            flow.step13_disconnect()
        self.assertEqual([s for s in flow.log.steps
                          if s["step"] == "5-ref-levels"], [])
        self.assertNotIn("ref_levels", flow.live_meta)
        self.assertEqual([s for s in flow.log.steps
                          if s["status"] == "failed"], [])

    def test_cli_defaults_to_bus_trigger(self):
        """run_live defaults: --trigger bus (Maintainer 2026-12-11),
        --timeout 60; both overridable."""
        from run_live import build_arg_parser
        parser = build_arg_parser()
        self.assertEqual(parser.parse_args([]).trigger, "bus")
        self.assertEqual(parser.parse_args([]).timeout, 60.0)
        self.assertEqual(parser.parse_args(
            ["--trigger", "edge"]).trigger, "edge")
        args = parser.parse_args(["--bus-address", "0x79",
                                  "--bus-data", "77,A7"])
        self.assertEqual(args.bus_address, "0x79")
        self.assertEqual(args.bus_data, "77,A7")


class TestCaptureWindow(unittest.TestCase):
    """--window-us backend (Maintainer 2026-12-11 17:12, run-report
    §29): 400 us default / 1 ms / 2 ms, record length scales to
    keep dt 0.64 ns, a scope record-length cap degrades (warns,
    continues) instead of stopping, and Autoset re-apply uses the
    selected window as its minimum."""

    def test_window_targets(self):
        from acquisition import capture_window_targets
        self.assertEqual(
            capture_window_targets(400),
            {"window_us": 400, "timebase_s_per_div": 40e-6,
             "record_length": 625000, "target_dt_s": 0.64e-9})
        self.assertEqual(capture_window_targets(1000)["record_length"],
                         1562500)
        self.assertEqual(
            capture_window_targets(1000)["timebase_s_per_div"], 100e-6)
        self.assertEqual(capture_window_targets(2000)["record_length"],
                         3125000)
        self.assertEqual(
            capture_window_targets(2000)["timebase_s_per_div"], 200e-6)
        # v37.6 custom window: 500 us is valid now.
        self.assertEqual(
            capture_window_targets(500)["record_length"], 781250)
        with self.assertRaises(ValueError):
            capture_window_targets(99)
        with self.assertRaises(ValueError):
            capture_window_targets(200001)

    def test_cli_window_default_and_choices(self):
        from run_live import build_arg_parser
        parser = build_arg_parser()
        self.assertEqual(parser.parse_args([]).window_us, 400)
        self.assertEqual(parser.parse_args(
            ["--window-us", "1000"]).window_us, 1000)
        self.assertEqual(parser.parse_args(
            ["--window-us", "2000"]).window_us, 2000)
        self.assertEqual(parser.parse_args(
            ["--window-us", "500"]).window_us, 500)

    def test_default_constructor_unchanged(self):
        """Legacy constructor (offline harness / Stage 2) keeps the
        v15 defaults exactly; only an explicit window_us derives
        the 625000-point target."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        cap = CapabilityProfile()
        legacy = Stage1Flow(FakeSession(t, ch[1], ch[2]), cap)
        self.assertEqual(legacy.record_length, 250000)
        self.assertEqual(legacy.timebase, 40e-6)
        self.assertEqual(legacy.window_us, 400)
        self.assertIsNone(legacy.window_target_record_length)
        explicit = Stage1Flow(FakeSession(t, ch[1], ch[2]), cap,
                              window_us=400)
        self.assertEqual(explicit.record_length, 625000)
        self.assertEqual(explicit.timebase, 40e-6)

    def test_step4_writes_window_targets(self):
        from acquisition import capture_window_targets
        t = np.arange(1000) * 0.64e-9
        wave = np.zeros(1000)
        for window_us in (400, 1000, 2000):
            targets = capture_window_targets(window_us)
            fake = FakeSession(t, wave, wave,
                               record_length_cap=10000000)
            flow = Stage1Flow(fake, CapabilityProfile(),
                              window_us=window_us)
            flow.step4_horizontal()
            written = [c for d, c in fake.log if d == ">"]
            self.assertIn(
                "HORizontal:MODE:RECOrdlength %d"
                % targets["record_length"], written)
            self.assertTrue(any(
                c.startswith("HORizontal:MODE:SAMPLERate ")
                for c in written))
            self.assertIn("HORizontal:SCAle %g"
                          % targets["timebase_s_per_div"], written)
            cw = flow.live_meta["capture_window"]
            self.assertEqual(cw["requested_window_us"], window_us)
            self.assertEqual(cw["actual_record_length"],
                             targets["record_length"])
            self.assertAlmostEqual(cw["actual_dt_ns"], 0.64)
            self.assertFalse(cw["degraded"])

    def test_record_length_cap_degrades_and_continues(self):
        """Scope cap 625000 < 1 ms target 1562500: flow completes,
        capture_window records actual dt 1.6 ns + degraded, and
        finish_live_run prints the dt-coarser warning."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        t = t * 0.5  # dt 3.2 ns -> capped-record dt 1.6 ns
        fake = FakeSession(t, ch[1], ch[2],
                           record_length_cap=625000)
        flow = Stage1Flow(fake, CapabilityProfile(), trigger="bus",
                          window_us=1000)
        try:
            t_live, ch_live = flow.run()
        finally:
            flow.step13_disconnect()
        cw = flow.live_meta["capture_window"]
        self.assertTrue(cw["degraded"])
        self.assertEqual(cw["actual_record_length"], 625000)
        self.assertEqual(cw["target_record_length"], 1562500)
        self.assertAlmostEqual(cw["actual_dt_ns"], 1.6)
        self.assertIn("coarser", cw["warning"])
        self.assertEqual([s for s in flow.log.steps
                          if s["status"] == "failed"], [])
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(buf):
                finish_live_run(
                    flow, t_live, ch_live, 5.0, "Fm", tmp,
                    source_label="TEST (FakeSession)",
                    cap=CapabilityProfile(), stem="live_S1_cap")
        self.assertIn("warning: capture window 1000 us", buf.getvalue())
        self.assertIn("actual dt 1.600 ns", buf.getvalue())

    def test_autoset_reapply_uses_selected_window(self):
        """Autoset leaves 40 us/div (400 us) while 1 ms is
        selected: re-apply triggers on the selected window,
        restores 100 us/div + 1562500 pts, channels untouched."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        t = t * 0.2  # dt 3.2 ns -> target dt 0.64 ns
        fake = FakeSession(
            t, ch[1], ch[2], record_length_cap=10000000,
            autoset_overrides={"HORizontal:SCAle?": "4.000000E-05"})
        flow = Stage1Flow(fake, CapabilityProfile(), trigger="bus",
                          window_us=1000)
        try:
            flow.run()
        finally:
            flow.step13_disconnect()
        reasons = flow.live_meta["autoset"]["reapply_reasons"]
        self.assertTrue(any("1000 us selected" in r for r in reasons))
        done3 = [s for s in flow.log.steps
                 if s["step"] == "3-channels" and s["status"] == "done"]
        self.assertEqual(len(done3), 1)
        cw = flow.live_meta["capture_window"]
        self.assertEqual(cw["actual_record_length"], 1562500)
        self.assertAlmostEqual(cw["actual_dt_ns"], 0.64)
        self.assertFalse(cw["degraded"])

    def test_window_switch_2ms_then_400us_restores_dt(self):
        """Live 2026-12-14 (§36): a 2 ms GUI run hit the scope
        record cap (2500000 < 3125000 target, dt 0.800 ns,
        degraded warning — expected), then the next 400 us run
        ALSO read back 500000 pts / dt 0.800 ns with the warning,
        where earlier 400 us runs reached 625000 / 0.64 ns.
        Autoset had left the coarser record and the re-apply
        criteria (window >= selected, dt <= 150 ns) both passed,
        so nothing restored the selected window's targets.
        Regression: same fake, 2 ms run first (cap 2500000,
        degraded), then a 400 us run whose Autoset leaves
        500000 / 0.800 ns — re-apply must fire on the window
        targets and the fetched record must be 625000 / 0.64 ns,
        not degraded."""
        t, ch = p1.load_tek_merged(I2C_ALL)
        t = t * 0.25  # dt 0.8 ns, the capped 2 ms record's dt
        fake = FakeSession(t, ch[1], ch[2],
                           record_length_cap=2500000)
        flow2ms = Stage1Flow(fake, CapabilityProfile(),
                             trigger="bus", window_us=2000)
        try:
            flow2ms.run()
        finally:
            flow2ms.step13_disconnect()
        cw = flow2ms.live_meta["capture_window"]
        self.assertTrue(cw["degraded"])
        self.assertEqual(cw["actual_record_length"], 2500000)
        self.assertAlmostEqual(cw["actual_dt_ns"], 0.8)
        # Next run, 400 us selected; Autoset leaves the coarser
        # 500000-point / 0.800 ns record the live run showed.
        fake._autoset_overrides = {
            "HORizontal:SCAle?": "4.000000E-05",
            "HORizontal:RECOrdlength?": "500000",
            "HORizontal:SAMPLERate?": "1.250000E+09",
        }
        fake._autoset_applied = False
        fake.t = fake.t * 0.8  # new capture at dt 0.64 ns
        flow = Stage1Flow(fake, CapabilityProfile(), trigger="bus",
                          window_us=400)
        try:
            flow.run()
        finally:
            flow.step13_disconnect()
        reasons = flow.live_meta["autoset"]["reapply_reasons"]
        self.assertTrue(any("0.800 ns" in r for r in reasons))
        self.assertTrue(any("500000" in r for r in reasons))
        cw = flow.live_meta["capture_window"]
        self.assertEqual(cw["actual_record_length"], 625000)
        self.assertAlmostEqual(cw["actual_dt_ns"], 0.64)
        self.assertFalse(cw["degraded"])
        self.assertIsNone(cw["warning"])


class TestLivePathFinish(unittest.TestCase):
    """Regression for the v12 live-path gap (run-report §24): main()
    --resource used to discard flow.run()'s (t, ch) and print "live
    run complete (unexpected on this VM)" — no measurement, no
    outputs. finish_live_run() now measures + writes + prints, and
    is exercised here with a FakeSession-driven bus flow (no
    instrument, no PyVISA). --stage2/--stage3 stay offline-only
    and are untouched by this change."""

    def _bus_flow(self):
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        flow = Stage1Flow(fake, CapabilityProfile(), trigger="bus",
                          record_length=len(t),
                          timebase_s_per_div=40e-6)
        try:
            t_live, ch_live = flow.run()
        finally:
            flow.step13_disconnect()
        return flow, t_live, ch_live

    def test_finish_live_run_writes_outputs_and_summary(self):
        """After flow.run(): results exist, CSV/JSON/waveform CSV
        are written, stdout carries the totals, per-item values
        and output paths, the values match the Phase 1 golden
        13/13, and the saved waveform CSV reloads exactly."""
        import tempfile
        flow, t_live, ch_live = self._bus_flow()
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.redirect_stdout(buf):
                res = finish_live_run(
                    flow, t_live, ch_live, 5.0, "Fm", tmp,
                    source_label="TEST (FakeSession)",
                    cap=CapabilityProfile(), stem="live_S1_test",
                    elapsed_s=1.5)
            out = buf.getvalue()
            self.assertTrue(os.path.isfile(res["csv"]))
            self.assertTrue(os.path.isfile(res["json"]))
            self.assertTrue(os.path.isfile(res["waveform"]))
            self.assertEqual(res["summary"],
                             summarize(res["results"]))
            self.assertIn("live_S1_test (LIVE):", out)
            self.assertIn("Pass", out)
            self.assertIn("Fail", out)
            for item in p1.TABLE11_ORDER:
                self.assertIn(item, out)
            self.assertIn(res["csv"], out)
            self.assertIn(res["json"], out)
            self.assertIn(res["waveform"], out)
            golden = os.path.join(_GOAL, "phase1", "output",
                                  "real_result.csv")
            n_eq, n_diff, diffs = compare_with_golden(res["csv"],
                                                       golden)
            self.assertEqual((n_eq, n_diff), (13, 0), diffs)
            with open(res["json"], encoding="utf-8") as f:
                payload = json.load(f)
            self.assertEqual(payload["live_meta"]["source"],
                             "TEST (FakeSession)")
            # capture_time: written by step 8 at acquisition
            # completion, ISO local time with UTC offset
            # (Maintainer 2026-12-14 HTML point 3).
            self.assertRegex(
                payload["live_meta"]["capture_time"],
                r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
            self.assertIn("execution_log", payload)
            self.assertIn("traceability", payload)
            # dt_ns is the ACTUAL fetched waveform rate, not the
            # step-4 pre-Autoset value.
            self.assertEqual(
                payload["live_meta"]["dt_ns"],
                float(np.median(np.diff(t_live))) * 1e9)
            self.assertEqual(
                payload["live_meta"]["waveform_csv"],
                "live_S1_test_waveform.csv")
            timing = payload["live_meta"]["fetch"]["timing_s"]
            for key in ("readback_s", "preflight_s",
                        "setup_preamble_s", "transfer_s",
                        "convert_validate_s", "total_s"):
                self.assertIn(key, timing)
                self.assertGreaterEqual(timing[key], 0.0)
            self.assertGreaterEqual(
                timing["total_s"],
                timing["transfer_s"] + timing["convert_validate_s"])
            self.assertIn("fetch timing (curve): total", out)
            self.assertIn("transfer", out)
            self.assertIn("convert/validate", out)
            t2, ch2 = p1.load_tek_merged(res["waveform"])
            self.assertEqual(len(t2), len(t_live))
            np.testing.assert_allclose(t2, t_live, rtol=0, atol=1e-9)
            np.testing.assert_allclose(ch2[1], ch_live[1], rtol=1e-7)
            np.testing.assert_allclose(ch2[2], ch_live[2], rtol=1e-7)

    def test_live_run_stem_is_timestamped(self):
        """Default live stems carry a timestamp (live_S1_YYYYMMDD_
        HHMMSS) so repeat live runs never overwrite each other or
        the offline live_* stems."""
        self.assertRegex(live_run_stem(),
                         r"^live_S1_\d{8}_\d{6}$")
        self.assertNotIn(live_run_stem(),
                         ("live_i2c_ALL", "live_Tek000",
                          "live_Tek001"))


class TestPackageLayout(unittest.TestCase):
    """Regression for the v13 live crash (run-report §25): the
    profile path was hard-coded to the dev-VM home layout, so
    finish_live_run died with FileNotFoundError on Maintainer' PC
    (package layout: phase1/ + phase2/ siblings, no files/, no
    ~/workspace) and the fetched waveform was lost. These tests
    simulate the PC package layout in a subprocess with an empty
    HOME — the test that would have caught the bug. Since stage
    1.1 the shipped phase1 payload is the engine + registry
    loader + registry JSON; at stage 1.2 the legacy YAML/template
    retired entirely (not staged, not loadable); at stage 1.4
    platform_core.py joined the shipped phase1 payload; at
    stage 1.5 twowire_structure.py (two-wire structure layer)
    joined it likewise; at stage 1.6 i2c_extractors.py (the
    I2C protocol pack's 13-item extraction) joined it too; at
    stage 1.7 i2c_synth.py (synthetic generator) and
    i2c_fake_content.py (FakeSession scripted content) joined
    it likewise; at stage 1.8 twowire_packetizer.py +
    twowire_traceability.py (shared skeletons), i2c_annotation.py
    (pack annotation hook + traceability policy) and i2c_pack.py
    (pack interface dispatch) joined it too -- the probe drives
    synth + FakeSession + packetizer/traceability through the
    pack, so a missing pack file fails here, not on Maintainer' PC."""

    _SCRIPT = r'''
import os, sys
root = sys.argv[1]
sys.path.insert(0, os.path.join(root, "phase2"))
sys.path.insert(0, os.path.join(root, "phase1"))
import i2c_phase1 as p1
print("REGISTRY_PATH=" + p1.REGISTRY_PATH)
from capability import CapabilityProfile
from acquisition import Stage1Flow
from fake_session import FakeSession
from run_live import finish_live_run
base = {"tLOW": 2500, "tHIGH": 2500, "tr": 100, "tf": 100,
        "tHD_STA": 1000, "tSU_STA": 1000, "tHD_DAT": 500,
        "tSU_STO": 1000, "tBUF": 2000, "Vlow": 0.2, "Vhigh": 4.9,
        "bytes": [0xA0, 0x17, 0xA1, 0x3E]}
t, scl, sda, _ = p1.synth_waveform(base, vdd=5.0)
fake = FakeSession(t, scl, sda)
flow = Stage1Flow(fake, CapabilityProfile(), trigger="bus",
                  record_length=len(t), timebase_s_per_div=40e-6)
try:
    t_live, ch_live = flow.run()
finally:
    flow.step13_disconnect()
outdir = os.path.join(root, "phase2", "output")
try:
    res = finish_live_run(flow, t_live, ch_live, 5.0, "Fm", outdir,
                          source_label="TEST (package layout)",
                          cap=CapabilityProfile(), stem="live_S1_pkg")
except FileNotFoundError as e:
    print("FINISH_FAILED")
    print(str(e))
    sys.exit(3)
for key in ("csv", "json", "waveform"):
    print(key.upper() + "=" + res[key])
print("SUMMARY=%r" % (res["summary"],))
# Stage 1.8: packetizer/traceability skeletons + pack hook and
# pack-interface dispatch must work in the shipped layout too.
import i2c_pack
pack = i2c_pack.default_pack()
pkts = pack.build_packets(res["detail"])["packets"]
tr = pack.build_traceability(res["results"], res["detail"], pkts)
print("PACKETS=%d TRACE=%d ADDR=%s" % (
    len(pkts), len(tr), pkts[0]["address_7bit"]))
'''

    def _stage_package(self, root):
        """Copy the shipped layout (phase1 data + engine, phase2
        modules) into root — no files/, no output/, no tests/."""
        p1dir = os.path.join(root, "phase1")
        p2dir = os.path.join(root, "phase2")
        os.makedirs(p1dir)
        os.makedirs(p2dir)
        for name in ("i2c_phase1.py", "registry_loader.py",
                     "platform_core.py", "twowire_structure.py",
                     "i2c_extractors.py", "i2c_synth.py",
                     "i2c_fake_content.py",
                     "twowire_packetizer.py",
                     "twowire_traceability.py",
                     "i2c_annotation.py", "i2c_pack.py",
                     # v37.15: html_report imports the stretch
                     # grading enum from phase1.
                     "smbus_stretch.py",
                     "i2c_profile_v2.json"):
            shutil.copy(os.path.join(_GOAL, "phase1", name),
                        os.path.join(p1dir, name))
        for name in os.listdir(_PHASE2):
            if name.endswith(".py"):
                shutil.copy(os.path.join(_PHASE2, name),
                            os.path.join(p2dir, name))
        script = os.path.join(root, "pkg_probe.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(self._SCRIPT)
        return script

    def _run_probe(self, root, script):
        env = dict(os.environ)
        env["HOME"] = os.path.join(root, "home")  # empty: no ~/workspace
        os.makedirs(env["HOME"], exist_ok=True)
        env.pop("PYTHONPATH", None)
        return subprocess.run(
            [sys.executable, "-X", "utf8", script, root],
            cwd=os.path.join(root, "phase2"), env=env,
            capture_output=True, text=True, timeout=300)

    def test_package_layout_finish_live_run(self):
        """PC layout (no files/, empty HOME): registry resolves
        inside phase1/, finish_live_run produces all three files
        (without the legacy YAML/template present at all)."""
        with tempfile.TemporaryDirectory() as root:
            script = self._stage_package(root)
            proc = self._run_probe(root, script)
            self.assertEqual(proc.returncode, 0,
                             proc.stdout + proc.stderr)
            self.assertIn(
                "REGISTRY_PATH=" + os.path.join(
                    root, "phase1", "i2c_profile_v2.json"),
                proc.stdout)
            for suffix in ("_result.csv", "_measurements.json",
                           "_waveform.csv"):
                path = os.path.join(root, "phase2", "output",
                                    "live_S1_pkg" + suffix)
                self.assertTrue(os.path.isfile(path), path)
            self.assertIn("SUMMARY=(13, 0, 0)", proc.stdout)
            self.assertRegex(proc.stdout,
                             r"PACKETS=\d+ TRACE=13 ADDR=80")

    def test_waveform_saved_before_registry_failure(self):
        """Waveform-first (v14): even if the registry JSON is
        missing, the fetched waveform CSV is already on disk and
        the error lists every searched path."""
        with tempfile.TemporaryDirectory() as root:
            script = self._stage_package(root)
            os.remove(os.path.join(root, "phase1",
                                   "i2c_profile_v2.json"))
            proc = self._run_probe(root, script)
            self.assertEqual(proc.returncode, 3,
                             proc.stdout + proc.stderr)
            self.assertIn("FINISH_FAILED", proc.stdout)
            self.assertIn("searched:", proc.stdout)
            waveform = os.path.join(root, "phase2", "output",
                                    "live_S1_pkg_waveform.csv")
            self.assertTrue(os.path.isfile(waveform))
            self.assertGreater(os.path.getsize(waveform), 0)

    def test_legacy_profile_template_retired(self):
        """Stage 1.2: profile YAML + template CSV retired — no
        shipped or canonical copies, no path constants, and the
        legacy load path errors instead of falling back.
        Equivalence evidence: files/platform-stage1-2-registry-
        convergence-2026-12-18.md."""
        for name in ("phase1-profile-draft.yaml",
                     "phase1-result-table-template.csv"):
            self.assertFalse(os.path.isfile(
                os.path.join(_GOAL, "phase1", name)), name)
            self.assertFalse(os.path.isfile(
                os.path.join(FILES, name)), name)
        self.assertFalse(hasattr(p1, "PROFILE_PATH"))
        self.assertFalse(hasattr(p1, "TEMPLATE_PATH"))
        with self.assertRaises(ValueError):
            p1.load_profile("phase1-profile-draft.yaml", 5.0, "Fm")

    def test_registry_candidates_order(self):
        """Resolution order: phase1/ (package) -> ../files (VM
        goal) -> legacy dev-VM home path."""
        cands = p1.data_file_candidates("i2c_profile_v2.json")
        self.assertEqual(len(cands), 3)
        self.assertEqual(os.path.dirname(cands[0]),
                         os.path.join(_GOAL, "phase1"))
        self.assertEqual(cands[1], os.path.join(
            _GOAL, "files", "i2c_profile_v2.json"))
        self.assertIn("workspace/goals", cands[2].replace(os.sep, "/"))
        self.assertEqual(p1.REGISTRY_PATH, cands[0])


class TestSyntheticRegression(unittest.TestCase):
    def test_synth_self_check(self):
        """Phase 1 synthetic self-check: all-pass 13 Pass;
        fail case 10 Pass / 3 Fail. Was 9/4 until v37.9: the
        4th Fail was tHD;STA at exactly 0.600 us failing on
        float round-off (Maintainer 2026-12-10 boundary case);
        the v37.9 relative boundary tolerance (Maintainer
        2026-12-30, Claude P0) correctly passes it."""
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        base = {"tLOW": 2500, "tHIGH": 2500, "tr": 100, "tf": 100,
                "tHD_STA": 1000, "tSU_STA": 1000, "tHD_DAT": 500,
                "tSU_STO": 1000, "tBUF": 2000, "Vlow": 0.2, "Vhigh": 4.9,
                "bytes": [0xA0, 0x17, 0xA1, 0x3E]}
        t, scl, sda, _ = p1.synth_waveform(dict(base), vdd=5.0)
        res, _ = p1.measure(t, scl, sda, 5.0, items)
        self.assertEqual(summarize(res), (13, 0, 0))
        over = dict(base, tr=10, tf=400, tLOW=1000)
        t, scl, sda, _ = p1.synth_waveform(over, vdd=5.0)
        res, _ = p1.measure(t, scl, sda, 5.0, items)
        self.assertEqual(summarize(res), (10, 3, 0))


class TestFineSamplingSlowRise(unittest.TestCase):
    """Regression for the dt-dependent _cross window bug found by
    Verifier on the first live capture (2026-12-11): at dt=0.64 ns the
    old fixed 300-sample backward window spanned only 192 ns, less
    than the DUT's 210-284 ns rise times, so every rising edge lost
    its @30% crossing and five items went n/a. The search lower
    bound is now the previous detected edge, with no sample-count
    or time-window constant."""

    def _params(self):
        return {"tLOW": 2500, "tHIGH": 2500, "tr": 250, "tf": 100,
                "tHD_STA": 1000, "tSU_STA": 1000, "tHD_DAT": 500,
                "tSU_STO": 1000, "tBUF": 2000, "Vlow": 0.2,
                "Vhigh": 4.9, "bytes": [0xA0, 0x17, 0xA1, 0x3E]}

    def test_fine_dt_slow_rise_classification_and_items(self):
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        t, scl, sda, _ = p1.synth_waveform(
            self._params(), vdd=5.0, dt=0.64e-9)
        for waveform in (scl, sda):
            edges = p1.ChannelEdges(
                t, waveform, (0.3 * 5.0, 0.7 * 5.0, 0.5 * 5.0)).edges
            rises = [e for e in edges if e["dir"] > 0]
            self.assertTrue(rises)
            self.assertTrue(all(e["t_lo"] is not None for e in rises))
        res, detail = p1.measure(t, scl, sda, 5.0, items)
        self.assertEqual(detail["scl_rise_counts"],
                         {"bit_clock": 46, "stop_setup": 2, "idle": 0})
        for item in ("fSCL", "tLOW", "tSU;DAT", "tr", "tSU;STO"):
            self.assertGreater(res[item]["n"], 0, item)
            self.assertIsNotNone(res[item]["value"], item)
        self.assertAlmostEqual(res["tr"]["value"], 250.0, places=6)

    def test_dt_scaling_invariance(self):
        """The same slow-rise waveform sampled at fine, live, and
        coarse intervals must give the same classification and item
        values; sampling density must not change the measurement."""
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        outcomes = []
        for dt in (0.32e-9, 0.64e-9, 3.2e-9):
            t, scl, sda, _ = p1.synth_waveform(
                self._params(), vdd=5.0, dt=dt)
            res, detail = p1.measure(t, scl, sda, 5.0, items)
            outcomes.append((detail["scl_rise_counts"], {
                item: (res[item]["value"], res[item]["n"],
                       res[item]["pass"])
                for item in p1.TABLE11_ORDER
            }))
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[1], outcomes[2])

    def test_live_capture_acceptance_if_present(self):
        """Verifier's acceptance values on the saved first-live waveform.
        The 29 MB capture is a development fixture, not shipped in
        the package, so skip when it is absent."""
        path = os.path.join(
            FILES, "live_S1_20261211_162909",
            "live_S1_20261211_162909_waveform.csv")
        if not os.path.exists(path):
            self.skipTest("live acceptance waveform not present")
        t, ch = p1.load_tek_merged(path)
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        res, detail = p1.measure(t, ch[1], ch[2], 5.0, items)
        # 13 core items: 10 Pass + tf/tVD;DAT Fail + tBUF n/a.
        self.assertEqual(summarize(res), (10, 2, 1))
        self.assertEqual(detail["scl_rise_counts"],
                         {"bit_clock": 37, "stop_setup": 1, "idle": 0})
        expected = {
            "fSCL": (207.331, 33), "tLOW": (2.394, 38),
            "tSU;DAT": (1232.1, 21), "tr": (284.4, 50),
            "tSU;STO": (2.503, 1), "tVD;DAT": (2.075, 15),
        }
        for item, (value, n) in expected.items():
            self.assertAlmostEqual(res[item]["value"], value,
                                   delta=0.001 if value < 10 else 0.05,
                                   msg=item)
            self.assertEqual(res[item]["n"], n, item)
        self.assertEqual(res["fSCL"]["n_full_pool"], 35)
        self.assertEqual(res["fSCL"]["excluded_count"], 2)
        self.assertAlmostEqual(res["tr"]["margin"], 15.6, delta=0.05)


class TestTvdAckNackExclusion(unittest.TestCase):
    """tVD;ACK ACK-only report pool (Maintainer 2026-12-11 11:23): NACK
    instances are excluded — a NACK slot has no acknowledgement
    signal to measure. Mirrors the fSCL stretching-exclusion
    precedent: excluded instances stay in the JSON with flags, and
    the exclusion count is reported. F-1 (Verifier 2026-12-11): tVD
    instances take the WORST valid point in the window, not the
    first transition (handover windows hold a release transient
    first and the real signal second)."""

    def _measure_file(self, path):
        if not os.path.isfile(path):
            self.skipTest("fixture not shipped: %s" % path)
        t, ch = p1.load_tek_merged(path)
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        results, _detail = p1.measure(t, ch[1], ch[2], 5.0, items)
        return results

    def _synth_base(self):
        return {"tLOW": 2500, "tHIGH": 2500, "tr": 100, "tf": 100,
                "tHD_STA": 1000, "tSU_STA": 1000, "tHD_DAT": 500,
                "tSU_STO": 1000, "tBUF": 2000, "Vlow": 0.2, "Vhigh": 4.9,
                "bytes": [0xA0, 0x17, 0xA1, 0x3E]}

    def test_tek000_ack_only_worst(self):
        """Tek000: old worst 1.584 us was a NACK instance (packet
        0x79) — excluded; new worst is an ACK instance, Pass."""
        r = self._measure_file(TEK000)["tVD;ACK"]
        self.assertAlmostEqual(r["value"], 0.118, places=3)
        self.assertAlmostEqual(r["margin"], 0.782, places=3)
        self.assertTrue(r["pass"])
        self.assertEqual(r["n"], 2)
        self.assertEqual(r["n_full_pool"], 6)
        self.assertEqual(r["excluded_count"], 4)
        self.assertEqual((r["worst"] or {}).get("ack"), "ACK")
        nack = [d for d in r["instance_detail"]
                if d.get("ack") == "NACK"]
        self.assertEqual(len(nack), 4)
        self.assertTrue(all(d.get("excluded_from_tvdack_report") is True
                            for d in nack))
        self.assertEqual(len(r["excluded_instances"]), 4)
        self.assertTrue(all(d.get("ack") == "ACK"
                            for d in r["instance_detail"]
                            if d.get("excluded_from_tvdack_report")
                            is not True))

    def test_i2c_all_ack_only_worst(self):
        """i2c_ALL: old worst 0.437 us was NACK; new worst 0.118 us
        ACK (still Pass, value changed)."""
        r = self._measure_file(I2C_ALL)["tVD;ACK"]
        self.assertAlmostEqual(r["value"], 0.118, places=3)
        self.assertAlmostEqual(r["margin"], 0.782, places=3)
        self.assertTrue(r["pass"])
        self.assertEqual(r["n"], 2)
        self.assertEqual(r["n_full_pool"], 3)
        self.assertEqual(r["excluded_count"], 1)

    def test_tek001_ack_only_worst(self):
        """Tek001: old worst 1.614 us (NACK, 272 over max) excluded;
        ACK-only worst is 1.262 us, Fail — NOT the 0.498 us first-
        transition value. F-1 (Verifier 2026-12-11): 315/524 ACK windows
        are handover windows (release rising, then ACK pull-down
        falling); the value is the worst valid point in the window.
        460 NACK instances excluded."""
        r = self._measure_file(
            os.path.join(FILES, "example_waveforms",
                         "Tek001_ALL.csv"))["tVD;ACK"]
        self.assertAlmostEqual(r["value"], 1.262, places=3)
        self.assertAlmostEqual(r["margin"], -0.362, places=3)
        self.assertFalse(r["pass"])
        self.assertEqual(r["n"], 524)
        self.assertEqual(r["n_full_pool"], 984)
        self.assertEqual(r["excluded_count"], 460)
        self.assertEqual((r["worst"] or {}).get("ack"), "ACK")
        ack = [d for d in r["instance_detail"]
               if d.get("ack") == "ACK"]
        dbl = [d for d in ack if d.get("n_edges") == 2]
        self.assertEqual(len(dbl), 315)
        self.assertTrue(all(d.get("dirs") == "+-" for d in dbl))
        self.assertTrue(all(0.9 < d["value"] < 1.27 for d in dbl))
        worst = [d for d in ack
                 if abs(d["value"] - r["value"]) < 1e-9][0]
        self.assertEqual(worst["n_edges"], 2)
        self.assertEqual(worst["dirs"], "+-")
        self.assertAlmostEqual(worst["first_value"], 0.4359, places=3)
        self.assertAlmostEqual(worst["t0_us"], -59321.75, places=1)

    def test_tvd_dat_handover_worst_valid_point(self):
        """tVD;DAT has the same F-1 handover-window issue (first bit
        after ACK: ACK release rising, then data drive falling).
        i2c_ALL worst 1.6132 -> 2.0755 us (still Fail); Tek001 /
        Tek000 worst unchanged; tHD;DAT is unaffected (first
        transition is correct for hold time, Verifier section 4.6)."""
        r = self._measure_file(I2C_ALL)["tVD;DAT"]
        self.assertAlmostEqual(r["value"], 2.0755, places=3)
        self.assertAlmostEqual(r["margin"], -1.1755, places=3)
        self.assertFalse(r["pass"])
        worst = [d for d in r["instance_detail"]
                 if abs(d["value"] - r["value"]) < 1e-9][0]
        self.assertEqual(worst["n_edges"], 2)
        self.assertEqual(worst["dirs"], "+-")
        self.assertAlmostEqual(worst["first_value"], 0.4689, places=3)
        r = self._measure_file(
            os.path.join(FILES, "example_waveforms",
                         "Tek001_ALL.csv"))["tVD;DAT"]
        self.assertAlmostEqual(r["value"], 3.5531, places=3)
        self.assertAlmostEqual(r["margin"], -2.6531, places=3)
        self.assertFalse(r["pass"])
        r = self._measure_file(TEK000)["tVD;DAT"]
        self.assertAlmostEqual(r["value"], 2.1250, places=3)
        self.assertAlmostEqual(r["margin"], -1.2250, places=3)
        self.assertFalse(r["pass"])

    def test_synth_all_ack_unchanged(self):
        """Synthetic cases are all-ACK: values unchanged, nothing
        excluded (0.500 us, n=2, excluded 0)."""
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        for over in ({}, {"tr": 10, "tf": 400, "tLOW": 1000}):
            p = self._synth_base()
            p.update(over)
            t, scl, sda, _ = p1.synth_waveform(p, vdd=5.0)
            res, _ = p1.measure(t, scl, sda, 5.0, items)
            r = res["tVD;ACK"]
            self.assertAlmostEqual(r["value"], 0.500, places=3)
            self.assertTrue(r["pass"])
            self.assertEqual(r["n"], 2)
            self.assertEqual(r["excluded_count"], 0)

    def test_mixed_nack_excluded_only(self):
        """One NACK byte in the synth: only that instance is
        excluded; the ACK pool still reports 0.500 us."""
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        p = self._synth_base()
        p["acks"] = [1, 0, 0, 0, 0]
        t, scl, sda, _ = p1.synth_waveform(p, vdd=5.0)
        res, _ = p1.measure(t, scl, sda, 5.0, items)
        r = res["tVD;ACK"]
        self.assertAlmostEqual(r["value"], 0.500, places=3)
        self.assertTrue(r["pass"])
        self.assertEqual(r["n"], 2)
        self.assertEqual(r["excluded_count"], 1)
        self.assertEqual(r["n_full_pool"], 3)

    def test_all_nack_capture_is_na(self):
        """All-NACK synthetic capture: no ACK instance -> n/a with a
        reason, never a forced value; NACK instances retained."""
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        p = self._synth_base()
        p["acks"] = [1, 1, 1, 1, 1]
        t, scl, sda, _ = p1.synth_waveform(p, vdd=5.0)
        res, _ = p1.measure(t, scl, sda, 5.0, items)
        r = res["tVD;ACK"]
        self.assertIsNone(r["value"])
        self.assertIsNone(r["pass"])
        self.assertEqual(r["n"], 0)
        self.assertEqual(r["excluded_count"], r["n_full_pool"])
        self.assertGreater(r["excluded_count"], 0)
        self.assertIn("無 ACK 實例", r["status_reason"])


class TestStatisticsD1(unittest.TestCase):
    def test_aggregate_rules(self):
        # n/a is excluded from mean/std, never treated as 0.
        caps = [
            {"name": "c1", "dt_ns": 3.2,
             "results": {"tLOW": {"value": 2.0, "pass": True},
                         "tBUF": {"value": None, "pass": None}}},
            {"name": "c2", "dt_ns": 3.2,
             "results": {"tLOW": {"value": 4.0, "pass": True},
                         "tBUF": {"value": 300.0, "pass": True}}},
        ]
        stats = p2stats.aggregate(caps)
        self.assertEqual(stats["tLOW"]["mean"], 3.0)
        self.assertEqual(stats["tLOW"]["n"], 2)
        # Sample std (ddof=1, Verifier F1): values 2.0/4.0 -> std = sqrt(2).
        # The old population std (1.0) was wrong; the test used to
        # encode that error and could not catch it.
        self.assertAlmostEqual(stats["tLOW"]["std"], 2.0 ** 0.5)
        self.assertEqual(stats["tBUF"]["n"], 1)
        self.assertEqual(stats["tBUF"]["n_na"], 1)
        self.assertEqual(stats["tBUF"]["mean"], 300.0)
        # n=1: std must be None (TC-STA-04), never 0.0.
        self.assertIsNone(stats["tBUF"]["std"])

    def test_aggregate_golden_jsons(self):
        """Aggregator on the real three captures (golden JSONs)."""
        caps = []
        for name, _, _ in CAPTURES:
            if name == "i2c_ALL":
                path = os.path.join(_GOAL, "phase1", "output",
                                    "real_measurements.json")
            else:
                path = os.path.join(_GOAL, "phase1", "output",
                                    name.lower(),
                                    "%s_measurements.json" % name.lower())
            with open(path) as f:
                data = json.load(f)
            caps.append({"name": name, "dt_ns": 3.2,
                         "results": data["results"]})
        stats = p2stats.aggregate(caps)
        # fSCL worst values across captures: all ~207 kHz.
        self.assertAlmostEqual(stats["fSCL"]["mean"], 207.3, delta=0.5)
        self.assertEqual(stats["fSCL"]["n"], 3)
        # tf fails in all three captures.
        self.assertEqual(stats["tf"]["n_fail"], 3)
        # tBUF: n/a in i2c_ALL only.
        self.assertEqual(stats["tBUF"]["n"], 2)
        self.assertEqual(stats["tBUF"]["n_na"], 1)


class TestEventTableG6(unittest.TestCase):
    def _synthetic_event_csv(self, path, corrupt=False):
        t, ch = p1.load_tek_merged(I2C_ALL)
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        _, detail = p1.measure(t, ch[1], ch[2], 5.0, items)
        rows = []
        for i, (byte, ack) in enumerate(p1.decode_bytes(detail)):
            if corrupt and i == 1:
                byte = (byte + 1) & 0xFF
            rows.append({"Time": "%.3f" % (i * 5.0),
                         "Address": "0x50" if i == 0 else "",
                         "Data": "%02X" % byte,
                         "ACK": "ACK" if ack == 0 else "NACK",
                         "Type": "DATA"})
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        return detail

    def test_discover_and_parse(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "evt.csv")
            detail = self._synthetic_event_csv(csv_path)
            schema = event_table.discover_schema(csv_path)
            self.assertEqual(schema["unresolved"], [])
            events = event_table.parse_event_table(
                csv_path, schema["mapping"])
            self.assertEqual(len(events), 4)
            report = event_table.cross_check(events, detail)
            self.assertTrue(report["bytes_match"])

    def test_mismatch_reported_not_silent(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = os.path.join(tmp, "evt.csv")
            detail = self._synthetic_event_csv(csv_path, corrupt=True)
            schema = event_table.discover_schema(csv_path)
            events = event_table.parse_event_table(
                csv_path, schema["mapping"])
            report = event_table.cross_check(events, detail)
            self.assertFalse(report["bytes_match"])
            self.assertTrue(report["mismatches"])


class TestWfmIsfD4(unittest.TestCase):
    def _write_synthetic_isf(self, path, n=5000):
        t, ch = p1.load_tek_merged(I2C_ALL)
        v = ch[1][:n]
        dt = float(np.median(np.diff(t)))
        ymult = 10.0 / 65536.0
        codes = np.round(v / ymult).astype("<i2")
        header = (
            'BYT_NR 2; BIT_NR 16; ENCDG BIN; BN_FMT RI; BYT_OR LSB; '
            'WFID "Ch1"; NR_PT %d; PT_FMT Y; XUNIT "s"; XINCR %r; '
            'XZERO %r; PT_OFF 0; YUNIT "V"; YMULT %r; YOFF 0; YZERO 0.0; '
            % (n, dt, float(t[0]), ymult))
        block = b":CURVE #" + b"5" + b"%05d" % len(codes.tobytes())
        with open(path, "wb") as f:
            f.write(header.encode("ascii"))
            f.write(block)
            f.write(codes.tobytes())
        return t[:n], v

    def test_isf_roundtrip(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ch1.isf")
            t_exp, v_exp = self._write_synthetic_isf(path)
            self.assertEqual(detect_format(path), "isf")
            t_out, v_out = read_isf(path)
            np.testing.assert_allclose(t_out, t_exp, rtol=0, atol=1e-12)
            np.testing.assert_allclose(v_out, v_exp,
                                       atol=10.0 / 65536 + 1e-9)

    def test_wfm_refused_without_sample(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.wfm")
            # Real .wfm layout: 2-byte endian marker, then the
            # 8-byte ":WFM#001" version string at offset 2.
            with open(path, "wb") as f:
                f.write(b"\x0f\x0f:WFM#001" + b"\x00" * 100)
            self.assertEqual(detect_format(path), "wfm")
            with self.assertRaises(UnsupportedFormatError):
                read_wfm(path)


class TestI2cTriggerBinaryFormat(unittest.TestCase):
    """Binary address/data formatting for the Bus trigger
    (run-report §22): the scope wants 7-bit/8-bit binary strings,
    X = don't-care (manual pp.1638/1640; Maintainer' record
    scope_operation.txt 2026-12-11: "1010000" / "00010111").
    The old hex strings ("50"/"17") were parsed per character as
    binary ('5' invalid -> X, '0' -> 0) and produced the nearly
    wildcard readbacks "XXXXXX0" / "XXXXXX1X" on the v10 probe run.
    Direction defaults to NOCARE (Maintainer' manual setup and the flow
    default; the v10 probe wrote WRITE)."""
    def test_default_address_data_binary(self):
        cmds = cmd_setup_i2c_trigger(address7=0x50, data=[0x17])
        self.assertIn('TRIGger:A:BUS:B1:I2C:ADDRess:VALue "1010000"',
                      cmds)
        self.assertIn('TRIGger:A:BUS:B1:I2C:DATa:VALue "00010111"',
                      cmds)
        self.assertIn("TRIGger:A:BUS:B1:I2C:DATa:DIRection NOCARE",
                      cmds)
        self.assertIn("TRIGger:A:BUS:B1:I2C:CONDition ADDRANDDATA",
                      cmds)

    def test_address_only_and_data_only(self):
        # Address only (data=None) -> address condition, no data
        # value written.
        cmds = cmd_setup_i2c_trigger(address7=0x50, data=None)
        self.assertTrue(any("ADDRess:VALue" in c for c in cmds))
        self.assertFalse(any("DATa:VALue" in c for c in cmds))
        self.assertIn("TRIGger:A:BUS:B1:I2C:CONDition ADDRess",
                      cmds)
        # Data only -> data condition, no address value written.
        cmds = cmd_setup_i2c_trigger(address7=None, data=[0x17])
        self.assertFalse(any("ADDRess:VALue" in c for c in cmds))
        self.assertTrue(any("DATa:VALue" in c for c in cmds))
        self.assertIn("TRIGger:A:BUS:B1:I2C:CONDition DATa", cmds)
        # Neither -> ValueError: the caller must use the START/EDGE
        # fallback instead (GUI: both fields blank -> START).
        with self.assertRaises(ValueError):
            cmd_setup_i2c_trigger(address7=None, data=None)

    def test_multi_byte_data(self):
        # Multi-byte data is ONE concatenated binary string
        # (8 bits per byte), with SIZe = byte count — no VALue2.
        cmds = cmd_setup_i2c_trigger(address7=0x50, data=[0x17, 0xA1])
        self.assertIn('TRIGger:A:BUS:B1:I2C:DATa:VALue '
                      '"0001011110100001"', cmds)
        self.assertIn("TRIGger:A:BUS:B1:I2C:DATa:SIZe 2", cmds)

    def test_out_of_range_raises(self):
        with self.assertRaises(ValueError):
            cmd_setup_i2c_trigger(address7=0x80, data=[0x17])
        with self.assertRaises(ValueError):
            cmd_setup_i2c_trigger(address7=0x50, data=[0x100])

    def test_direction_nocare_default(self):
        # Flow defaults.
        t, ch = p1.load_tek_merged(I2C_ALL)
        flow = Stage1Flow(FakeSession(t, ch[1], ch[2]),
                          CapabilityProfile())
        self.assertEqual(flow.bus_direction, "NOCARE")
        # W0' trial writes NOCARE by default.
        fake = FakeSession(t, ch[1], ch[2])
        from trigger import verify_bus_trigger_functional
        verify_bus_trigger_functional(fake, CapabilityProfile())
        written = [c for _d, c in fake.log]
        self.assertTrue(any("DATa:DIRection NOCARE" in c
                            for c in written))
        self.assertFalse(any("DATa:DIRection WRITE" in c
                             for c in written))

    def test_scope_binstr_models_v10_probe_readbacks(self):
        """scope_binstr: what the scope stores when a hex string is
        written as if it were binary — reproduces the v10 probe
        readbacks "XXXXXX0" (from "50") and "XXXXXX1X" (from "17"),
        and leaves correct binary strings untouched."""
        self.assertEqual(scope_binstr("50", 7), "XXXXXX0")
        self.assertEqual(scope_binstr("17", 8), "XXXXXX1X")
        self.assertEqual(scope_binstr("1010000", 7), "1010000")
        self.assertEqual(scope_binstr("00010111", 8), "00010111")
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2])
        fake.write('TRIGger:A:BUS:B1:I2C:ADDRess:VALue "50"')
        self.assertEqual(
            fake.query("TRIGger:A:BUS:B1:I2C:ADDRess:VALue?"),
            "XXXXXX0")
        fake.write('TRIGger:A:BUS:B1:I2C:DATa:VALue "17"')
        self.assertEqual(
            fake.query("TRIGger:A:BUS:B1:I2C:DATa:VALue?"),
            "XXXXXX1X")


class TestTriggerProbeSmoke(unittest.TestCase):
    """Offline smoke test for test_trigger_probe.py (run-report
    §22): runs the whole probe against FakeSession through a stub
    pyvisa module — no instrument, no PyVISA. Proves the probe
    script itself runs end to end and its verdicts follow the
    trigger state the fake reports."""
    def _run_probe(self, trigger_state, budget_s="2"):
        sys.path.insert(0, os.path.join(_PHASE2, "tools"))
        import test_trigger_probe as probe
        t, ch = p1.load_tek_merged(I2C_ALL)
        fake = FakeSession(t, ch[1], ch[2],
                           trigger_state=trigger_state)
        stub = types.ModuleType("pyvisa")

        class _StubRM:
            def __init__(self, f):
                self._fake = f

            def open_resource(self, resource):
                return self._fake

        stub.ResourceManager = lambda *a, **k: _StubRM(fake)
        old_argv = sys.argv
        old_pyvisa = sys.modules.get("pyvisa")
        sys.modules["pyvisa"] = stub
        sys.argv = ["test_trigger_probe.py", "FAKE::INSTR",
                    budget_s, "3"]
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                probe.main()
        finally:
            sys.argv = old_argv
            if old_pyvisa is None:
                sys.modules.pop("pyvisa", None)
            else:
                sys.modules["pyvisa"] = old_pyvisa
        return buf.getvalue(), fake

    def test_trigger_state_triggers(self):
        out, _ = self._run_probe("TRIGGER")
        # The fake models the real Autoset flip (BUS -> EDGE), so
        # the probe must report it and restore the trigger in
        # phase 3 before arming — exactly the v10 failure mode.
        self.assertIn("Bus trigger NOT preserved", out)
        self.assertIn("phase 3 verdict: Bus trigger restored", out)
        self.assertIn("RESULT: trigger probe: 3 trigger(s)", out)

    def test_save_state_counts_as_acquired(self):
        out, _ = self._run_probe("SAVE")
        self.assertIn("RESULT: trigger probe: 3 trigger(s)", out)
        self.assertIn("acquired", out)

    def test_ready_state_no_trigger(self):
        out, _ = self._run_probe("READY", budget_s="1")
        self.assertIn("RESULT: trigger probe: NO trigger in 1 s", out)

    def test_addnew_written_once(self):
        # v11 probe wrote BUS:ADDNew "B1" twice (its own write +
        # cmd_setup_i2c_decode's); the second failed 100 ESR=32
        # live (run-report §23). The flow writes it exactly once
        # — so must the probe.
        _, fake = self._run_probe("TRIGGER")
        addnew = [c for d, c in fake.log
                  if d == ">" and c == 'BUS:ADDNew "B1"']
        self.assertEqual(len(addnew), 1)


class TestFragmentBitPhase(unittest.TestCase):
    """F-1 regression (Verifier Stage 2 2026-12-11; Maintainer 17:34):
    bit_count reset only at Sr, so a capture starting
    mid-transaction carried a wrong ACK phase across STOP->START
    (172756: is_ack off by 2 bits, decode garbled, DAT/ACK pools
    swapped). Now bit_count resets at START and STOP, and
    fragment bits (before the first START) are excluded from both
    tVD report pools with flags/counts."""

    def _params(self):
        return {"tLOW": 2500, "tHIGH": 2500, "tr": 100, "tf": 100,
                "tHD_STA": 1000, "tSU_STA": 1000, "tHD_DAT": 500,
                "tSU_STO": 1000, "tBUF": 2000, "Vlow": 0.2,
                "Vhigh": 4.9, "bytes": [0xA0, 0x17, 0xA1, 0x3E]}

    def _mid_txn_capture(self):
        """Synthetic capture beginning mid-transaction: tail of
        one transaction (cropped inside the first bytes, before
        Sr), idle, then a full transaction."""
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        t1, scl1, sda1, _ = p1.synth_waveform(self._params(),
                                              vdd=5.0)
        _res, det1 = p1.measure(t1, scl1, sda1, 5.0, items)
        start_us = det1["starts_us"][0]
        # Crop ~2.5 bit periods after START: fragment bits with a
        # phase offset that is not a multiple of 9.
        crop = t1 >= (start_us + 12.0) * 1e-6
        t2, scl2, sda2, _ = p1.synth_waveform(self._params(),
                                              vdd=5.0)
        offset = t1[crop][-1] - t1[crop][0] + 20e-6
        t = np.concatenate([t1[crop] - t1[crop][0], t2 + offset])
        scl = np.concatenate([scl1[crop], scl2])
        sda = np.concatenate([sda1[crop], sda2])
        return items, t, scl, sda

    def test_mid_transaction_start_phase_and_decode(self):
        items, t, scl, sda = self._mid_txn_capture()
        res, detail = p1.measure(t, scl, sda, 5.0, items)
        self.assertGreater(detail["fragment_bits"], 0)
        # Fragment skipped; Sr tail + full transaction decode
        # cleanly (pre-fix this was garbled). synth_waveform also
        # emits a trailing A0 byte after STOP (tBUF fixture).
        self.assertEqual(
            p1.decode_bytes(detail),
            [(0xA1, 0), (0x3E, 0), (0xA0, 0), (0xA0, 0),
             (0x17, 0), (0xA1, 0), (0x3E, 0), (0xA0, 0)])
        # is_ack flags aligned after the first START: every 9th.
        first_start = detail["starts_us"][0]
        aligned = [b for b in detail["decoded_bits"]
                   if b[0] >= first_start]
        flags = [i for i, b in enumerate(aligned) if b[2]]
        self.assertEqual(flags, [8, 17, 26, 35, 44, 53, 62, 71])
        # Fragment tVD instances excluded from both pools, kept
        # flagged in instance_detail; report pools fragment-free.
        for item in ("tVD;DAT", "tVD;ACK"):
            r = res[item]
            self.assertEqual(r["n"] + r["excluded_count"],
                             r["n_full_pool"], item)
            self.assertTrue(all(
                d.get("fragment")
                for d in r["excluded_instances"]
                if "fragment" in d.get("exclusion_reason", "")),
                item)
        self.assertGreater(
            res["tVD;DAT"]["fragment_excluded_count"], 0)
        ack_pool = [d for d in res["tVD;ACK"]["instance_detail"]
                    if not d.get("excluded_from_tvdack_report")]
        self.assertTrue(all(not d.get("fragment")
                            for d in ack_pool))
        self.assertEqual(len(ack_pool), res["tVD;ACK"]["n"])

    def test_no_start_all_fragment_na(self):
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        t, scl, sda, _ = p1.synth_waveform(self._params(), vdd=5.0)
        _res, det = p1.measure(t, scl, sda, 5.0, items)
        # Crop everything from just after START to just before Sr:
        # bits with no START in the capture at all.
        lo = (det["starts_us"][0] + 6.0) * 1e-6
        hi = det["sr_us"][0] * 1e-6
        m = (t >= lo) & (t < hi)
        res, detail = p1.measure(t[m] - t[m][0], scl[m], sda[m],
                                 5.0, items)
        self.assertEqual(detail["starts_us"], [])
        self.assertGreater(detail["fragment_bits"], 0)
        self.assertEqual(p1.decode_bytes(detail), [])
        for item in ("tVD;DAT", "tVD;ACK"):
            self.assertIsNone(res[item]["value"], item)
            self.assertEqual(res[item]["n"], 0, item)
            # Maintainer 2026-12-14 10:42: no START -> tVD not
            # computed, prompt to increase horizontal scale.
            self.assertEqual(res[item]["na_code"], "no_start", item)
            self.assertIn("未包含 START", res[item]["status_reason"])
            self.assertIn("增加水平刻度", res[item]["status_reason"])
            self.assertIn("更完整的波形", res[item]["status_reason"])

    def test_start_at_end_fragment_only_na_prompt(self):
        """START present but at the very end: tVD pools empty
        after fragment exclusion -> n/a + horizontal-scale
        prompt (Maintainer 2026-12-14 10:42 boundary)."""
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        t, scl, sda, _ = p1.synth_waveform(self._params(), vdd=5.0)
        _res, det = p1.measure(t, scl, sda, 5.0, items)
        lo = (det["starts_us"][0] + 6.0) * 1e-6
        hi = (det["starts_us"][1] + 0.5) * 1e-6
        m = (t >= lo) & (t < hi)
        res, detail = p1.measure(t[m] - t[m][0], scl[m], sda[m],
                                 5.0, items)
        self.assertEqual(len(detail["starts_us"]), 1)
        self.assertGreater(detail["fragment_bits"], 0)
        self.assertEqual(res["tVD;DAT"]["na_code"], "fragment_only")
        for item in ("tVD;DAT", "tVD;ACK"):
            self.assertIsNone(res[item]["value"], item)
            self.assertIn("增加水平刻度", res[item]["status_reason"])

    def test_normal_capture_tvd_measured_no_na_code(self):
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        t, scl, sda, _ = p1.synth_waveform(self._params(), vdd=5.0)
        res, _detail = p1.measure(t, scl, sda, 5.0, items)
        for item in ("tVD;DAT", "tVD;ACK"):
            self.assertIsNotNone(res[item]["value"], item)
            self.assertNotIn("na_code", res[item], item)

    def test_live_172756_acceptance_if_present(self):
        """172756 (1 ms window, mid-transaction start): decode no
        longer garbled, pools corrected, judgment unchanged
        11 Pass / 2 Fail / 0 n/a."""
        path = os.path.join(
            FILES, "live_S1_20261211_172756",
            "live_S1_20261211_172756_waveform.csv")
        if not os.path.exists(path):
            self.skipTest("172756 waveform not present")
        t, ch = p1.load_tek_merged(path)
        items = p1.load_profile(p1.REGISTRY_PATH, 5.0, "Fm")
        res, detail = p1.measure(t, ch[1], ch[2], 5.0, items)
        self.assertEqual(summarize(res), (11, 2, 0))
        self.assertGreater(detail["fragment_bits"], 0)
        decoded = [b for b, _a in p1.decode_bytes(detail)]
        # Triggered transaction A0 17 (Sr) A1 3E present in order.
        seq = [0xA0, 0x17, 0xA1, 0x3E]
        self.assertTrue(any(decoded[i:i + 4] == seq
                            for i in range(len(decoded) - 3)),
                        decoded)
        # Fragment ACK (0.130 us, pre-fix worst) excluded; 17's
        # ACK back in the pool: worst now A1/17 ACK ~0.120 us.
        self.assertGreaterEqual(
            res["tVD;ACK"]["fragment_excluded_count"], 1)
        self.assertAlmostEqual(res["tVD;ACK"]["value"], 0.120,
                               delta=0.005)
        self.assertGreaterEqual(
            res["tVD;DAT"]["fragment_excluded_count"], 1)
        self.assertAlmostEqual(res["tVD;DAT"]["value"], 2.125,
                               delta=0.005)
        self.assertAlmostEqual(res["tBUF"]["value"], 260.106,
                               delta=0.01)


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
