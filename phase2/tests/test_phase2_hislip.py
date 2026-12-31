#!/usr/bin/env python3
"""HiSLIP batch tests (Developer, 2026-12-23; Maintainer ruling same day).

MSO2/4B/5B firmware v2.30.14 adds HiSLIP 2.0 (TLS+auth) and
retains HiSLIP 1.0; this batch implements 1.0 plaintext only.
Covered here, all offline with fake ResourceManagers/sessions:
  * discovery lists HiSLIP (hislip0, LAN-HiSLIP) and VXI-11
    (inst0, LAN) side by side; same serial on USB/LAN/
    LAN-HiSLIP keeps three GUI rows, duplicate spellings within
    one method collapse;
  * LAN expansion derives the twin protocol candidate;
  * HiSLIP-first connect with explicit, recorded fallback to
    VXI-11 then USB; an explicit LAN-HiSLIP/USB choice is
    respected exactly (no path switching);
  * backend support facts (NI-VISA >= 5.1 HiSLIP 1.x, no 2.0;
    pyvisa-py built-in, zeroconf discovery-only);
  * A/B timing script: honest table on fake success, explicit
    abort (no invented numbers) when HiSLIP does not answer or
    serials differ;
  * MDO3-style unknown model: discovery rows still list it,
    capability refusal unchanged, no HiSLIP assumed.

Packaging fixes (Verifier Pass with findings, 2026-12-23):
  * H1: A/B horizontal restore writes back the ORIGINAL scale
    + record length (not the samplerate), and a restore the
    error queue rejects surfaces as an explicit warning;
  * M1: CLI --resource (inst0 included) is explicit exactly,
    no HiSLIP-first fallback; GUI LAN row unchanged;
  * M2: A/B identity preflight (*IDN? only, both legs) refuses
    unknown model / serial mismatch before any horizontal
    write or CURVe?;
  * L1: fallback lands in the flow ExecutionLog (+ live_meta),
    which write_live_outputs persists to the measurements
    JSON -- not only in the in-memory session transcript.
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_PHASE2, "tools"))  # v37.7: probes moved
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import discovery  # noqa: E402
import gui_model  # noqa: E402
import hislip_ab_timing  # noqa: E402
from fake_session import FakeResourceManager, fake_open_error  # noqa: E402
from live_session import (ConnectError, connect_with_fallback,  # noqa: E402
                          hislip_backend_support)

IDN24 = "TEKTRONIX,MSO24,C012345,CF:91.1CT FV:2.30.14-release.1"
USB = "USB0::0x0699::0x0527::C012345::INSTR"
USB_BARE = "USB::0x0699::0x0527::C012345::INSTR"
VXI11 = "TCPIP0::10.0.0.24::inst0::INSTR"
HISLIP = "TCPIP0::10.0.0.24::hislip0::INSTR"


def factory_for(behaviours, event_messages=None):
    rms = []

    def factory():
        rm = FakeResourceManager(
            behaviours, event_messages=event_messages)
        rms.append(rm)
        return rm

    return factory, rms


def all_records(rms):
    return [cmd for rm in rms for cmd in rm.record]


class TestProtocolParsing(unittest.TestCase):
    def test_interface_and_protocol(self):
        self.assertEqual(discovery.interface_of(HISLIP),
                         ("LAN-HiSLIP", "INSTR"))
        self.assertEqual(discovery.protocol_of(HISLIP), "HiSLIP")
        self.assertEqual(discovery.interface_of(VXI11),
                         ("LAN", "INSTR"))
        self.assertEqual(discovery.protocol_of(VXI11), "VXI-11")
        self.assertEqual(
            discovery.protocol_of("TCPIP::10.0.0.24::INSTR"),
            "VXI-11")
        self.assertEqual(
            discovery.protocol_of(
                "TCPIP0::10.0.0.24::hislip0,4880::INSTR"),
            "HiSLIP")
        self.assertEqual(
            discovery.protocol_of("TCPIP0::[fe80::1]::hislip0::INSTR"),
            "HiSLIP")
        self.assertEqual(discovery.protocol_of(USB), "USB")
        self.assertEqual(
            discovery.protocol_of("TCPIP0::10.0.0.24::4000::SOCKET"),
            "SOCKET")

    def test_tcpip_resource_forms(self):
        self.assertEqual(discovery.tcpip_resource("10.0.0.24",
                                                  hislip=True),
                         HISLIP)
        self.assertEqual(discovery.host_candidates("10.0.0.24"),
                         [HISLIP, VXI11])
        with self.assertRaises(ValueError):
            discovery.tcpip_resource("10.0.0.24", socket=True,
                                     hislip=True)

    def test_lan_twin(self):
        self.assertEqual(discovery.lan_twin_resource(VXI11), HISLIP)
        self.assertEqual(discovery.lan_twin_resource(HISLIP), VXI11)
        self.assertEqual(
            discovery.lan_twin_resource("TCPIP::10.0.0.24::INSTR"),
            HISLIP)
        self.assertIsNone(discovery.lan_twin_resource(USB))
        self.assertIsNone(discovery.lan_twin_resource(
            "TCPIP0::10.0.0.24::4000::SOCKET"))


class TestDiscoveryThreePaths(unittest.TestCase):
    def test_usb_lan_hislip_three_gui_rows(self):
        behaviours = {USB: IDN24, USB_BARE: IDN24,
                      VXI11: IDN24, HISLIP: IDN24}
        factory, _rms = factory_for(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory)
        gui = discovery.gui_instruments(entries)
        self.assertEqual([e["resource"] for e in gui],
                         [USB, VXI11, HISLIP])
        self.assertEqual([e["interface"] for e in gui],
                         ["USB", "LAN", "LAN-HiSLIP"])
        self.assertEqual([e["protocol"] for e in gui],
                         ["USB", "VXI-11", "HiSLIP"])
        rows = gui_model.instrument_rows(entries)
        self.assertEqual([r["label"] for r in rows],
                         ["MSO24（USB）", "MSO24（LAN）",
                          "MSO24（LAN-HiSLIP）"])
        lines = discovery.format_discovery(entries)
        self.assertIn("LAN-HiSLIP", lines[3])
        self.assertIn("HiSLIP", lines[3])
        self.assertIn("VXI-11", lines[2])

    def test_expansion_derives_twin(self):
        # Enumeration configured only inst0; expansion probes
        # hislip0 too and both list side by side.
        behaviours = {VXI11: IDN24, HISLIP: IDN24}
        factory, _rms = factory_for(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[VXI11],
            expand_lan_protocols=True)
        self.assertEqual([e["resource"] for e in entries],
                         [VXI11, HISLIP])
        self.assertEqual(entries[1]["source"], "derived")
        self.assertTrue(all(e["reachable"] for e in entries))
        self.assertEqual(
            [e["interface"]
             for e in discovery.gui_instruments(entries)],
            ["LAN", "LAN-HiSLIP"])

    def test_expansion_no_duplicate_when_both_enumerated(self):
        behaviours = {VXI11: IDN24, HISLIP: IDN24}
        factory, rms = factory_for(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[HISLIP, VXI11],
            expand_lan_protocols=True)
        self.assertEqual(len(entries), 2)
        opened = [r for rm in rms for r, _i in rm.opened]
        self.assertEqual(sorted(opened), sorted([HISLIP, VXI11]))

    def test_hislip_unreachable_explicit_error_not_in_gui(self):
        # MDO3/old-firmware shape: VXI-11 answers, HiSLIP does
        # not. GUI keeps the LAN row; the probe listing carries
        # the backend/firmware checklist, not a bare timeout.
        behaviours = {
            VXI11: IDN24,
            HISLIP: fake_open_error("VI_ERROR_RSRC_NFOUND")}
        factory, _rms = factory_for(behaviours)
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[VXI11],
            expand_lan_protocols=True)
        gui = discovery.gui_instruments(entries)
        self.assertEqual([e["resource"] for e in gui], [VXI11])
        hislip_entry = entries[1]
        self.assertFalse(hislip_entry["reachable"])
        self.assertIn("VI_ERROR", hislip_entry["error"])
        # v37.6: short error only; the long diagnostic
        # checklist no longer crowds the settings page.
        self.assertLess(len(hislip_entry["error"]), 200)

    def test_unknown_model_still_refused(self):
        from capability import (CapabilityProfile, UnknownModelError,
                                unsupported_model_message)
        mdo = "TEKTRONIX,DPO1,C999999,CF:91.1CT FV:1.0"
        factory, _rms = factory_for({VXI11: mdo})
        entries = discovery.discover_instruments(
            rm_factory=factory, resources=[VXI11])
        self.assertEqual(entries[0]["model"], "DPO1")
        self.assertIn("尚未支援",
                      unsupported_model_message("DPO1"))
        # v32: MDO34 is supported (unverified), not refused.
        self.assertIsNone(unsupported_model_message("MDO34"))
        with self.assertRaises(UnknownModelError):
            CapabilityProfile().identify(mdo)


class FakeConnectSession:
    """Session double for connect_with_fallback: answers *IDN?
    or raises on enter, per resource behaviour."""

    def __init__(self, resource, behaviours, opened):
        self.resource = resource
        self.behaviours = behaviours
        self.opened = opened
        self.log = []
        self.connection_info = None
        self.closed = False

    def __enter__(self):
        self.opened.append(self.resource)
        behaviour = self.behaviours[self.resource]
        if isinstance(behaviour, Exception):
            raise behaviour
        return self

    def query(self, cmd):
        assert cmd == "*IDN?"
        return self.behaviours[self.resource]

    def drain_errors(self):
        return []

    def check_esr(self):
        return 0

    def close(self):
        self.closed = True


def session_factory_for(behaviours, opened):
    return lambda resource: FakeConnectSession(
        resource, behaviours, opened)


class TestConnectCandidates(unittest.TestCase):
    ROWS = [
        {"resource": USB, "serial": "C012345", "interface": "USB"},
        {"resource": VXI11, "serial": "C012345",
         "interface": "LAN"},
        {"resource": HISLIP, "serial": "C012345",
         "interface": "LAN-HiSLIP"},
    ]

    def test_manual_ip_hislip_first(self):
        candidates, explicit = discovery.connect_candidates(
            manual_host="10.0.0.24")
        self.assertEqual(candidates, [HISLIP, VXI11])
        self.assertFalse(explicit)

    def test_lan_row_hislip_first_then_usb(self):
        candidates, explicit = discovery.connect_candidates(
            resource=VXI11, rows=self.ROWS)
        self.assertEqual(candidates, [HISLIP, VXI11, USB])
        self.assertFalse(explicit)

    def test_explicit_interfaces_respected(self):
        for resource in (HISLIP, USB):
            candidates, explicit = discovery.connect_candidates(
                resource=resource, rows=self.ROWS)
            self.assertEqual(candidates, [resource])
            self.assertTrue(explicit)

    def test_cli_resource_inst0_respected_exactly(self):
        # Verifier M1: CLI --resource is an explicit interface,
        # inst0 included -- no HiSLIP-first, no fallback. The
        # GUI LAN-row path (no force_explicit) is unchanged
        # (test_lan_row_hislip_first_then_usb above).
        candidates, explicit = discovery.connect_candidates(
            resource=VXI11, rows=self.ROWS, force_explicit=True)
        self.assertEqual(candidates, [VXI11])
        self.assertTrue(explicit)
        from run_live import cli_connect_candidates
        self.assertEqual(
            cli_connect_candidates(resource=VXI11),
            ([VXI11], True))
        self.assertEqual(
            cli_connect_candidates(resource=HISLIP),
            ([HISLIP], True))
        # v37.6: HiSLIP switch defaults OFF -> VXI-11 only;
        # enabled -> HiSLIP first.
        self.assertEqual(
            cli_connect_candidates(host="10.0.0.24"),
            ([VXI11], False))
        self.assertEqual(
            cli_connect_candidates(host="10.0.0.24",
                                   hislip_enabled=True),
            ([HISLIP, VXI11], False))


class TestConnectFallback(unittest.TestCase):
    def test_hislip_success_no_fallback(self):
        opened = []
        sess, idn, info = connect_with_fallback(
            [HISLIP, VXI11],
            session_factory=session_factory_for(
                {HISLIP: IDN24, VXI11: IDN24}, opened))
        self.assertEqual(opened, [HISLIP])
        self.assertEqual(idn, IDN24)
        self.assertFalse(info["fallback"])
        self.assertIsNone(info["fallback_reason"])
        self.assertEqual(info["protocol"], "HiSLIP")
        self.assertEqual(info["interface"], "LAN-HiSLIP")
        self.assertIs(sess.connection_info, info)

    def test_hislip_fail_fallback_vxi11_recorded(self):
        opened = []
        sess, _idn, info = connect_with_fallback(
            [HISLIP, VXI11, USB],
            session_factory=session_factory_for(
                {HISLIP: RuntimeError("VI_ERROR_TMO"),
                 VXI11: IDN24, USB: IDN24}, opened))
        self.assertEqual(opened, [HISLIP, VXI11])
        self.assertTrue(info["fallback"])
        self.assertEqual(info["actual_resource"], VXI11)
        self.assertEqual(info["protocol"], "VXI-11")
        self.assertIn("HiSLIP", info["fallback_reason"])
        self.assertIn("VI_ERROR_TMO", info["fallback_reason"])
        self.assertIn("fallback VXI-11", info["fallback_reason"])
        self.assertEqual([a["ok"] for a in info["attempts"]],
                         [False, True])
        self.assertTrue(any("FALLBACK" in text
                            for _d, text in sess.log))

    def test_fallback_to_usb(self):
        opened = []
        _sess, _idn, info = connect_with_fallback(
            [HISLIP, VXI11, USB],
            session_factory=session_factory_for(
                {HISLIP: RuntimeError("no hislip"),
                 VXI11: RuntimeError("no vxi11"),
                 USB: IDN24}, opened))
        self.assertEqual(info["actual_resource"], USB)
        self.assertEqual(info["interface"], "USB")
        self.assertTrue(info["fallback"])

    def test_explicit_hislip_no_path_switching(self):
        opened = []
        with self.assertRaises(ConnectError) as ctx:
            connect_with_fallback(
                [HISLIP, VXI11], explicit=True,
                session_factory=session_factory_for(
                    {HISLIP: RuntimeError("VI_ERROR_TMO"),
                     VXI11: IDN24}, opened))
        self.assertEqual(opened, [HISLIP])
        self.assertIn("未自動切換路徑", str(ctx.exception))
        self.assertEqual(len(ctx.exception.attempts), 1)

    def test_all_fail_lists_every_attempt(self):
        opened = []
        with self.assertRaises(ConnectError) as ctx:
            connect_with_fallback(
                [HISLIP, VXI11],
                session_factory=session_factory_for(
                    {HISLIP: RuntimeError("a"),
                     VXI11: RuntimeError("b")}, opened))
        self.assertEqual(len(ctx.exception.attempts), 2)
        self.assertIn("HiSLIP", str(ctx.exception))
        self.assertIn("VXI-11", str(ctx.exception))


class TestBackendSupport(unittest.TestCase):
    def test_pyvisa_py_supported(self):
        support = hislip_backend_support("@py")
        self.assertTrue(support["supported"])
        self.assertIn("zeroconf", support["note"])

    def test_system_backend_depends_on_ni_visa_version(self):
        for backend in (None, "@ivi", "@ni"):
            support = hislip_backend_support(backend)
            self.assertIsNone(support["supported"])
            self.assertIn("NI-VISA 5.1", support["note"])
            self.assertIn("2.0", support["note"])


class TestAbTiming(unittest.TestCase):
    def test_fake_success_table(self):
        behaviours = {HISLIP: IDN24, VXI11: IDN24}
        factory, _rms = factory_for(behaviours)
        result = hislip_ab_timing.run_ab(
            "10.0.0.24", repeats=2, rm_factory=factory)
        self.assertEqual(result["hislip"]["serial"], "C012345")
        self.assertEqual(result["hislip"]["connect"]["n"], 2)
        for window_us, record_length, _scale in \
                hislip_ab_timing.WINDOWS:
            for leg in ("hislip", "vxi11"):
                entry = result[leg]["transfers"][window_us]
                self.assertEqual(entry["points"], record_length)
                self.assertEqual(entry["n"], 2)
        lines = hislip_ab_timing.format_table(result)
        text = "\n".join(lines)
        self.assertIn("HiSLIP", text)
        self.assertIn("VXI-11", text)
        self.assertIn("400 us", text)
        self.assertIn("no speed", text)

    def test_no_hislip_aborts_without_numbers(self):
        behaviours = {
            HISLIP: fake_open_error("VI_ERROR_RSRC_NFOUND"),
            VXI11: IDN24}
        factory, _rms = factory_for(behaviours)
        with self.assertRaises(hislip_ab_timing.TimingError) as ctx:
            hislip_ab_timing.run_ab(
                "10.0.0.24", repeats=1, rm_factory=factory)
        message = str(ctx.exception)
        self.assertIn("HiSLIP leg failed", message)
        self.assertIn("檢查清單", message)
        self.assertIn("4880", message)

    def test_serial_mismatch_aborts(self):
        other = "TEKTRONIX,MSO24,C999999,CF:91.1CT FV:2.30.14"
        behaviours = {HISLIP: IDN24, VXI11: other}
        factory, rms = factory_for(behaviours)
        with self.assertRaises(hislip_ab_timing.TimingError) as ctx:
            hislip_ab_timing.run_ab(
                "10.0.0.24", repeats=1, rm_factory=factory)
        self.assertIn("serial mismatch", str(ctx.exception))
        # Verifier M2: refused in the *IDN?-only preflight -- no
        # horizontal write, no CURVe? on either leg.
        record = all_records(rms)
        self.assertEqual(set(record), {"*IDN?"})
        self.assertEqual(len(record), 2)

    def test_restore_writes_original_scale_and_record(self):
        # Verifier H1: the fake scope starts at scale 40 us/div,
        # record length 625000 (samplerate 1.5625 GS/s). The
        # last restore writes of EACH leg must be exactly that
        # scale/record -- the old unpacking wrote
        # HORizontal:RECOrdlength 1562500000 (the samplerate).
        behaviours = {HISLIP: IDN24, VXI11: IDN24}
        factory, rms = factory_for(behaviours)
        result = hislip_ab_timing.run_ab(
            "10.0.0.24", repeats=1, rm_factory=factory)
        for leg in ("hislip", "vxi11"):
            self.assertEqual(
                result[leg]["original_horizontal"],
                (40e-6, 625000))
            self.assertIsNone(result[leg]["restore_warning"])
        record = all_records(rms)
        self.assertNotIn("HORizontal:RECOrdlength 1562500000",
                         record)
        horizontal_writes = [
            c for c in record
            if c.startswith("HORizontal:SCAle ")
            or c.startswith("HORizontal:RECOrdlength ")]
        # Final leg's restore is the last two horizontal writes.
        self.assertEqual(horizontal_writes[-2:],
                         ["HORizontal:SCAle 4e-05",
                          "HORizontal:RECOrdlength 625000"])
        # Both legs restored: the restore pair occurs twice as
        # the closing writes of each leg (setup writes for the
        # 2 ms window precede each restore).
        # v37.6 setup writes MODE:RECOrdlength; restore pair
        # (legacy spelling) once per leg.
        self.assertEqual(
            horizontal_writes.count(
                "HORizontal:RECOrdlength 625000"), 2)

    def test_restore_error_queue_warning_not_swallowed(self):
        # Verifier H1: a restore the scope rejects (error queued)
        # must surface as an explicit warning in the result
        # and the printed table, not vanish.
        behaviours = {HISLIP: IDN24, VXI11: IDN24}
        factory, _rms = factory_for(
            behaviours,
            event_messages={
                HISLIP: ['221,"Settings conflict; restore"']})
        result = hislip_ab_timing.run_ab(
            "10.0.0.24", repeats=1, rm_factory=factory)
        warning = result["hislip"]["restore_warning"]
        self.assertIsNotNone(warning)
        self.assertIn("WARNING", warning)
        self.assertIn("221", warning)
        self.assertIsNone(result["vxi11"]["restore_warning"])
        text = "\n".join(hislip_ab_timing.format_table(result))
        self.assertIn("WARNING: horizontal restore", text)

    def test_unknown_model_refused_before_any_change(self):
        # Verifier M2 + v32: MDO34 on both legs -- supported for
        # measurement but has no HiSLIP, so timing refuses in
        # preflight; horizontal untouched, no CURVe? fetched.
        mdo = "TEKTRONIX,MDO34,C999999,CF:91.1CT FV:1.0"
        behaviours = {HISLIP: mdo, VXI11: mdo}
        factory, rms = factory_for(behaviours)
        with self.assertRaises(hislip_ab_timing.TimingError) as ctx:
            hislip_ab_timing.run_ab(
                "10.0.0.24", repeats=1, rm_factory=factory)
        self.assertIn("MDO34", str(ctx.exception))
        self.assertIn("no HiSLIP", str(ctx.exception))
        record = all_records(rms)
        self.assertEqual(set(record), {"*IDN?"})
        self.assertFalse(any(
            c.startswith("HORizontal:") or c == "CURVe?"
            for c in record))


class TestFallbackInFlowLog(unittest.TestCase):
    def test_fallback_recorded_in_execution_log(self):
        # Verifier L1: the fallback reason must land in the flow
        # ExecutionLog + live_meta (both persisted to
        # <stem>_measurements.json by write_live_outputs),
        # not only in the in-memory session transcript.
        import json

        import numpy as np
        from acquisition import Stage1Flow
        from capability import CapabilityProfile
        from fake_session import FakeSession
        opened = []
        _sess, _idn, info = connect_with_fallback(
            [HISLIP, VXI11],
            session_factory=session_factory_for(
                {HISLIP: RuntimeError("VI_ERROR_TMO"),
                 VXI11: IDN24}, opened))
        self.assertTrue(info["fallback"])
        fake = FakeSession(np.array([0.0, 1e-9, 2e-9]),
                           np.zeros(3), np.zeros(3), idn=IDN24)
        fake.connection_info = info
        flow = Stage1Flow(fake, CapabilityProfile())
        flow.step0_connect()
        self.assertIs(flow.live_meta["connection"], info)
        steps = flow.log.to_dict()["steps"]
        connect_steps = [s for s in steps
                         if s["step"] == "0-connect"]
        self.assertTrue(any(
            "FALLBACK" in (s["detail"] or "")
            and "VI_ERROR_TMO" in s["detail"]
            for s in connect_steps))
        self.assertTrue(any(s["status"] == "degraded"
                            for s in connect_steps))
        # The persisted form (execution_log in the JSON) keeps
        # the fallback text verbatim.
        persisted = json.dumps(flow.log.to_dict())
        self.assertIn("FALLBACK", persisted)
        self.assertIn("VI_ERROR_TMO", persisted)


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
