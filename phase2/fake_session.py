#!/usr/bin/env python3
"""
OFFLINE TEST DOUBLE — FakeSession.

This is NOT a live connection and must never be presented as one.
It replays scripted SCPI replies so the Stage 1 acquisition flow can
be exercised end-to-end on this Linux VM (no PyVISA, no instrument).

The fake waveform payload is built from a REAL offline capture CSV:
the voltage arrays are re-encoded into the exact binary form the
instrument would return (BYT_NR 2, BN_FMT RI, BYT_OR LSB), with a
WFMOutpre preamble computed from the CSV's own time axis. The
acquisition flow therefore exercises the real fetch/convert/validate
code path, and the resulting measurement must equal the Phase 1
offline result for the same CSV (regression gate, design §5.6).

16-bit codes are derived from the CSV voltages with the same
conversion the instrument uses in reverse:
    code = round((V - YZERO) / YMULT) + YOFF
with YMULT chosen so the full-scale range covers the data (the
instrument's real YMULT depends on CH<x>:SCAle; here it is computed
from the data range, which is exactly what a correct round-trip
requires — the test asserts volts_out == volts_in within 1 LSB).

Stage 1.7: this module is the platform architecture only. The
protocol-specific scripted content (bus-trigger VALue storage,
bus write handling, bus/decode readbacks) lives in the protocol
pack (phase1/i2c_fake_content.py) behind a content object;
FakeSession delegates bus writes/replies to it. Constructor
API and scripted behaviour are unchanged.

Stage 1.8 (Verifier F-B): the content object is an explicit
injection point -- FakeSession(..., content=pack.fake_content())
-- and the product composition root (run_live) injects it
through the pack interface. Omitting `content` keeps the
historical pack content default so existing test-double
callers are unchanged; a second protocol injects its own
content object (handle_write(cmd, errors) / replies() /
bus_trigger_ok) instead of editing this platform double.
"""
import os
import re
import sys

import numpy as np

from live_session import build_ieee488_block

# Protocol-pack content ships in the sibling phase1/ directory
# (package layout: phase1/ + phase2/); resolve relative to this
# file, like cursors/gui_model resolve the engine.
_PHASE1 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "phase1")
if _PHASE1 not in sys.path:
    sys.path.insert(0, _PHASE1)
from i2c_fake_content import I2CFakeContent, scope_binstr  # noqa: E402,F401

DEFAULT_IDN = "TEKTRONIX,MSO46B,C000000,CF:91.1CT FV:2.28.19-release.113"

# v32: scripted *IDN? per supported model (12 MSO + 2 MDO).
# Serial/firmware are obvious test-double values, never a
# claim about a real unit.
SUPPORTED_MODELS_IDN = {
    model: "TEKTRONIX,%s,C000001,CF:91.1CT FV:v0.0.0-test-double"
           % model
    for model in ("MSO22", "MSO24", "MSO44", "MSO44B", "MSO46",
                  "MSO46B", "MSO54", "MSO54B", "MSO56", "MSO56B",
                  "MSO58", "MSO58B", "MDO32", "MDO34")
}


def fake_idn(model):
    return SUPPORTED_MODELS_IDN[model]
# Real LICense:LIST? reply from Maintainer' MSO46B (2026-12-10 17:19),
# verbatim, kept only as a legacy fixture. Since Maintainer'
# 2026-12-23 ruling the live flow never queries LICense:LIST?
# (ignored on every model; W0' decides capability and the
# licence source is recorded "unknown"), so a passing W0' here
# records trigger_license_source = "unknown", NOT DEMO-LICENCE.
DEFAULT_LICENSES = (
    "BW-OPTION:License; 1.5 GHz bandwidth on 4 Series oscilloscope; "
    "Node Locked,DEMO-LICENCE:License; Tektronix internal demo unit "
    "software license; turns on designated hardware and software "
    "features for indefinite period; Node Locked")



class FakeSession:
    """Scripted session with the LiveSession query/write/query_binary
    API. Unknown queries raise — a test that asks for an unscripted
    command is a test bug, not a silent pass."""

    def __init__(self, t, scl_v, sda_v, idn=DEFAULT_IDN,
                 licenses=DEFAULT_LICENSES, max_samplerate=6.25e9,
                 bus_trigger_ok=None, event_table_text=None,
                 builtin_values=None, evmsg_empty=None, esr=0,
                 available_sources="CH1,CH2", display_off=(),
                 error_commands=None,
                 probe_ids=("TPP1000", "TPP1000"),
                 trigger_state="TRIGGER",
                 autoset_overrides=None,
                 wfm_files=None, scope_dirs=None,
                 scope_files=None, scope_cwd="C:/",
                 record_length_cap=None, content=None,
                 initial_events=None, mdo3=False,
                 bandwidth_hz=None, bandwidth_reject=False,
                 mso2_preamble=False):
        self.t = np.asarray(t, dtype=float)
        self.waves = {1: np.asarray(scl_v, dtype=float),
                      2: np.asarray(sda_v, dtype=float)}
        self.idn = idn
        _parts = [x.strip() for x in str(idn).split(",")]
        self.model = _parts[1] if len(_parts) > 1 else None
        self.licenses = licenses
        self.max_samplerate = max_samplerate
        # Probe model per channel, as CH<x>:PRObe:ID? would report
        # it. Default mirrors the live MSO46B (both TPP1000,
        # 2026-12-11 probe run). Pass ("", "") to model "no probe
        # attached": PRObe:ID? then returns empty, the flow keeps
        # the original TERmination write, and the built-in 241
        # rejection below does not fire (run-report §20).
        self.probe_ids = tuple(probe_ids)
        # TRIGger:STATE? reply. Default "TRIGGER" (the real scope
        # returns this once it has triggered, so the normal flow
        # proceeds). Pass e.g. "READY" to model a scope still
        # waiting for a trigger — the step-8 timeout regression
        # (run-report §21) uses this to prove the timeout path
        # records the last polled state instead of a bare message.
        self.trigger_state = trigger_state
        # Trigger type the fake reports for TRIGger:A:TYPe? — the
        # flow writes EDGE / BUS here (step 7), and step_autoset
        # reads it back to prove Autoset did not change the trigger
        # type, so the double tracks the last written type instead
        # of a static reply (run-report §21).
        self._trigger_type = "EDGE"
        # Protocol-pack scripted content (stage 1.7, injection
        # point stage 1.8 F-B): bus-trigger VALue storage etc.
        # live in the pack content object; this session only
        # delegates (see handle_write/replies in
        # phase1/i2c_fake_content.py). `content` injects a
        # pack-supplied object; omitting it keeps the historical
        # pack default. An explicitly passed bus_trigger_ok
        # overrides the content object's flag either way
        # (None = not passed, content/default decides: True).
        if content is None:
            content = I2CFakeContent(
                bus_trigger_ok=True if bus_trigger_ok is None
                else bus_trigger_ok)
        elif bus_trigger_ok is not None:
            content.bus_trigger_ok = bus_trigger_ok
        self._content = content
        # Acquisition state (run-report §22): the probe logs
        # ACQuire:STATE? / STOPAfter? beside TRIGger:STATE? so the
        # ARMED->SAVE cycling seen live can be told apart from a
        # stuck trigger. Defaults mirror a scope in continuous
        # acquisition; the flow writes STOPAfter SEQuence (step 4).
        self._stop_after = "RUNSTop"
        # Autoset model: after AUTOSet EXECute, the listed queries
        # answer with the override values (what Autoset left
        # behind) instead of the flow's targets — the regression
        # test uses this to prove step_autoset detects the mismatch
        # and re-applies the explicit setup. Keys are exact query
        # strings, e.g. {"HORizontal:SCAle?": "1.000000E-03"}.
        self._autoset_overrides = dict(autoset_overrides or {})
        self._autoset_applied = False
        # Display state per channel (DISPlay:GLOBal:CH<x>:STATE?).
        # The flow turns both channels on in step 3 (Maintainer' S1
        # sequence step 2); the double tracks the writes so a test
        # can prove the enable flips a display-off channel on.
        self._display_on = {1, 2} - set(display_off)
        self.record_length = len(self.t)
        # connect_with_fallback attaches connection_info here in
        # fake tests, same attribute as LiveSession.
        self.connection_info = None
        self.samplerate = 1.0 / float(np.median(np.diff(self.t)))
        # Record-length cap model (run-report §29): when set, the
        # fake tracks HORizontal:RECOrdlength / SCAle writes like
        # a scope whose maximum record is record_length_cap — a
        # request above the cap reads back capped, and
        # SAMPLERate? follows actual_points / window (so dt gets
        # coarser on a wider window). None (default) keeps the
        # legacy scripted readbacks (len(t) / waveform dt) so
        # golden comparisons are untouched.
        self.record_length_cap = record_length_cap
        # MSO2 preamble model (v30, MSO24 live 2026-12-23): the
        # 2 Series answers WFMOutpre? (HEADer 0, bare) with the
        # same 25-token order as 4-5-6 but VERBose-OFF
        # abbreviated enums — BIN/INT/LIN/VEC instead of
        # BINARY/INTEGER/LINEAR/VECTOR. Default False keeps the
        # MSO46B full-length form (golden path unchanged).
        self.mso2_preamble = (mso2_preamble
                              or self.model in ("MSO22", "MSO24"))
        self._horizontal_record_length = None
        self._horizontal_scale = None
        self.log = []
        self._source_ch = 1
        self._data_start = 1
        self._data_stop = None  # None = end of record
        # curvequery pre-check inputs (DATa:SOUrce:AVAILable? and
        # DISPlay:GLOBal:CH<x>:STATE? replies).
        self.available_sources = available_sources
        self.display_off = tuple(display_off)
        self._errors = []
        self.stopped = False
        # Stage 2 extras ------------------------------------------------
        # bus_trigger_ok=False simulates the G2-false instrument: any
        # TRIGger:A:BUS write queues an error in the error queue, so
        # verify_bus_trigger_functional() sees it via EVMsg? and the
        # flow must take the degraded path. The flag itself is held
        # by the pack content object (property below forwards).
        # EVMsg? reply when the error queue is empty. Default is the
        # old-style '0, "No events to report"'; pass the real-instrument
        # reply '1,"No events to report - new events pending *ESR?"'
        # (MSO46B FV 2.28.19, 2026-12-10) to exercise the empty-queue
        # text check in LiveSession.drain_errors().
        self.evmsg_empty = (evmsg_empty if evmsg_empty is not None
                            else '0, "No events to report"')
        # *ESR? value. 1 = OPC only (benign); error bits are 0x3C.
        self.esr = esr
        # Event table text returned by FILESystem:READFile (str, CSV).
        # None means the scope has no event table to export.
        self.event_table_text = event_table_text
        # Built-in measurement values: {MEAS type: float} e.g.
        # {"FREQUENCY": 200000.0, "HIGHTIME": 2.2e-6}. A type absent
        # here is reported as an error by the fake (instrument
        # rejected it) — the check must skip it, not stop the flow.
        self.builtin_values = builtin_values or {}
        self._meas_slots = {}
        # Injected instrument errors: {exact command: (EVMsg? text,
        # ESR error bits)}. Writing a mapped command queues the
        # message and sets the bits, modelling a real scope
        # rejecting that command (e.g. the step-3 EXE, run-report
        # §18). Lets a regression test prove the flow attributes
        # the failure to the right command and keeps the text.
        self._error_commands = dict(error_commands or {})
        # Instrument filesystem model (v15 WFM route, run-report
        # §26): directories/files on the scope, CWD tracking, and
        # the bytes SAVe:WAVEform ALL writes per channel. Tests
        # pass REAL WFM sample bytes via wfm_files={1: b"...",
        # 2: b"..."} (or one bytes object for both channels) so
        # READFile returns exactly what a scope file would hold;
        # without it SAVE still creates the files (empty), which
        # lets parse-failure tests run. scope_dirs/scope_files
        # seed pre-existing state (e.g. no C:/Temp yet, or stale
        # Temp_ch1.WFM from a previous run).
        if isinstance(wfm_files, (bytes, bytearray)):
            wfm_files = {1: bytes(wfm_files), 2: bytes(wfm_files)}
        self.wfm_files = dict(wfm_files or {})
        self.scope_dirs = set(scope_dirs) if scope_dirs is not None \
            else {"C:/", "C:/Temp"}
        self.scope_files = dict(scope_files or {})
        self.scope_cwd = scope_cwd
        self.waveform_gating = None
        # MDO3 model (Maintainer 2026-12-23, MDO34 acceptance): the
        # 3 Series MDO has no LICense:LIST? header -- querying it
        # queues 113 Undefined header + 420 Query UNTERMINATED
        # (CME|QYE, ESR 36) and returns no reply, modelled here
        # as an empty reply plus the queued events (a real VISA
        # read would time out; the queue/ESR state is what the
        # regression asserts). The event queue also carries the
        # informational 401 Power on. With mdo3=True those events
        # are pre-queued exactly as the stale queue that failed
        # step 0.5-default-setup, so the flow must drain them at
        # connect and never query LICense:LIST? again. The IDN
        # v32: MDO32/MDO34 are supported via the MDO3 path;
        # mdo3 auto-derives from the IDN model (explicit
        # mdo3=True still models the stale-queue acceptance
        # state on any IDN).
        self.mdo3 = mdo3 or self.model in ("MDO32", "MDO34")
        if initial_events:
            self._errors.extend(initial_events)
        if mdo3:
            # Explicit acceptance-state modelling only; an
            # auto-derived MDO fake starts with a clean queue.
            self._errors.extend([
                '113,"Undefined header; Command not found; '
                'LICense:LIST?"',
                '420,"Query UNTERMINATED"',
                '401,"Power on"'])
            self.esr |= 0x20 | 0x04  # CME + QYE = ESR 36
        # Channel bandwidth model: BANdwidth writes are tracked
        # per channel; BANdwidth? returns the realized Hz
        # (FULl -> bandwidth_hz full value, default 500 MHz;
        # "20" -> 20.0000E+06). bandwidth_hz={ch: hz} overrides
        # the realized value a 20 MHz write lands on (wrong-unit /
        # geometric-rounding mismatch tests); bandwidth_reject
        # queues an execution error on the write (rejection path).
        self._bandwidth_full_hz = 500.0e6
        self._bandwidth = {1: self._bandwidth_full_hz,
                           2: self._bandwidth_full_hz}
        self._bandwidth_override = dict(bandwidth_hz or {})
        self._bandwidth_reject = bandwidth_reject

    # -- instrument filesystem helpers --------------------------------
    @staticmethod
    def _norm_scope_path(path):
        p = path.strip().strip('"').replace("\\", "/")
        while "//" in p:
            p = p.replace("//", "/")
        if len(p) > 3 and p.endswith("/"):
            p = p[:-1]
        return p

    def _scope_lookup(self, path):
        """Case-insensitive scope path lookup -> stored key/None.
        The scope filesystem is Windows-like: Temp_ch1.WFM and
        temp_ch1.wfm are the same file, and DIR? reports the
        stored case."""
        want = self._norm_scope_path(path).lower()
        for key in list(self.scope_files) + list(self.scope_dirs):
            if self._norm_scope_path(key).lower() == want:
                return key
        return None

    def _scope_dir_listing(self):
        cwd = self._norm_scope_path(self.scope_cwd)
        prefix = cwd if cwd.endswith("/") else cwd + "/"
        names = []
        for key in list(self.scope_dirs) + list(self.scope_files):
            p = self._norm_scope_path(key)
            if p.lower() == cwd.lower():
                continue
            if p.lower().startswith(prefix.lower()):
                rest = p[len(prefix):]
                if rest and "/" not in rest:
                    names.append(rest)
        return names

    # -- LiveSession-compatible API -----------------------------------
    @property
    def bus_trigger_ok(self):
        """Held by the pack content object (stage 1.7); forwarded
        so the historical attribute keeps working read/write."""
        return self._content.bus_trigger_ok

    @bus_trigger_ok.setter
    def bus_trigger_ok(self, value):
        self._content.bus_trigger_ok = value

    def write(self, cmd):
        self.log.append((">", cmd))
        if cmd == "*CLS":
            # IEEE 488.2: *CLS clears the error queue and the ESR
            # error bits, so stale errors from a previous session
            # cannot fail the next step.
            self._errors = []
            self.esr &= ~0x3C
        elif cmd.startswith("DATa:SOUrce CH"):
            self._source_ch = int(cmd.rsplit("CH", 1)[1])
        elif cmd.startswith("DATa:STARt "):
            self._data_start = int(cmd.rsplit(" ", 1)[1])
        elif cmd.startswith("DATa:STOP "):
            self._data_stop = int(cmd.rsplit(" ", 1)[1])
        elif cmd == "ACQuire:STATE STOP":
            self.stopped = True
        elif cmd == "ACQuire:STATE RUN":
            # Manual p.220: RUN starts acquisition and resets the
            # acquisition count (step 8 arms with this).
            self.stopped = False
        elif cmd.startswith("ACQuire:STOPAfter "):
            self._stop_after = cmd.rsplit(" ", 1)[1]
        elif cmd.startswith("TRIGger:A:BUS"):
            # Protocol-pack content (stage 1.7): bus-trigger VALue
            # storage + G2-false rejection queueing, verbatim in
            # the pack. No intervening platform branch matches a
            # bus write, so delegating here (where the first bus
            # branch historically sat) is behaviour-identical.
            self._content.handle_write(cmd, self._errors)
        elif cmd.startswith("MEASUrement:DELete"):
            # 4-5-6 manual p.744: DELete REQUIRES <QString>
            # "MEAS<NR1>". A bare DELete (or a non-QString argument)
            # is a command error (CME, ESR 0x20) on the real scope —
            # this validation caught the S1 step-2 defect
            # (run-report §17); without it the fake silently
            # accepted the bad command and the bug reached Maintainer' PC.
            if not re.match(r'^MEASUrement:DELete "MEAS\d+"$', cmd):
                self._errors.append(
                    '-109, "Missing parameter; MEASUrement:DELete '
                    '<QString>"')
                self.esr |= 0x20
        elif cmd.startswith("MEASUrement:DELETEALL"):
            # 4-5-6 manual p.745: DELETEALL takes no argument.
            if cmd != "MEASUrement:DELETEALL":
                self._errors.append(
                    '-108, "Parameter not allowed; '
                    'MEASUrement:DELETEALL"')
                self.esr |= 0x20
        elif re.match(r"^CH[12]:TERmination ", cmd):
            # 4-5-6 manual p.468: available TERmination arguments
            # depend on the attached accessories. With a probe
            # attached the termination is fixed by the probe
            # hardware and the write is rejected with error 241
            # "Hardware missing" (manual p.1772) -- this models
            # the S1 step-3 live failure (run-report §20): Maintainer'
            # probe run 2026-12-11 11:43 showed CH1/CH2:TERmination
            # 1.0E6 rejected with 241/EXE while both channels had
            # TPP1000 attached. The flow must therefore skip the
            # write when a probe is identified; if it ever writes
            # it anyway, this rejection is the regression guard.
            ch = int(cmd[2])
            probe = self.probe_ids[ch - 1]
            if probe and probe.strip().strip('"'):
                self._errors.append(
                    '241, "Hardware missing; Invalid termination '
                    'value; %s"' % cmd)
                self.esr |= 0x10
        elif re.match(r"^CH[12]:BANdwidth ", cmd):
            ch = int(cmd[2])
            arg = cmd.rsplit(" ", 1)[1]
            if self._bandwidth_reject:
                self._errors.append(
                    '221,"Settings conflict; %s"' % cmd)
                self.esr |= 0x10
            elif arg.upper().startswith("FUL"):
                self._bandwidth[ch] = self._bandwidth_full_hz
            elif self.mdo3 and arg == "20":
                # Wrong-unit write on MDO3 (manual p.221 wants
                # 20E6 Hz): lands at ~20 Hz, so the flow's
                # readback verification must reject it.
                self._bandwidth[ch] = 20.0
            elif not self.mdo3 and arg.upper() == "20E6":
                # Wrong-unit write on MSO (manual wants 20):
                # geometric rounding lands on full bandwidth.
                self._bandwidth[ch] = self._bandwidth_full_hz
            else:
                # "20" (MSO) / "20E6" (MDO3) -> 20 MHz realized,
                # unless the test overrides the landed value.
                self._bandwidth[ch] = self._bandwidth_override.get(
                    ch, 20.0e6)
        elif cmd.startswith("TRIGger:A:TYPe "):
            self._trigger_type = cmd.rsplit(" ", 1)[1]
        elif cmd == "AUTOSet EXECute":
            self._autoset_applied = True
            # The real scope replaces a BUS trigger with EDGE on
            # Autoset (v10 probe run 2026-12-11 14:44; Maintainer'
            # record 14:56:16 -> 14:56:23 manual BUS restore). Model
            # the flip so the flow's step_autoset guard (re-write
            # the Bus trigger, re-read TYPe?) is exercised offline:
            # the re-write sets _trigger_type back to BUS. The EDGE
            # path is unaffected (EDGE -> EDGE is a no-op).
            self._trigger_type = "EDGE"
        elif re.match(r"^SELect:CH[12] ", cmd):
            ch = int(cmd[len("SELect:CH")])
            if cmd.rsplit(" ", 1)[1].upper() in ("ON", "1"):
                self._display_on.add(ch)
            else:
                self._display_on.discard(ch)
        elif re.match(r"^DISPlay:GLOBal:CH[12]:STATE ", cmd):
            ch = int(cmd[len("DISPlay:GLOBal:CH")])
            if cmd.rsplit(" ", 1)[1].upper() in ("ON", "1"):
                self._display_on.add(ch)
            else:
                self._display_on.discard(ch)
        elif (cmd.startswith("HORizontal:RECOrdlength ") or cmd.startswith("HORizontal:MODE:RECOrdlength ")):
            if self.record_length_cap is not None:
                requested = int(float(cmd.rsplit(" ", 1)[1]))
                if self.mdo3:
                    # Discrete values only (manual p.339).
                    for _v in (1000, 10000, 100000, 1000000,
                               5000000, 10000000):
                        if requested <= _v:
                            requested = _v
                            break
                    else:
                        requested = 10000000
                self._horizontal_record_length = min(
                    requested, self.record_length_cap)
                # An explicit setup write AFTER Autoset supersedes
                # whatever Autoset left (step 7c re-apply, §29);
                # the initial step-4 write must not clear the
                # scripted Autoset result before it happens.
                if self._autoset_applied:
                    self._autoset_overrides.pop(
                        "HORizontal:RECOrdlength?", None)
                    self._autoset_overrides.pop(
                        "HORizontal:SAMPLERate?", None)
        elif cmd.startswith("HORizontal:SCAle "):
            if self.record_length_cap is not None:
                self._horizontal_scale = float(
                    cmd.rsplit(" ", 1)[1])
                if self._autoset_applied:
                    self._autoset_overrides.pop(
                        "HORizontal:SCAle?", None)
                    self._autoset_overrides.pop(
                        "HORizontal:SAMPLERate?", None)
        elif cmd.startswith("MEASUrement:MEAS") and ":TYPe " in cmd:
            slot = int(cmd.split(":MEAS", 1)[1].split(":", 1)[0])
            mtype = cmd.split(":TYPe ", 1)[1].strip()
            # MDO3 type names -> canonical builtin keys.
            mtype = {"FREQuency": "FREQUENCY",
                     "PERIod": "PERIOD", "RISe": "RISETIME",
                     "FALL": "FALLTIME"}.get(mtype, mtype)
            self._meas_slots[slot] = mtype
        elif cmd.startswith("FILESystem:MKDir "):
            path = self._norm_scope_path(cmd.split(" ", 1)[1])
            if self._scope_lookup(path) is not None:
                self._errors.append(
                    '100, "Specified entity already exists; '
                    'FILESystem:MKDir"')
                self.esr |= 0x10
            else:
                self.scope_dirs.add(path)
        elif cmd.startswith("FILESystem:CWD "):
            path = self._norm_scope_path(cmd.split(" ", 1)[1])
            if self._scope_lookup(path) is None:
                self._errors.append(
                    '250, "Directory does not exist; '
                    'FILESystem:CWD"')
                self.esr |= 0x10
            else:
                self.scope_cwd = path
        elif cmd.startswith("FILESystem:DELEte "):
            path = self._norm_scope_path(cmd.split(" ", 1)[1])
            key = self._scope_lookup(path)
            if key is None:
                self._errors.append(
                    '250, "File does not exist; FILESystem:DELEte"')
                self.esr |= 0x10
            elif key in self.scope_files:
                del self.scope_files[key]
            elif key in self.scope_dirs:
                self.scope_dirs.discard(key)
        elif cmd.startswith("SAVe:WAVEform:GATing "):
            self.waveform_gating = cmd.rsplit(" ", 1)[1]
        elif cmd.startswith("SAVe:WAVEform ALL,"):
            # Manual pp.1184-1185: ALL writes one file per
            # displayed waveform, source appended to the filename
            # (Temp.WFM -> Temp_ch1.WFM / Temp_ch2.WFM). Only
            # displayed channels are saved.
            target = self._norm_scope_path(cmd.split(",", 1)[1])
            directory, _, filename = target.rpartition("/")
            stem, dot, ext = filename.rpartition(".")
            if not dot:
                stem, ext = filename, ""
            if directory and self._scope_lookup(directory) is None:
                self._errors.append(
                    '250, "Directory does not exist; '
                    'SAVe:WAVEform"')
                self.esr |= 0x10
            else:
                for ch in sorted(self._display_on):
                    name = "%s_ch%d.%s" % (stem, ch, ext) if ext \
                        else "%s_ch%d" % (stem, ch)
                    path = (directory + "/" + name) if directory \
                        else name
                    self.scope_files[path] = bytes(
                        self.wfm_files.get(ch, b""))
        else:
            # No platform branch matched: offer the write to
            # the injected pack content (stage 1.8 F-B). The
            # shipped pack content returns False for anything
            # that is not its bus write (handled at the
            # historical branch above), so unknown writes stay
            # silently ignored exactly as before; an injected
            # content object can claim its own commands here.
            # Platform branches keep precedence.
            self._content.handle_write(cmd, self._errors)
        # Injected instrument errors (see __init__): a mapped command
        # queues its EVMsg? text and sets its ESR error bits. *CLS is
        # exempt -- it clears errors, it never raises one.
        if cmd != "*CLS" and cmd in self._error_commands:
            msg, bits = self._error_commands[cmd]
            self._errors.append(msg)
            self.esr |= bits

    def query(self, cmd):
        self.log.append((">", cmd + " ?"))
        resp = self._reply(cmd)
        self.log.append(("<", resp))
        return resp

    def query_binary(self, cmd, timeout_s=None):
        self.log.append((">", cmd + " ? (binary)"))
        if cmd == "CURVe?":
            raw = self._curve_block(self._source_ch)
            self.log.append(("<", "<%d binary bytes>" % len(raw)))
            return raw
        if cmd.startswith('FILESystem:READFile "'):
            path = self._norm_scope_path(
                cmd[len('FILESystem:READFile '):])
            key = self._scope_lookup(path)
            if key is not None and key in self.scope_files:
                raw = bytes(self.scope_files[key])
                self.log.append(("<", "<%d file bytes>" % len(raw)))
                return raw
            if self.event_table_text is None:
                raise ValueError(
                    "FakeSession: scope file %r does not exist "
                    "(and no event table exported)" % path)
            raw = self.event_table_text.encode("utf-8")
            self.log.append(("<", "<%d event-table bytes>" % len(raw)))
            return raw
        raise ValueError("FakeSession: unexpected binary query %r" % cmd)

    def wait_opc(self, timeout_s=30.0):
        return "1"

    def drain_errors(self):
        """Same loop as LiveSession.drain_errors: poll EVMsg? until
        the queue is empty (message text "No events to report")."""
        from live_session import evmsg_is_empty
        msgs = []
        for _ in range(100):
            m = self.query("EVMsg?")
            if not m or evmsg_is_empty(m):
                break
            msgs.append(m)
        return msgs

    def check_esr(self):
        """Same masking as LiveSession.check_esr: error bits only.

        Reading *ESR? clears the error bits on the real instrument,
        so this also clears them — an already-handled error must not
        trip a later step's check (run-report §17).
        """
        from live_session import esr_error_bits
        bits = esr_error_bits(self.esr)
        self.esr &= ~0x3C
        return bits

    def close(self):
        self.stopped = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    # -- scripted replies ----------------------------------------------
    def _reply(self, cmd):
        # Autoset model (run-report §21): once AUTOSet EXECute has
        # been written, the listed queries answer with the override
        # values — what Autoset left behind — instead of the flow's
        # targets.
        if self._autoset_applied and cmd in self._autoset_overrides:
            return self._autoset_overrides[cmd]
        if self.record_length_cap is not None and cmd in (
                "HORizontal:SCAle?", "HORizontal:RECOrdlength?",
                "HORizontal:SAMPLERate?"):
            scale = self._horizontal_scale
            if scale is None:
                scale = 40e-6
            record = self._horizontal_record_length
            if record is None:
                record = min(self.record_length,
                             self.record_length_cap)
            if cmd == "HORizontal:SCAle?":
                return repr(scale)
            if cmd == "HORizontal:RECOrdlength?":
                return str(record)
            # SAMPLERate? = actual points / displayed window:
            # capped points on a wider window => coarser dt.
            return repr(record / (scale * 10.0))
        table = {
            "*IDN?": self.idn,
            "LICense:LIST?": self.licenses,
            "ACQuire:MAXSamplerate?": repr(self.max_samplerate),
            "CH1:PRObe:ID?": self.probe_ids[0],
            "CH2:PRObe:ID?": self.probe_ids[1],
            "CH1:PRObe:GAIN?": "1.0",
            "CH2:PRObe:GAIN?": "1.0",
            # Live readbacks with TPP1000 attached (Maintainer' probe run
            # 2026-12-11 11:43): 250 kOhm on both channels, unchanged
            # by the rejected TERmination write. The flow reads these
            # back (and records them) instead of writing TERmination
            # when a probe is attached (run-report §20).
            "CH1:TERmination?": "250.0000E+3",
            "CH2:TERmination?": "250.0000E+3",
            # Channel / horizontal scales the flow sets explicitly
            # (steps 3-4): 1 V/div, 40 us/div (run-report §22:
            # the record's horizontal targets, 250000 pts).
            "CH1:SCAle?": "1.000000E+00",
            "CH2:SCAle?": "1.000000E+00",
            "HORizontal:SCAle?": "4.000000E-05",
            "HORizontal:RECOrdlength?": str(self.record_length),
            "HORizontal:SAMPLERate?": repr(self.samplerate),
            # Dynamic trigger type (tracked from TYPe writes;
            # Autoset flips it to EDGE -- see write()).
            "TRIGger:A:TYPe?": self._trigger_type,
            "ACQuire:STATE?": "0" if self.stopped else "1",
            "ACQuire:STOPAfter?": self._stop_after,
            "TRIGger:STATE?": self.trigger_state,
            # Trigger-setup readbacks (S1 step-7 EDGE values: the
            # flow writes EDGE / CH1 / RISe / NORMal). TRIGger:A:TYPe?
            # itself is dynamic (self._trigger_type, tracked from
            # the writes above) — a static "EDGE" entry here used
            # to shadow it (dict keeps the last key), which broke
            # the Bus-trigger readback; do not re-add one.
            "TRIGger:A:EDGE:SOUrce?": "CH1",
            "TRIGger:A:EDGE:SLOPe?": "RISe",
            "TRIGger:A:MODe?": "NORMal",
            # Live residual trigger level on Maintainer' MSO46B (S1 v9
            # screenshot 2026-12-11 14:08: 2.32 V; step 7 does not
            # write TRIGger:A:LEVel, so the level is whatever a
            # previous session left — run-report §21).
            "TRIGger:A:LEVel:CH1?": "2.320000E+0",
            "ACQuire:NUMACq?": "1",
            "*OPC?": "1",
            # EVMsg? is dynamic (see below): queued errors are
            # reported first, otherwise "No events to report".
            # *ESR? is dynamic too (see below): reading it returns
            # the current register and clears the error bits.
            "WFMOutpre?": self._preamble(self._source_ch),
            "DATa:SOUrce:AVAILable?": self.available_sources,
            # MDO3 bus thresholds (manual p.206).
            "BUS:THReshold:CH1?": "2.500000E+00",
            "BUS:THReshold:CH2?": "2.500000E+00",
        }
        # Protocol-pack scripted replies (stage 1.7): bus-trigger
        # and decode-threshold readbacks, keys disjoint from the
        # platform table above.
        table.update(self._content.replies())
        if cmd == "FILESystem:CWD?":
            return '"%s"' % self.scope_cwd
        if cmd == "FILESystem:DIR?":
            # Manual p.622: comma-separated quoted names in CWD.
            return ",".join('"%s"' % n
                            for n in self._scope_dir_listing())
        if cmd == "SAVe:WAVEform:GATing?":
            return self.waveform_gating or "SCREEN"
        if cmd == "*ESR?":
            v = self.esr
            self.esr &= ~0x3C
            return str(v)
        if re.match(r"^SELect:CH[12]\?$", cmd):
            ch = int(cmd[len("SELect:CH")])
            return "1" if ch in self._display_on else "0"
        if cmd.startswith("DISPlay:GLOBal:CH") and \
                cmd.endswith(":STATE?"):
            ch = int(cmd[len("DISPlay:GLOBal:CH"):-len(":STATE?")])
            return "1" if ch in self._display_on else "0"
        if cmd == "LICense:LIST?" and self.mdo3:
            # No such header on MDO3: queue 113 + 420, set
            # CME|QYE, return no usable reply (see __init__).
            self._errors.append(
                '113,"Undefined header; Command not found; '
                'LICense:LIST?"')
            self._errors.append('420,"Query UNTERMINATED"')
            self.esr |= 0x20 | 0x04
            return ""
        if re.match(r"^CH[12]:BANdwidth\?$", cmd):
            return "%.4E" % self._bandwidth[int(cmd[2])]
        if cmd in table:
            return table[cmd]
        if cmd.startswith("WFMOutpre:NR_Pt?"):
            return str(self.record_length)
        if cmd.startswith("MEASUrement:MEAS") and \
                (cmd.endswith(":RESUlts:CURRentacq:MEAN?")
                 or cmd.endswith(":VALue?")):
            slot = int(cmd.split(":MEAS", 1)[1].split(":", 1)[0])
            mtype = self._meas_slots.get(slot)
            if mtype is None or mtype not in self.builtin_values:
                raise ValueError(
                    "FakeSession: built-in measurement slot %d (%s) "
                    "has no value — instrument would report an error"
                    % (slot, mtype))
            return repr(float(self.builtin_values[mtype]))
        if cmd == "EVMsg?":
            if self._errors:
                return self._errors.pop(0)
            return self.evmsg_empty
        if cmd in ("DISplay:WAVEView1:CURSor:CURSOR1:VBArs:DELTa?",
                   "CURSor:VBArs:DELTa?"):
            return "1.000000E-06"
        if cmd == ("DISplay:WAVEView1:CURSor:CURSOR1:WAVEform:"
                   "AVPOSition?"):
            return "0.000000E+00"
        if cmd == ("DISplay:WAVEView1:CURSor:CURSOR1:WAVEform:"
                   "BVPOSition?"):
            return "0.000000E+00"
        raise ValueError("FakeSession: unscripted query %r — add it to "
                         "the script or fix the flow" % cmd)

    def _preamble(self, ch):
        """WFMOutpre? reply for channel ch, derived from the CSV data.

        BARE positional form (run-report §23): the flow writes
        HEADer 0 at step 0, so the real scope returns bare values,
        not \"KEY value\" pairs — the S1 v11 run proved the keyed
        form was a test-double mismatch (step 10 KeyError on
        BYT_NR). Field order is the manual's Appendix D order plus
        the fields live FW v2.28.19 adds (ASC_FMT, DOMAIN, WFMTYPE,
        CENTERFREQUENCY, SPAN, REFLEVEL, NR_FR, display style):
        2;16;BINARY;RI;INTEGER;LSB;<WFID>;<NR_PT>;Y;LINEAR;"s";
        <XINCR>;<XZERO>;0;"V";<YMULT>;0;0.0;TIME;ANALOG;
        0.0E+0;0.0E+0;0.0E+0;1;VECTOR (25 tokens).

        mso2_preamble=True models the live MSO24 reply instead
        (v30, 2026-12-23, HEADer 0): same 25 tokens/order,
        abbreviated enums BIN/INT/LIN/VEC and "Ch1, ..." WFID.
        Numeric fields still derive from the CSV so the
        CURVe? round-trip stays exact.
        """
        v = self.waves[ch]
        dt = float(np.median(np.diff(self.t)))
        # 16-bit signed codes over the data range, same as the scope
        # does for a 1 V/div scale on a 5 V bus: full scale ~ +/-5 V.
        ymult = 10.0 / 65536.0
        yzero = 0.0
        yoff = 0
        if self.mdo3:
            # MDO3 live form (v33, MDO34 2026-12-23, HEADer 0):
            # Appendix D order (077149806 pp.D-1..D-3), no
            # ASC_FMT, VERBose-OFF abbreviations BIN/LINEA/TIM,
            # trailing TIM;ANALOG;0.0E+0;0.0E+0 after YZERO.
            # Numeric fields still derive from the CSV so the
            # CURVe? round-trip stays exact (live YOFF was
            # 12.8000E+3 with its own YMULT; the fake's codes
            # are centred on 0, so YOFF stays 0 here).
            return (
                '2;16;BIN;RI;LSB;'
                '"Ch%d, DC coupling, 1.0E0 V/div, %d points, '
                'Sample mode";'
                '%d;Y;LINEA;"s";%r;%r;0;"V";%r;%d;%r;'
                'TIM;ANALOG;0.0E+0;0.0E+0'
                % (ch, len(v), len(v), dt, float(self.t[0]),
                   ymult, yoff, yzero))
        if self.mso2_preamble:
            return (
                '2;16;BIN;RI;INT;LSB;'
                '"Ch%d, DC coupling, 1.0E0 V/div, %d points, '
                'Sample mode";'
                '%d;Y;LIN;"s";%r;%r;0;"V";%r;%d;%r;TIME;ANALOG;'
                '0.0E+0;0.0E+0;0.0E+0;1;VEC'
                % (ch, len(v), len(v), dt, float(self.t[0]),
                   ymult, yoff, yzero))
        return (
            '2;16;BINARY;RI;INTEGER;LSB;'
            '"CH%d, DC coupling, 1.0E0 V/div, %d points, Sample mode";'
            '%d;Y;LINEAR;"s";%r;%r;0;"V";%r;%d;%r;TIME;ANALOG;'
            '0.0E+0;0.0E+0;0.0E+0;1;VECTOR'
            % (ch, len(v), len(v), dt, float(self.t[0]),
               ymult, yoff, yzero))

    def _curve_block(self, ch):
        v = self.waves[ch]
        # Honor the DATa:STARt/STOP window (chunked fetch): the
        # scope returns only the requested window, while WFMOutpre
        # NR_PT still reports the full record length.
        stop = self._data_stop if self._data_stop is not None else len(v)
        v = v[self._data_start - 1:stop]
        ymult = 10.0 / 65536.0
        codes = np.round(v / ymult).astype("<i2")
        return build_ieee488_block(codes.tobytes())


class FakeVisaInstrument:
    """One fake VISA session behind FakeResourceManager.

    behaviour: an *IDN? string to answer, or an Exception to
    raise on query. CURVe? read_raw returns an IEEE 488.2 block
    sized by the last DATa:STOP write (2 bytes/point), so the
    HiSLIP A/B timing probe can run offline; horizontal
    scale/record readbacks track cmd_setup_horizontal writes.
    """

    def __init__(self, behaviour, record, event_messages=()):
        self.behaviour = behaviour
        self.record = record
        self.timeout = None
        self.read_termination = None
        self.write_termination = None
        self.closed = False
        self._record_length = 625000
        self._scale = 40e-6
        self._data_stop = None
        # Scripted EVMsg? queue (Verifier H1 restore check): drained
        # one message per query, then the empty marker.
        self._event_messages = list(event_messages)

    def write(self, cmd):
        self.record.append(cmd)
        if (cmd.startswith("HORizontal:RECOrdlength ") or cmd.startswith("HORizontal:MODE:RECOrdlength ")):
            self._record_length = int(float(cmd.rsplit(" ", 1)[1]))
        elif cmd.startswith("HORizontal:SCAle "):
            self._scale = float(cmd.rsplit(" ", 1)[1])
        elif cmd.startswith("DATa:STOP "):
            self._data_stop = int(cmd.rsplit(" ", 1)[1])

    def query(self, cmd):
        self.record.append(cmd)
        if isinstance(self.behaviour, Exception):
            raise self.behaviour
        if cmd == "*IDN?":
            return self.behaviour
        if cmd == "HORizontal:SCAle?":
            return repr(self._scale)
        if cmd == "HORizontal:RECOrdlength?":
            return str(self._record_length)
        if cmd == "HORizontal:SAMPLERate?":
            return repr(self._record_length / (self._scale * 10.0))
        if cmd == "WFMOutpre?":
            return "2;16;BINARY;RI"
        if cmd == "EVMsg?":
            if self._event_messages:
                return self._event_messages.pop(0)
            return '0, "No events to report"'
        raise ValueError(
            "FakeVisaInstrument: unscripted query %r" % cmd)

    def read_raw(self):
        points = self._data_stop or self._record_length
        return build_ieee488_block(b"\x00\x00" * points)

    def close(self):
        self.closed = True


class FakeResourceManager:
    """OFFLINE TEST DOUBLE for a PyVISA ResourceManager.

    behaviours maps resource string -> *IDN? reply, or an
    Exception: raised on open when it carries _on_open=True,
    else on query. Models the HiSLIP batch paths (Maintainer
    2026-12-23): hislip0 answering, hislip0 failing while
    inst0/USB answer (fallback), and enumeration listing only
    one LAN spelling (derived-twin expansion). list_resources
    returns the behaviour keys in insertion order.
    """

    def __init__(self, behaviours, event_messages=None):
        self.behaviours = dict(behaviours)
        # {resource: [EVMsg? replies]} scripted error queue per
        # opened instrument (restore-failure tests, Verifier H1).
        self.event_messages = dict(event_messages or {})
        self.record = []
        self.opened = []
        self.closed = False

    def list_resources(self):
        return tuple(self.behaviours)

    def open_resource(self, resource, open_timeout=None):
        if resource not in self.behaviours:
            raise RuntimeError(
                "FakeResourceManager: unknown resource %r "
                "(not enumerated / no behaviour scripted)"
                % resource)
        behaviour = self.behaviours[resource]
        if isinstance(behaviour, Exception) and \
                getattr(behaviour, "_on_open", False):
            raise behaviour
        inst = FakeVisaInstrument(
            behaviour, self.record,
            event_messages=self.event_messages.get(resource, ()))
        inst.open_timeout = open_timeout
        self.opened.append((resource, inst))
        return inst

    def close(self):
        self.closed = True


def fake_open_error(message):
    """Exception a FakeResourceManager raises on open_resource."""
    e = RuntimeError(message)
    e._on_open = True
    return e
