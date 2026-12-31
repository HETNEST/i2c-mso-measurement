#!/usr/bin/env python3
"""
Phase 2 acquisition — Stage 1 live flow state machine (design §2).

Stage 1 scope (design §5.2): steps 0-6, 8, 10, 13.
  * Step 7 uses EDGE trigger (CH1 rising edge). Bus trigger is Stage 2
    and is gated by capability.trigger_mode() == "bus".
  * Step 9 (event table) and step 11 (built-in measurement cross-check)
    are NOT in Stage 1.
  * Step 12 (cursors/screenshot) runs only after Python has computed
    the worst-case instances; in Stage 1 the screenshot step is
    recorded as a pending step with the commands it would send.

Flow invariants (design §2.1):
  (a) every write that has a query form is read back and compared;
  (b) any step returning an instrument error stops the flow at once
      and the error text is surfaced, never skipped;
  (c) a timeout reports "not triggered" and stops — an old waveform
      is never passed off as the current capture;
  (d) the session is always closed (step 13) on every path.

The flow works against any session object with the LiveSession API
(write/query/query_binary/wait_opc/drain_errors/check_esr/close):
a real LiveSession on the Windows PC, or FakeSession in the offline
test harness. The returned ExecutionLog is part of live_meta.
"""
import hashlib
import os
import re
import time
from datetime import datetime

from capability import UnknownModelError
from i18n import t
from instrument import (
    cmd_clear_state, cmd_default_setup,
    cmd_setup_channel, cmd_termination_query,
    cmd_channel_bandwidth, cmd_channel_bandwidth_query,
    CHANNEL_BANDWIDTHS, BANDWIDTH_20MHZ_HZ,
    cmd_channel_enable, cmd_channel_enable_query,
    cmd_setup_horizontal, cmd_setup_ref_levels, cmd_setup_i2c_decode,
    cmd_setup_edge_trigger, cmd_setup_start_trigger,
    cmd_setup_i2c_trigger, cmd_setup_i2c_condition_trigger,
    I2C_TRIGGER_CONDITIONS, cmd_acquire_run, cmd_acquire_stop,
    cmd_trigger_state, cmd_trigger_type_query, cmd_trigger_level_query,
    cmd_channel_scale_query, cmd_horizontal_scale_query,
    cmd_horizontal_samplerate_query,
    cmd_autoset_execute, cmd_bus_threshold_query,
    cmd_save_image, cmd_save_image_setup, cmd_save_setup,
    cmd_delete_file, cmd_read_file,
    cmd_filesystem_cwd, cmd_filesystem_cwd_query,
    cmd_filesystem_dir_query, cmd_filesystem_mkdir,
    cmd_save_waveform_gating, cmd_save_waveform_all,
    cmd_probe_id, decode_threshold)
from live_session import (parse_ieee488_block, timeout_for_bytes,
                          split_event_messages)
from waveform_fetch import fetch_both_channels
from wfm_isf import read_wfm, UnsupportedFormatError
import builtin_check
import cursors
import decode_table
import event_table
import html_report
from live_measure import (measure_live, write_live_outputs,
                          sampling_uncertainty)
from packetizer import build_packets
from traceability import build_traceability
from trigger import (verify_bus_trigger_functional,
                     degraded_trigger_plan)
from timing_log import TimingRecorder


class FlowError(Exception):
    """A flow step failed; .step names the step, .detail the cause."""


def parse_trigger_state(reply):
    """Normalise a TRIGger:STATE? reply to triggered / stopped /
    acquired / other. Tolerant of a response header (HEADer ON
    replies ":TRIGGER:STATE TRIGGER") and of short-form enumerations
    (VERBose OFF): only the last whitespace token is compared,
    and any token starting with TRIG counts as triggered.
    Returns "triggered", "stopped", "acquired", or "other".

    SAVE (manual p.1732: "the instrument is in save mode and is
    not acquiring data") maps to "acquired": in single-sequence
    mode (ACQuire:STOPAfter SEQuence, step 4) the scope stops
    acquiring after the trigger, so SAVE is the resting state
    after a completed acquisition — the waveform is held and ready
    to fetch. The manual's TRIGger:STATE? return set is {ARMED,
    AUTO, READY, SAVE, TRIGGER}: there is NO "STOP" return, so a
    parser that only accepts TRIG/STOP can never complete on this
    scope if the post-acquisition state is SAVE. That is what the
    v10 probe run showed (2026-12-11 14:44): ARMED->SAVE cycles
    at ~12.7/29.8/9.7 s intervals, consistent with DUT bursts,
    while the poller waited for TRIG/STOP and reported NO trigger.
    The v11 live run (SAVE -> fetch -> 0x50/0x17 waveform) is the
    confirmation that SAVE means acquisition-complete here.
    """
    if not reply:
        return "other"
    last = reply.strip().upper().split()[-1]
    if last.startswith("TRIG"):
        return "triggered"
    if last == "STOP":
        return "stopped"
    if last == "SAVE":
        return "acquired"
    return "other"


CAPTURE_WINDOW_CHOICES_US = (400, 1000, 2000, 50000, 100000)
CAPTURE_TARGET_DT_S = 0.64e-9


def capture_window_targets(window_us):
    """Horizontal targets for a user-selected capture window.

    Maintainer 2026-12-11 17:12: GUI capture-window choices are
    400 us (default), 1 ms and 2 ms; the backend parameter is
    run_live.py --window-us. Timebase is window / 10 divisions.
    Record length scales with the window so dt stays at the live
    0.64 ns sampling interval (400 us -> 625000 pts, the actual
    MSO46B record in the v15 live run; 1 ms -> 1562500;
    2 ms -> 3125000). HORizontal:RECOrdlength requires Manual
    mode (4-5-6 Programmer Manual p.659); cmd_setup_horizontal
    already sets Manual before writing it.
    """
    # v37.6: custom capture window (Maintainer 2026-12-30) -- any
    # integer us in 100..200000 (GUI enforces the per-protocol
    # range I2C <=10 ms / SMBus <=200 ms).
    if not isinstance(window_us, int) or isinstance(
            window_us, bool) or not 100 <= window_us <= 200000:
        raise ValueError(
            "window_us must be an integer in 100..200000, got %r"
            % (window_us,))
    window_s = window_us * 1e-6
    if window_us >= 50000:
        # SMBus long windows (v37): tTIMEOUT is 25-35 ms, so
        # stretch/timeout judgement needs a 50/100 ms capture.
        # Record target caps at 1.25 Mpts (dt 40/80 ns): the
        # long window judges ms-scale stretch/timeout, while
        # ns-scale timing items stay dt-limited and the
        # sampling-uncertainty note says so. Scope record caps
        # below the target degrade with the usual warning.
        return {
            "window_us": int(window_us),
            "timebase_s_per_div": window_us / 10000000.0,
            "record_length": 1250000,
            "target_dt_s": window_s / 1250000.0,
        }
    # Points cap 3.125M (the 2 ms target): wider custom
    # windows trade dt, recorded via target_dt_s, instead of
    # fetching unbounded records.
    record = min(int(round(window_s / CAPTURE_TARGET_DT_S)),
                 3125000)
    return {
        "window_us": int(window_us),
        "timebase_s_per_div": window_us / 10000000.0,
        "record_length": record,
        "target_dt_s": window_s / record,
    }


def _autoset_needs_reapply(rec, cap, min_window_s=400e-6,
                           target_dt_s=None,
                           target_record_length=None):
    """Compare post-Autoset readbacks (step_autoset's record) with
    the measurement needs. Returns [reasons] (empty = Autoset
    already meets the needs, no re-apply).

    Record rule (Maintainer' manual operation, scope_operation.txt
    2026-12-11 14:55-14:56, run-report §22): after Autoset the
    channel scale/offset are KEPT as Autoset left them (640/680
    mV/div, 2.32/2.17 V) — the flow never re-applies channels, so
    scale is not checked here at all. Only the horizontal setup is
    re-applied, and only when Autoset's result fails a measurement
    need:
      * capture window too short: 10 divisions x timebase must be
        >= the selected window (400 us by default; 1/2 ms when
        --window-us asks for a wider capture, e.g. to include
        STOP -> next START for tBUF). Autoset's 10 us/div
        (100 us window, live 2026-12-11) cannot hold a full
        transaction; the record shows Maintainer restoring the
        horizontal setup by hand after Autoset.
      * sampling interval too coarse: cap.sampling_warning (dt >
        150 ns leaves <2 samples on a 300 ns edge).
      * selected-window targets missed (live 2026-12-14, §36):
        when an explicit capture window is selected, Autoset
        leaving dt coarser than 110% of the 0.64 ns target or a
        record shorter than 90% of the window's target points
        also re-applies. The 150 ns criterion alone let a
        400 us run keep Autoset's 500000 pts / dt 0.800 ns
        (warning at fetch, coarser than the 625000 / 0.64 ns the
        same window had reached before) because 0.8 ns is far
        under 150 ns and the window was still 400 us. A scope
        record-length cap (2 ms target 3125000 > MSO46B cap
        2500000) re-applies once and stays degraded — recorded,
        not looped: step_reapply_setup runs step 4 exactly once.
    A readback that cannot be parsed counts as a reason — an
    unreadable setup is re-applied rather than trusted. Without
    explicit targets (legacy constructor) record length itself
    is not compared: a scope record-length cap is a
    degraded-but-runnable condition recorded by step 4 / step 10.
    """
    reasons = []
    tb = rec.get("timebase_s_per_div")
    if tb is None:
        reasons.append("timebase unreadable after Autoset")
    elif tb * 10 < min_window_s:
        reasons.append(
            "timebase %.3g s/div gives %.0f us window < %.0f us "
            "selected capture window"
            % (tb, tb * 10 * 1e6, min_window_s * 1e6))
    dt_s = rec.get("dt_s")
    if dt_s is None:
        reasons.append("samplerate unreadable after Autoset")
    else:
        warn = cap.sampling_warning(dt_s)
        if warn:
            reasons.append("sampling: " + warn)
        elif target_dt_s is not None and dt_s > 1.1 * target_dt_s:
            reasons.append(
                "dt %.3f ns after Autoset is coarser than the "
                "selected window's %.2f ns target"
                % (dt_s * 1e9, target_dt_s * 1e9))
    if target_record_length is not None:
        rl = rec.get("record_length")
        if rl is None:
            reasons.append(
                "record length unreadable after Autoset "
                "(selected window target %d pts)"
                % target_record_length)
        elif rl < 0.9 * target_record_length:
            reasons.append(
                "record length %d after Autoset is below the "
                "selected window's %d-point target"
                % (rl, target_record_length))
        elif rl > 1.25 * target_record_length:
            # v37.6: Autoset leaving a huge record (MSO58B
            # 12.5M pts at 2 ms) inflates fetch/measure/write
            # ~4x; re-apply horizontal to land near target.
            reasons.append(
                "record length %d after Autoset exceeds the "
                "selected window's %d-point target"
                % (rl, target_record_length))
    return reasons


# Scope-side temporary screenshot file (5 Series HardCopy example
# uses an absolute path, "C:/Temp.png", so the round-trip does not
# depend on FILESystem:CWD). Deleted from the instrument after the
# read-back, exactly as the example does.
SCOPE_SCREENSHOT_FILE = "C:/Temp.png"

# Scope-side WFM save target (Maintainer 2026-12-11 16:27, run-report
# §26). SAVe:WAVEform ALL appends the source to the filename
# (manual pp.1184-1185), so this creates Temp_ch1.WFM and
# Temp_ch2.WFM inside C:/Temp — the flow confirms the actual
# names via FILESystem:DIR? (manual p.622) instead of assuming
# case, and reads those exact names back.
SCOPE_WFM_DIR = "C:/Temp"
SCOPE_WFM_FILE = "C:/Temp/Temp.WFM"
SCOPE_WFM_CHANNEL_FILES = {1: "Temp_ch1.WFM", 2: "Temp_ch2.WFM"}


def _quoted_strings(reply):
    """All double-quoted strings in a reply, in order. Used for
    FILESystem:CWD? / DIR? replies, whose exact header form
    varies with HEADer/VERBose state (manual pp.621-622 examples
    show both bare and FILESYSTEM:DIR-prefixed forms)."""
    if not reply:
        return []
    return re.findall(r'"([^"]*)"', reply)


def _parse_scope_cwd(reply):
    names = _quoted_strings(reply)
    if names:
        return names[-1]
    text = (reply or "").strip()
    return text or None


def _unwrap_readfile_payload(raw):
    """FILESystem:READFile payload -> file bytes.

    The event-table readback arrived as raw text (G6-1), while
    other file reads may wrap the payload in an IEEE 488.2 block.
    Strip the block only when the unwrapped payload actually
    looks like a WFM file (or the raw bytes do not): a WFM file
    starts with a 2-byte endian marker + ":WFM#", never with
    '#', so this cannot corrupt a raw WFM payload.
    """
    if not isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw)
    if raw[:1] == b"#":
        try:
            payload, _ = parse_ieee488_block(bytes(raw))
        except ValueError:
            return bytes(raw)
        if payload[2:7] == b":WFM#" or raw[2:7] != b":WFM#":
            return payload
    return bytes(raw)


class ExecutionLog:
    """Per-step record: step, status, readbacks, errors, notes."""

    def __init__(self):
        self.steps = []

    def record(self, step, status, detail=None, readback=None):
        self.steps.append({"step": step, "status": status,
                           "detail": detail, "readback": readback})

    def to_dict(self):
        return {"steps": self.steps}

    def failed(self):
        return [s for s in self.steps if s["status"] == "failed"]


def _check_errors(session, log, step, errs=None, cmd=None):
    """After a step (or a single command): drain EVMsg? and check
    *ESR?. Any error stops the flow (invariant b).

    Pass errs= when the caller already drained (e.g. step 2 after
    *CLS): the drained message text is then preserved in the
    FlowError and the log instead of being consumed and lost.
    Reading *ESR? (inside check_esr) also clears the ESR bits, so
    an already-handled error cannot trip a later step's check.
    Pass cmd= to name the single command just written; a failure
    then points at that command instead of the whole step.

    BUGFIX 2026-12-11 (S1 step-3 EXE, run-report §18): the live
    failure read EVMsg?=[] with ESR=16 -- the error queue was empty
    at first drain although ESR showed EXE. The scope queues the
    message text asynchronously, so when the first drain is empty
    but ESR is non-zero, wait _ERROR_TEXT_RETRY_S and drain again
    before raising; the FlowError then carries the text instead of
    a bare "EVMsg?=[] ESR=16". (*ESR? does not clear the EVMsg?
    queue, so the retry drain can still retrieve the message.)
    """
    if errs is None:
        errs = session.drain_errors()
    # Informational system events (401 Power on etc., manual
    # System Event table; live_session.INFO_EVENT_CODES) never
    # fail a step (Maintainer 2026-12-23). Every error code and every
    # ESR error bit still does -- nothing else is swallowed.
    info, errs = split_event_messages(errs)
    esr = session.check_esr()
    if not errs and esr:
        time.sleep(_ERROR_TEXT_RETRY_S)
        info2, errs = split_event_messages(session.drain_errors())
        info += info2
    if errs or esr:
        detail = "EVMsg?=%r ESR=%s" % (errs, esr)
        if info:
            detail += " (info events ignored: %r)" % (info,)
        if cmd is not None:
            detail = "command %r failed: %s" % (cmd, detail)
        log.record(step, "failed", detail=detail)
        raise FlowError("step %s: instrument error %s" % (step, detail))
    return info


# Seconds to wait before re-reading EVMsg? when the first drain was
# empty but *ESR? shows an error (see _check_errors). Only spent on
# the error path, never on passing steps.
_ERROR_TEXT_RETRY_S = 0.3


def _is_termination_241(errs, esr):
    """True when the only error is event 241 on a TERmination
    write: every drained message carries code 241 and the ESR
    error bits are exactly EXE (0x10). That combination means the
    scope reports the termination as hardware-fixed (manual
    p.468: available arguments depend on the attached accessories;
    error 241 is "Hardware missing", manual p.1772) -- the value
    is invalid for the attached hardware, not a flow bug. Anything
    else (empty queue, another code, another ESR bit) is a real
    failure and must stay fatal."""
    if not errs or esr != 0x10:
        return False
    return all(m.split(",", 1)[0].strip() == "241" for m in errs)


def _write_all(session, cmds):
    for c in cmds:
        session.write(c)


class Stage1Flow:
    """Stage 1 minimal live loop: connect -> setup -> single acquire
    -> fetch waveform -> (caller runs measure()) -> disconnect."""

    def __init__(self, session, capability, vdd=5.0, mode="Fm",
                 record_length=250000, timebase_s_per_div=40e-6,
                 trigger="edge", timeout_s=60.0,
                 decode_threshold_v=None, fetch_mode="curve",
                 chunk_points=None, on_progress=None,
                 bus_address7=0x50, bus_data=(0x17,), bus_address10=None,
                 bus_direction="NOCARE",
                 wfm_outdir=None, wfm_stem=None, window_us=None,
                 trigger_condition=None,
                 channel_bandwidth="full",
                 thresholds_v=None, bus_address_pattern=None,
                 include_rw_bit=False):
        self.s = session
        self.cap = capability
        self.vdd = vdd
        self.mode = mode
        # Capture window (Maintainer 2026-12-11 17:12, run-report §29):
        # an explicit window_us (run_live.py --window-us, default
        # 400) is authoritative — timebase and record-length
        # targets derive from it at dt 0.64 ns. window_us=None is
        # the legacy constructor path (offline harness / Stage 2):
        # the caller's record_length/timebase stand exactly as
        # before, so golden comparisons are untouched; the window
        # is then whatever the timebase implies (40 us/div ->
        # 400 us).
        if window_us is not None:
            targets = capture_window_targets(window_us)
            self.window_us = targets["window_us"]
            self.window_target_record_length = \
                targets["record_length"]
            self.window_target_dt_s = targets["target_dt_s"]
            self.record_length = targets["record_length"]
            self.timebase = targets["timebase_s_per_div"]
        else:
            self.window_us = int(round(
                timebase_s_per_div * 10 * 1e6))
            self.window_target_record_length = None
            self.window_target_dt_s = CAPTURE_TARGET_DT_S
            self.record_length = record_length
            self.timebase = timebase_s_per_div
        self.trigger = trigger          # "edge" | "start" | "bus"
        # GUI trigger condition (manual p.1638 seven conditions;
        # Maintainer GUI ruling: blank Address/Data fields are NOT
        # written into the trigger, both blank -> STARt — the GUI
        # model resolves the effective condition before here).
        # When set, the bus path runs with exactly this condition;
        # bus_address7/bus_data may be None (field left blank).
        if trigger_condition is not None:
            if trigger_condition not in I2C_TRIGGER_CONDITIONS:
                raise ValueError("unknown trigger_condition %r"
                                 % (trigger_condition,))
            self.trigger = "bus"
        self.trigger_condition = trigger_condition
        # Channel bandwidth limit (Maintainer 2026-12-23): "full"
        # (default, no limit) or "20mhz", both channels alike.
        if channel_bandwidth not in CHANNEL_BANDWIDTHS:
            raise ValueError(
                "channel_bandwidth must be one of %s, got %r"
                % (CHANNEL_BANDWIDTHS, channel_bandwidth))
        self.channel_bandwidth = channel_bandwidth
        self.timeout_s = timeout_s
        self.decode_threshold_v = decode_threshold_v
        # SMBus fixed thresholds (v37): (VIL, VIH) absolute
        # volts; None = I2C 0.3/0.7 x VDD exactly as before.
        self.thresholds_v = thresholds_v
        # Bus trigger target (S1 default: address 0x50 + data 0x17,
        # Maintainer 2026-12-11; CLI --bus-address / --bus-data override).
        self.bus_address7 = bus_address7
        self.bus_address10 = bus_address10
        # v37.10 wildcard trigger mask (binary 0/1/X) and
        # Include R/W decode display (app note p.4/p.5).
        self.bus_address_pattern = bus_address_pattern
        self.include_rw_bit = bool(include_rw_bit)
        self.bus_data = (tuple(bus_data)
                         if bus_data is not None else None)
        self.bus_direction = bus_direction
        # fetch_mode: "curve" (VISA CURVe?; the REAL S1 default
        # since Maintainer 2026-12-11 16:53 — efficiency first — and
        # the offline-harness default so golden comparisons stay
        # on the verified path) or "wfm" (SAVe:WAVEform ALL +
        # READFile, retained option via run_live.py --fetch wfm).
        self.fetch_mode = fetch_mode
        # WFM route outputs: PC directory + stem for
        # <stem>_ch1.WFM / <stem>_ch2.WFM. run_live.py passes the
        # same stem finish_live_run uses for result/JSON, so one
        # live run's files share one timestamped stem.
        self.wfm_outdir = wfm_outdir
        self.wfm_stem = wfm_stem
        self.waveform_files = []
        # chunk_points / on_progress: curvequery-style chunked
        # CURVe? download with progress feedback (None = the
        # original single-read path). Passed through to
        # fetch_both_channels in step10_fetch.
        self.chunk_points = chunk_points
        self.on_progress = on_progress
        self.log = ExecutionLog()
        self.live_meta = {}
        # v37.5 segment timing (Maintainer 2026-12-30): flow-level
        # segments wrapping the existing fetch timing_s detail.
        self.timing = TimingRecorder()

    # -- step 0: connect (session already open by caller) -------------
    def step0_connect(self):
        # HEADer 0 (MDO SimplePlot example sets `header 0`): make
        # every query reply a bare value, deterministically, whatever
        # the instrument's previous HEADer state was. Our parsers
        # (WFMOutpre? key/value, TRIGger:STATE?, float() readbacks)
        # all expect bare replies; with HEADer ON the replies carry
        # a ":WFMOUTPRE:..." / ":TRIGGER:STATE ..." prefix. Live
        # evidence (MSO46B FV 2.28.19) is that this instrument
        # already answers bare, but the explicit write removes the
        # dependence on instrument state.
        self.s.write("HEADer 0")
        # Drain the event queue at connect (Maintainer 2026-12-23,
        # MDO34 acceptance): stale events from a previous session
        # (e.g. 113 Undefined header + 420 Query UNTERMINATED from
        # an old LICense:LIST? probe, 401 Power on) must not fail
        # step 0.5-default-setup of THIS run. They are recorded
        # in live_meta and the log, not silently swallowed; any
        # error raised by this run's own commands from step 0.5
        # on is still fatal via _check_errors. Reading *ESR?
        # clears the stale error bits (ESR=36 = CME+QYE on the
        # MDO34) so they cannot trip a later step either.
        stale = self.s.drain_errors()
        stale_esr = self.s.check_esr()
        self.live_meta["connect_event_drain"] = {
            "events": stale, "esr_error_bits": stale_esr}
        # Connection path / fallback into the FLOW log (Verifier L1,
        # 2026-12-23): connect_with_fallback records the actual
        # protocol/resource, every attempt and any fallback
        # reason on session.connection_info, but the session
        # transcript (sess.log) is in-memory only and never
        # reaches an output file. Copying it here puts it in
        # live_meta["connection"] AND the ExecutionLog, both of
        # which write_live_outputs persists to
        # <stem>_measurements.json (live_meta + execution_log),
        # so "fallback 明示於 log" is checkable after the run
        # on every entry path (GUI held session, GUI fresh
        # connect, CLI --host/--resource) without each caller
        # remembering to copy it. Callers that also assign
        # live_meta["connection"] write the same dict.
        conn = getattr(self.s, "connection_info", None)
        conn_detail = ""
        if conn:
            self.live_meta["connection"] = conn
            conn_detail = ("; connected via %s (%s)%s"
                           % (conn.get("protocol"),
                              conn.get("actual_resource"),
                              "; FALLBACK: "
                              + str(conn.get("fallback_reason"))
                              if conn.get("fallback") else ""))
        self.log.record(
            "0-connect", "done",
            detail="resource opened by caller; HEADer 0 set; "
            "event queue drained at connect: %r (ESR error "
            "bits %s)%s" % (stale, stale_esr, conn_detail),
            readback={"connection": conn} if conn else None)
        if conn and conn.get("fallback"):
            self.log.record(
                "0-connect", "degraded",
                detail="FALLBACK: %s (actual %s %s; attempts %r)"
                % (conn.get("fallback_reason"),
                   conn.get("protocol"),
                   conn.get("actual_resource"),
                   conn.get("attempts")))

    # -- step 0.5: default setup (Maintainer 2026-12-11, run-report §21) --
    def step_default_setup(self):
        # *RST first, before any setup: S1 now starts from a known
        # factory-default state (Maintainer' sequence step 1), so a stale
        # trigger, scale, or bus setup from a previous session
        # cannot leak into the measurement. *OPC? waits for the
        # reset to complete before the flow touches anything else.
        # HEADer 0 is re-written after *RST: *RST resets the
        # programmable settings, which includes the HEADer state,
        # and the flow's parsers depend on bare replies (step 0's
        # HEADer 0 alone would not survive the reset).
        # REVERSAL of run-report §13.2 ("live 流程不重置儀器，避免
        # 清掉用戶設定") by Maintainer 2026-12-11 14:14.
        self.s.write(cmd_default_setup())
        self.s.query("*OPC?")
        self.s.write("HEADer 0")
        self.log.record("0.5-default-setup", "done",
                        detail="*RST sent, *OPC? returned, HEADer 0 "
                        "re-written; instrument at factory defaults "
                        "(programmable-interface settings only, "
                        "manual p.1166)")
        _check_errors(self.s, self.log, "0.5-default-setup")

    # -- step 1: identify + capability check --------------------------
    def step1_identify(self):
        # Licence is NOT queried on any model (Maintainer 2026-12-23):
        # LICense:LIST? does not exist on the 3 Series MDO (113
        # Undefined header + 420 Query UNTERMINATED, MDO34
        # acceptance). Capability is decided by the W0' Bus
        # trigger trial; licence state is recorded as unknown.
        try:
            idn = self.s.query("*IDN?")
            sr = self.s.query("ACQuire:MAXSamplerate?")
        except Exception as e:
            self.log.record("1-identify", "failed", detail=str(e))
            raise FlowError("step 1: identification queries failed: %s" % e)
        try:
            self.cap.identify(idn, max_samplerate=float(sr))
        except UnknownModelError as e:
            self.log.record("1-identify", "failed", detail=str(e))
            # User-facing refusal verbatim (Chinese, model named);
            # no internal step prefix (Verifier F1-UX).
            raise FlowError(str(e))
        self.live_meta.update({
            "model": self.cap.model, "firmware": self.cap.firmware,
            "serial": self.cap.serial,
            "licence_status": "unknown",
            "licenses_raw": None,
            "licenses": [],
            "max_samplerate": self.cap.max_samplerate,
            "verification_status":
                self.cap.verification_status,
            "model_verified_live":
                self.cap.verification_status == "verified",
        })
        if self.cap.verification_status == "unverified":
            # Known manual family, not yet live-verified:
            # run anyway, label everywhere (Maintainer 2026-12-23).
            self.log.record(
                "1-identify", "degraded",
                detail=t('acquisition.model_s_not_yet_verified_on_real') % self.cap.model)
        self.log.record("1-identify", "done",
                        detail="licence not queried (ignored by "
                        "ruling); capability by W0' functional "
                        "trial, licence source unknown",
                        readback={"idn": idn,
                                  "max_samplerate": sr})
        # Probe check (MSO 2 has no probe SCPI — skip and note).
        if self.cap.model_entry()["probe_query"]:
            p1 = self.s.query(cmd_probe_id(1))
            p2 = self.s.query(cmd_probe_id(2))
            self.cap.probe_ch1, self.cap.probe_ch2 = p1, p2
            self.live_meta.update({"probe_ch1": p1, "probe_ch2": p2})
            if "TPP1000" not in (p1 + p2):
                self.log.record("1-identify", "degraded",
                                detail="probe is not TPP1000 (%r/%r); "
                                "VDD scaling may be affected" % (p1, p2))
        else:
            self.log.record("1-identify", "done",
                            detail="probe model not verifiable by SCPI "
                            "on %s; confirm manually" % self.cap.model)

    # -- step 2: state cleanup -----------------------------------------
    def step2_cleanup(self):
        # *CLS (first command of cmd_clear_state) clears the error
        # queue and the ESR error bits, so anything drained after it
        # was caused by THIS step's own commands and is fatal — it is
        # not "pre-existing". BUGFIX 2026-12-11 (run-report §17): the
        # old code logged drained errors as "pre-existing errors
        # noted, not fatal" and then failed in _check_errors on the
        # still-set ESR bit, with the message text already consumed —
        # the traceback showed only "EVMsg?=[] ESR=32" and hid which
        # command caused it. The drained text is now passed into
        # _check_errors so it survives into the FlowError and the log.
        _write_all(self.s, cmd_clear_state(model=self.cap.model))
        errs = self.s.drain_errors()
        _check_errors(self.s, self.log, "2-cleanup", errs=errs)
        self.log.record("2-cleanup", "done")

    # -- steps 3-5: channel / horizontal / reference levels -----------
    def _write_termination(self, ch, cmd):
        """Write one CH<x>:TERmination command, tolerating exactly
        error 241 (run-report §20). Returns the live_meta record
        for the channel: {"mode": "written", "value_ohm": 1.0e6}
        when the write is accepted, or {"mode": "skipped-241",
        "readback": <raw>, "readback_ohm": <float>} when the scope
        rejects it as hardware-fixed. Any other error is fatal
        (same message format as _check_errors, naming the command).

        The check mirrors _check_errors, including the §18 retry
        (empty first drain + non-zero ESR -> settle 0.3 s, drain
        again), because the 241 text is queued asynchronously too.
        *ESR? is read by check_esr(), which clears the bits, so a
        tolerated 241 cannot trip a later step's check.
        """
        self.s.write(cmd)
        _info, errs = split_event_messages(self.s.drain_errors())
        esr = self.s.check_esr()
        if not errs and esr:
            time.sleep(_ERROR_TEXT_RETRY_S)
            _info, errs = split_event_messages(
                self.s.drain_errors())
        if not errs and not esr:
            return {"mode": "written", "value_ohm": 1.0e6}
        if _is_termination_241(errs, esr):
            rb = self.s.query(cmd_termination_query(ch))
            try:
                rb_ohm = float(rb)
            except (TypeError, ValueError):
                rb_ohm = None
            self.log.record(
                "3-channels", "degraded",
                detail="CH%d: TERmination write rejected with 241 "
                "(hardware-fixed termination, EVMsg?=%r); "
                "continuing with readback %s"
                % (ch, errs, rb))
            return {"mode": "skipped-241", "readback": rb,
                    "readback_ohm": rb_ohm}
        detail = "EVMsg?=%r ESR=%s" % (errs, esr)
        self.log.record("3-channels", "failed",
                        detail="command %r failed: %s" % (cmd, detail))
        raise FlowError("step 3-channels: instrument error "
                        "command %r failed: %s" % (cmd, detail))

    # -- channel bandwidth (Maintainer 2026-12-23) ----------------------
    def _bandwidth_matches(self, hz):
        """Readback criterion for the requested bandwidth.

        20mhz: realized value within +/-10% of 20.0000E+06 Hz.
        The manual calls the query reply the *approximate*
        realized bandwidth and geometrically rounds the request
        to an available step; available steps are geometrically
        spaced far wider than 10% (20/50/100/200 MHz ...), so
        +/-10% accepts the realized-value approximation while
        rejecting a neighbouring step and a wrong-unit write
        that landed on full bandwidth. full: realized value
        must be clearly above the 20 MHz limit (>1.1x), i.e.
        limiting really is off; the exact full value is
        model/probe dependent and is recorded, not judged.
        """
        if hz is None:
            return False
        if self.channel_bandwidth == "20mhz":
            return abs(hz - BANDWIDTH_20MHZ_HZ) \
                <= 0.10 * BANDWIDTH_20MHZ_HZ
        return hz > 1.1 * BANDWIDTH_20MHZ_HZ

    def _write_channel_bandwidth(self, ch, step):
        """Write CH<x>:BANdwidth for the requested choice, check
        the error queue (a rejection is fatal and names the
        command), read BANdwidth? back and verify the realized
        value. A mismatch is an explicit FlowError -- never a
        silent downgrade to another bandwidth. Returns the
        live_meta record for the channel."""
        cmd = cmd_channel_bandwidth(ch, self.channel_bandwidth,
                                    model=self.cap.model)
        self.s.write(cmd)
        _check_errors(self.s, self.log, step, cmd=cmd)
        raw = self.s.query(cmd_channel_bandwidth_query(ch))
        try:
            hz = float(str(raw).strip().split()[-1])
        except (TypeError, ValueError, IndexError):
            hz = None
        if not self._bandwidth_matches(hz):
            want = ("20 MHz (readback ~20.0000E+06 Hz)"
                    if self.channel_bandwidth == "20mhz"
                    else "full bandwidth (no 20 MHz limit)")
            detail = ("CH%d bandwidth: requested %s, wrote %r, "
                      "BANdwidth? read back %r -- realized "
                      "bandwidth does not match; not silently "
                      "downgrading" % (ch, want, cmd, raw))
            self.log.record(step, "failed", detail=detail)
            raise FlowError("step %s: %s" % (step, detail))
        return {"requested": self.channel_bandwidth,
                "readback_raw": raw, "readback_hz": hz}

    def step3_channels(self):
        # Per-command checking (run-report §18): the v7 S1 failure
        # was "step 3-channels: EVMsg?=[] ESR=16" for a batch of 10
        # writes -- nothing said which command raised EXE. Each
        # command is now checked right after it is written, so a
        # failure names the command (and, via the _check_errors
        # retry, its EVMsg? text).
        #
        # Termination (run-report §20, probe-INDEPENDENT by Maintainer
        # 2026-12-11 11:48): the TERmination write is always tried;
        # only error 241 is tolerated (see _write_termination).
        # Rationale: (a) trying preserves the intended setup -- on
        # hardware where 1 MOhm is settable the write succeeds and
        # the channel IS at 1 MOhm, while skipping unconditionally
        # would leave whatever a previous session left (e.g. 50
        # Ohm) with no correction; (b) no probe query is involved,
        # so it works on MSO 2, which HAS the TERmination command
        # (manual p.2-197, same accessory note) but NO probe SCPI
        # at all -- a PRObe:ID? branch would fail there; (c) the
        # instrument itself is the authority: 241 is its own
        # statement that the value is invalid for the attached
        # hardware. Never gate the skip on "readback == 1 MOhm":
        # the live readback with TPP1000 attached is 250 kOhm.
        term = {}
        bw = {}
        notes = []
        for ch in (1, 2):
            # Maintainer' S1 sequence step 2: enable the channel display.
            # *RST (step 0.5) leaves CH2 off; the fetch preflight
            # treats display-off as "no data" (warning-only) and
            # the user sees nothing on screen — so the flow turns
            # both channels on explicitly and reads the state back
            # (invariant a: every write with a query form is read
            # back and compared).
            self.s.write(cmd_channel_enable(ch, model=self.cap.model))
            disp = self.s.query(cmd_channel_enable_query(
                ch, model=self.cap.model))
            if disp.strip() not in ("1", "ON"):
                self.log.record("3-channels", "failed",
                                detail="CH%d display did not turn on "
                                "(STATE?=%r)" % (ch, disp))
                raise FlowError("step 3-channels: CH%d display did "
                                "not turn on (STATE?=%r)" % (ch, disp))
            for c in cmd_setup_channel(
                    ch, self.vdd, scale_v_per_div=1.0,
                    offset_v=self.vdd / 2,
                    bandwidth=self.channel_bandwidth,
                    model=self.cap.model):
                if ":TERmination " in c:
                    term["CH%d" % ch] = self._write_termination(ch, c)
                    rec = term["CH%d" % ch]
                    if rec["mode"] == "written":
                        notes.append("CH%d termination 1.0E6 written"
                                     % ch)
                    else:
                        notes.append(
                            "CH%d termination write rejected with "
                            "241, readback %s"
                            % (ch, rec["readback"]))
                elif ":BANdwidth " in c:
                    bw["CH%d" % ch] = \
                        self._write_channel_bandwidth(
                            ch, "3-channels")
                    notes.append(
                        "CH%d bandwidth %s (readback %s Hz)"
                        % (ch, self.channel_bandwidth,
                           bw["CH%d" % ch]["readback_raw"]))
                else:
                    self.s.write(c)
                    _check_errors(self.s, self.log, "3-channels",
                                  cmd=c)
        self.live_meta["termination"] = term
        self.live_meta["channel_bandwidth"] = {
            "requested": self.channel_bandwidth,
            "ch1": bw.get("CH1"), "ch2": bw.get("CH2")}
        self.log.record("3-channels", "done",
                        detail="CH1=SCL CH2=SDA, DC, 1 V/div, "
                        "offset %.2f V; %s"
                        % (self.vdd / 2, "; ".join(notes)))

    def _record_capture_window(self, record_length, samplerate_hz,
                               source):
        """Record horizontal readbacks against the capture-window
        target (run-report §29). Returns a warning string or None.

        A scope whose record-length cap is below the target does
        NOT stop the flow: the wider window still captures more
        time, only dt gets coarser. The shortfall is recorded in
        live_meta["capture_window"] (actual record length / dt /
        degraded flag + warning) and surfaced on stdout by
        finish_live_run; measurement proceeds. "Clearly below"
        means actual points < 90% of target or actual dt > 110%
        of the 0.64 ns target — small readback rounding is not a
        degradation. Legacy constructor path (window_us=None)
        records the readbacks but never degrades: its requested
        record length is the caller's, not a window target.
        """
        dt_s = (1.0 / samplerate_hz) if samplerate_hz else None
        target_rl = self.window_target_record_length
        degraded = False
        warning = None
        if target_rl is not None:
            short = (record_length is not None
                     and record_length < 0.9 * target_rl)
            coarse = (dt_s is not None
                      and dt_s > 1.1 * self.window_target_dt_s)
            degraded = bool(short or coarse)
            if degraded:
                warning = (
                    "capture window %d us: scope record length %s "
                    "is below the %d-point target for dt 0.64 ns; "
                    "actual dt %.3f ns (coarser than target) — "
                    "measurement continues"
                    % (self.window_us, record_length, target_rl,
                       dt_s * 1e9 if dt_s else float("nan")))
        self.live_meta["capture_window"] = {
            "requested_window_us": self.window_us,
            "target_timebase_s_per_div": self.timebase,
            "target_record_length": target_rl,
            "target_dt_ns": self.window_target_dt_s * 1e9,
            "actual_record_length": record_length,
            "actual_samplerate_hz": samplerate_hz,
            "actual_dt_ns": dt_s * 1e9 if dt_s else None,
            "degraded": degraded,
            "warning": warning,
            "readback_source": source,
        }
        return warning

    def step4_horizontal(self):
        _write_all(self.s, cmd_setup_horizontal(
            self.record_length, self.timebase, model=self.cap.model))
        rl = self.s.query("HORizontal:RECOrdlength?")
        sr = self.s.query("HORizontal:SAMPLERate?")
        rl_i = int(float(rl))
        sr_f = float(sr)
        # Verify-and-retry once (live 2026-12-14, §36): switching
        # capture windows must land record length on the selected
        # window's target (400 us -> 625000, 1 ms -> 1562500,
        # 2 ms -> 3125000 capped). If the first write sequence
        # read back short/coarse (scope quantized against the
        # previous window's samplerate), rewrite scale + record
        # length at the final timebase and read again. A genuine
        # record-length cap still reads back degraded after the
        # retry — recorded as before, never looped.
        retried = False
        if self.window_target_record_length is not None:
            short = rl_i < 0.9 * self.window_target_record_length
            over = rl_i > 1.25 * self.window_target_record_length
            coarse = (1.0 / sr_f) > 1.1 * self.window_target_dt_s
            if short or coarse or over:
                retried = True
                _write_all(self.s, cmd_setup_horizontal(
                    self.record_length, self.timebase,
                    model=self.cap.model))
                rl = self.s.query("HORizontal:RECOrdlength?")
                sr = self.s.query("HORizontal:SAMPLERate?")
                rl_i = int(float(rl))
                sr_f = float(sr)
        self.live_meta["horizontal_retry"] = retried
        self.live_meta.update({"record_length": rl_i,
                               "samplerate_hz": sr_f,
                               "timebase_s_per_div": self.timebase})
        dt = 1.0 / sr_f
        self.live_meta["dt_ns"] = dt * 1e9
        window_warn = self._record_capture_window(
            rl_i, sr_f, "step4-horizontal")
        warn = self.cap.sampling_warning(dt)
        detail = "; ".join(w for w in (warn, window_warn) if w) or \
            "record_length=%s samplerate=%s" % (rl, sr)
        self.log.record("4-horizontal",
                        "done" if not (warn or window_warn)
                        else "degraded",
                        detail=detail,
                        readback={"record_length": rl,
                                  "samplerate": sr})
        _check_errors(self.s, self.log, "4-horizontal")

    def step5_ref_levels(self):
        """Write the scope's built-in measurement reference levels
        (0.3/0.7 x VDD). NOT called by the Stage 1 run(): the
        engine thresholds the fetched waveform in Python at
        0.3/0.7 x VDD and never reads the scope's ref levels, and
        Maintainer' recorded manual operation (scope_operation.txt
        2026-12-11) leaves them at defaults (TYPE SAME, +/-1.0 V,
        PERCENT TENNINETY) — S1 follows the record. Kept for the
        Stage 2 run_full(): its step-11 built-in cross-check reads
        the scope's own measurements (RISETIME/FALLTIME etc.),
        whose thresholds come from these levels, so the cross-check
        needs them aligned with the engine's 0.3/0.7 x VDD. Step 11
        is a cross-check only, never a judgment. Open question for
        Stage 2 verification: the flow sets ABSOLUTE values but
        never sets METHOD ABSOLUTE (record shows METHOD PERCENT) —
        whether the scope's rise/fall measurements actually use the
        written absolute levels is unverified live (run-report
        §22)."""
        # MDO3 ref levels are one global pair (manual
        # pp.434-437): write once, not per channel.
        channels = (1,) if (self.cap.model or "").startswith(
            "MDO3") else (1, 2)
        for ch in channels:
            _write_all(self.s, cmd_setup_ref_levels(
                ch, self.vdd, model=self.cap.model,
                levels_v=self.thresholds_v))
        low_v, high_v = (self.thresholds_v
                         if self.thresholds_v is not None
                         else (0.3 * self.vdd, 0.7 * self.vdd))
        self.live_meta["ref_levels"] = {
            "vdd": self.vdd, "low_v": low_v, "high_v": high_v}
        self.log.record("5-ref-levels", "done",
                        detail="measurement levels = %.2f/%.2f V"
                        % (low_v, high_v))
        _check_errors(self.s, self.log, "5-ref-levels")

    # -- step 6: bus decode setup (Stage 1: set up, not yet read back) --
    def step6_decode(self):
        thr = (self.decode_threshold_v if self.decode_threshold_v
               is not None else decode_threshold(self.vdd))
        _write_all(self.s, cmd_setup_i2c_decode(
            vdd=self.vdd, threshold=thr, model=self.cap.model,
            include_rw=self.include_rw_bit))
        self.live_meta["decode_threshold_v"] = thr
        self.log.record("6-decode", "done",
                        detail="BUS B1 I2C, CH1=SCL CH2=SDA, threshold "
                        "%.2f V (0.5 x VDD, separate from 0.3/0.7 "
                        "measurement levels)" % thr)
        _check_errors(self.s, self.log, "6-decode")

    def _bus_trigger_cmds(self):
        """Command set for the configured bus trigger. With a GUI
        trigger_condition, ADDRess/DATa/ADDRANDDATA write only the
        fields the user filled (blank = not written); plain
        conditions write no address/data at all. Without a
        condition, the legacy S1 Address+Data set stands."""
        cond = self.trigger_condition
        if cond is None:
            return cmd_setup_i2c_trigger(
                address7=self.bus_address7,
                address10=self.bus_address10,
                address_pattern=self.bus_address_pattern,
                data=list(self.bus_data) if self.bus_data else None,
                direction=self.bus_direction,
                model=self.cap.model)
        if cond in ("ADDRess", "DATa", "ADDRANDDATA"):
            return cmd_setup_i2c_trigger(
                address7=(self.bus_address7
                          if cond != "DATa" else None),
                address10=(self.bus_address10
                           if cond != "DATa" else None),
                address_pattern=(self.bus_address_pattern
                                 if cond != "DATa" else None),
                data=(list(self.bus_data)
                      if cond != "ADDRess" and self.bus_data
                      else None),
                direction=self.bus_direction,
                model=self.cap.model)
        return cmd_setup_i2c_condition_trigger(
            cond, model=self.cap.model)

    def _bus_trigger_detail(self):
        cond = self.trigger_condition
        if cond is None:
            return ("Bus Address/Data trigger 0x%02X + %s"
                    % (self.bus_address7,
                       " ".join("%02X" % b
                                for b in (self.bus_data or ()))))
        parts = ["Bus trigger condition %s" % cond]
        if cond != "DATa" and self.bus_address7 is not None:
            parts.append("address 0x%02X" % self.bus_address7)
        if cond != "DATa" and self.bus_address10 is not None:
            parts.append("address 0x%03X (10-bit)"
                         % self.bus_address10)
        if cond != "DATa" and self.bus_address_pattern:
            parts.append("address pattern %s"
                         % self.bus_address_pattern)
        if cond != "ADDRess" and self.bus_data:
            parts.append("data %s" % " ".join(
                "%02X" % b for b in self.bus_data))
        return " ".join(parts)

    # -- W0': G2 functional verification (Stage 1 bus path) ------------
    def step_w0prime(self):
        """Same verification as Stage2Flow.step_w0prime, for the
        Stage 1 bus path: try the Bus trigger setup on the
        instrument and read the error queue. Stage 1 has no
        self.stage2 dict, so the report lands in live_meta only.
        Called from run() before step7_trigger when trigger ==
        "bus". A failed W0' leaves bus_trigger False, and
        step7_trigger_bus then raises the gate FlowError — never a
        silent downgrade to EDGE."""
        # W0' trial needs a known address+data even when the user
        # trigger is a plain condition or a blank field: the trial
        # proves Bus-trigger capability, it is not the user trigger.
        rep = verify_bus_trigger_functional(
            self.s, self.cap,
            address7=(self.bus_address7
                      if self.bus_address7 is not None else 0x50),
            data=list(self.bus_data) if self.bus_data else [0x17],
            direction=self.bus_direction)
        self.log.record("W0'-g2", rep["w0prime"], detail=rep["note"])
        self.live_meta["bus_trigger"] = rep["bus_trigger"]
        self.live_meta["trigger_license_source"] = \
            rep["trigger_license_source"]
        self.live_meta["w0prime"] = rep["w0prime"]
        return rep

    # -- step 7: trigger (EDGE / START / BUS) --------------------------
    def step7_trigger(self):
        if self.trigger == "bus":
            # Maintainer 2026-12-11 (run-report §21): S1 triggers on
            # the Bus Address/Data condition (0x50 + 0x17). W0'
            # has already run in run(); step7_trigger_bus enforces
            # the gate again (unknown or False -> FlowError, never
            # a silent EDGE fallback).
            self.step7_trigger_bus(address7=self.bus_address7,
                                   data=(list(self.bus_data)
                                         if self.bus_data else None),
                                   direction=self.bus_direction,
                                   condition=self.trigger_condition)
            # Level readback, retained from the §21 edge work: the
            # Bus trigger itself has no independent level, but the
            # A-trigger level setting persists — record what it is
            # (Autoset may change it; step_autoset re-reads it).
            level_raw = self.s.query(cmd_trigger_level_query(1))
            try:
                level_v = float(level_raw)
            except (TypeError, ValueError):
                level_v = None
            self.live_meta["trigger_level_raw"] = level_raw
            self.live_meta["trigger"]["level_v"] = level_v
            self.log.record("7-trigger", "done",
                            detail="%s (W0' %s); trigger level "
                            "CH1 = %s V"
                            % (self._bus_trigger_detail(),
                               self.live_meta.get("w0prime"), level_v))
            _check_errors(self.s, self.log, "7-trigger")
            return
        # Trigger level (run-report §21): S1 v9 set up EDGE/START
        # but never wrote TRIGger:A:LEVel, so the level was the
        # instrument's residual value (2.32 V on Maintainer' scope) and
        # step 8 then timed out with no record of what the level
        # was. Read it back here and keep it in live_meta — the
        # level is part of the trigger condition, not an assumption.
        # Bus/START trigger has no independent level (instrument.py
        # §trigger note), so the level is None on that path.
        level_v = None
        if self.trigger == "start":
            _write_all(self.s, cmd_setup_start_trigger(
                model=self.cap.model))
            how = "BUS START condition"
        else:
            _write_all(self.s, cmd_setup_edge_trigger(ch=1, slope="RISe"))
            how = "EDGE CH1 rising"
            level_raw = self.s.query(cmd_trigger_level_query(1))
            try:
                level_v = float(level_raw)
            except (TypeError, ValueError):
                level_v = None
            self.live_meta["trigger_level_raw"] = level_raw
        self.live_meta["trigger"] = {"type": self.trigger, "detail": how,
                                     "level_v": level_v}
        self.log.record("7-trigger", "done",
                        detail="Stage 1 trigger: %s (Bus Address/Data "
                        "trigger is Stage 2, gated by G2 functional "
                        "verification); trigger level CH1 = %s V"
                        % (how, level_v))
        _check_errors(self.s, self.log, "7-trigger")

    # -- step 7b: Autoset + verify (Maintainer 2026-12-11, §21) -------------
    def step_autoset(self):
        """Run AUTOSet EXECute, then VERIFY what it left behind and
        correct what it broke. Autoset adjusts vertical scale,
        horizontal scale, and the trigger level to the live signal
        — and it is also the step that establishes a sane trigger
        level, closing the gap that left S1 v9 with a residual
        2.32 V level and a step-8 timeout.

        What is checked here (all readbacks land in
        live_meta["autoset"]):
          * trigger type still BUS (when trigger == "bus"): if
            Autoset replaced it with EDGE, the bus trigger setup
            is re-written and the type re-read; if it is STILL
            not BUS the flow stops — a silently wrong trigger
            type would acquire the wrong transaction.
          * bus decode thresholds (2.5 V) unchanged: if moved,
            the decode setup is re-written and re-read.
          * scale / timebase / record length / dt: compared by
            _autoset_needs_reapply (the caller re-applies the
            explicit setup in step_reapply_setup when needed).
        Autoset is therefore a starting point the flow corrects,
        never a blind trust — the §13.2 objection (autoset would
        disturb the measurement conditions) is answered by
        verification + re-application, not by ignoring autoset.
        """
        self.s.write(cmd_autoset_execute())
        self.s.query("*OPC?")

        def _f(raw):
            try:
                return float(raw)
            except (TypeError, ValueError):
                return None

        trig_type = (self.s.query(cmd_trigger_type_query())
                     .strip().upper().split()[-1])
        level_v = _f(self.s.query(cmd_trigger_level_query(1)))
        thr = {line: _f(self.s.query(
            cmd_bus_threshold_query("B1", line,
                                    model=self.cap.model)))
            for line in ("CLOCk", "DATa")}
        scale = {ch: _f(self.s.query(cmd_channel_scale_query(ch)))
                 for ch in (1, 2)}
        tb = _f(self.s.query(cmd_horizontal_scale_query()))
        rl_raw = self.s.query("HORizontal:RECOrdlength?")
        sr = _f(self.s.query(cmd_horizontal_samplerate_query()))
        try:
            rl = int(float(rl_raw))
        except (TypeError, ValueError):
            rl = None
        rec = {"trigger_type": trig_type, "level_v": level_v,
               "thresholds_v": thr, "scale": scale,
               "timebase_s_per_div": tb, "record_length": rl,
               "samplerate_hz": sr,
               "dt_s": (1.0 / sr) if sr else None,
               "trigger_reapplied": False,
               "thresholds_reapplied": False}
        self.live_meta["autoset"] = rec
        # Trigger-type guard (bus path only): Autoset must not
        # silently replace the Bus trigger Maintainer asked for.
        if self.trigger == "bus" and trig_type != "BUS":
            _write_all(self.s, self._bus_trigger_cmds())
            trig_type = (self.s.query(cmd_trigger_type_query())
                         .strip().upper().split()[-1])
            rec["trigger_type_after_autoset"] = rec["trigger_type"]
            rec["trigger_type"] = trig_type
            rec["trigger_reapplied"] = True
            if trig_type != "BUS":
                self.log.record("7b-autoset", "failed",
                                detail="Autoset changed the trigger "
                                "type to %s and re-applying the Bus "
                                "trigger did not restore BUS "
                                "(TYPe?=%r)"
                                % (rec["trigger_type_after_autoset"],
                                   trig_type))
                raise FlowError(
                    "step 7b-autoset: Autoset replaced the Bus "
                    "trigger with %s; re-applying the Bus trigger "
                    "setup did not restore BUS (TYPe?=%r) — the "
                    "acquisition would trigger on the wrong "
                    "condition"
                    % (rec["trigger_type_after_autoset"], trig_type))
        # Bus-threshold guard: the Bus trigger uses the decode
        # thresholds; if Autoset moved them, the trigger condition
        # moved with them — re-apply the decode setup.
        expected_thr = (self.decode_threshold_v
                        if self.decode_threshold_v is not None
                        else decode_threshold(self.vdd))
        if any(t is None or abs(t - expected_thr) / expected_thr > 0.01
               for t in thr.values()):
            _write_all(self.s, cmd_setup_i2c_decode(
                vdd=self.vdd,
                threshold=self.decode_threshold_v, model=self.cap.model))
            rec["thresholds_v"] = {
                line: _f(self.s.query(
                    cmd_bus_threshold_query("B1", line,
                                    model=self.cap.model)))
                for line in ("CLOCk", "DATa")}
            rec["thresholds_reapplied"] = True
        # Bandwidth guard: the selected limit is a measurement
        # condition, so verify Autoset left it as requested and
        # re-apply (with readback verification) if it moved.
        bw_now = {}
        for ch in (1, 2):
            raw = self.s.query(cmd_channel_bandwidth_query(ch))
            try:
                bw_now[ch] = float(str(raw).strip().split()[-1])
            except (TypeError, ValueError, IndexError):
                bw_now[ch] = None
        rec["bandwidth_hz"] = bw_now
        rec["bandwidth_reapplied"] = False
        if any(not self._bandwidth_matches(bw_now[ch])
               for ch in (1, 2)):
            for ch in (1, 2):
                rec_bw = self._write_channel_bandwidth(
                    ch, "7b-autoset")
                bw_now[ch] = rec_bw["readback_hz"]
                self.live_meta["channel_bandwidth"][
                    "ch%d" % ch] = rec_bw
            rec["bandwidth_reapplied"] = True
        self.log.record("7b-autoset", "done",
                        detail="AUTOSet EXECute done (*OPC? returned); "
                        "trigger type=%s, level CH1=%s V, bus "
                        "thresholds=%s, scale=%s, timebase=%s s/div, "
                        "record length=%s, dt=%s ns"
                        % (trig_type, level_v, rec["thresholds_v"],
                           scale, tb, rl,
                           rec["dt_s"] * 1e9 if rec["dt_s"] else None))
        _check_errors(self.s, self.log, "7b-autoset")
        return rec

    # -- step 7c: re-apply explicit setup after Autoset -----------------
    def step_reapply_setup(self, reasons):
        """Re-apply the explicit HORIZONTAL setup after Autoset
        (run-report §22). Called only when step_autoset's readbacks
        fail _autoset_needs_reapply (window too short or dt too
        coarse). Only step4_horizontal is re-run: Maintainer' recorded
        manual operation keeps Autoset's channel scale/offset
        (640/680 mV/div, 2.32/2.17 V) and restores only the
        timebase/record length by hand — channels are never
        re-applied after Autoset. The re-applied targets are the
        selected capture window's (run-report §29: 400 us default
        40 us/div + 625000 pts at dt 0.64 ns; 1/2 ms scale both).
        The log keeps
        the step name 7c-reapply so the post-Autoset pass stays
        distinguishable from the first pass."""
        self.step4_horizontal()
        self.log.record("7c-reapply", "done",
                        detail="re-applied horizontal setup after "
                        "Autoset: %s (channels kept as Autoset left "
                        "them)" % "; ".join(reasons))

    def step7_trigger_bus(self, address7=None, data=None,
                          direction="NOCARE", condition=None):
        """Stage 2 entry point — NOT called by Stage 1. Enforces the
        G2 gate: bus_trigger must be True, otherwise FlowError (never
        silently fall back and pretend the target was triggered)."""
        if self.cap.trigger_mode() != "bus":
            raise FlowError(
                "Bus trigger is %s (mode=%s): Address/Data trigger "
                "is not available. Use EDGE/START fallback; the GUI "
                "must show this option as unavailable."
                % (self.cap.bus_trigger, self.cap.trigger_mode()))
        if condition is not None:
            _write_all(self.s, self._bus_trigger_cmds())
        else:
            _write_all(self.s, cmd_setup_i2c_trigger(
                address7=address7, data=data, direction=direction,
                model=self.cap.model))
        self.live_meta["trigger"] = {
            "type": "bus", "condition": condition,
            "address7": address7, "data": data,
            "address_pattern": self.bus_address_pattern,
            "direction": direction}
        self.log.record("7-trigger-bus", "done",
                        detail="%s (address=%s data=%s)"
                        % (self._bus_trigger_detail(), address7, data))
        _check_errors(self.s, self.log, "7-trigger-bus")

    # -- step 8: single acquisition ------------------------------------
    def step8_acquire(self):
        self.s.write(cmd_acquire_run())
        deadline = time.time() + self.timeout_s
        state = None
        states_seen = []
        n_polls = 0
        while time.time() < deadline:
            state = self.s.query(cmd_trigger_state())
            n_polls += 1
            if state not in states_seen:
                states_seen.append(state)
            if parse_trigger_state(state) in ("triggered", "stopped",
                                            "acquired"):
                break
            time.sleep(0.05)
        else:
            # Timeout (run-report §21): the S1 v9 failure reported
            # only "not triggered within 10 s" — no record of what
            # the scope was actually doing (READY? AUTO? stuck?).
            # Record the last polled state, its parsed form, and
            # every distinct state seen, in the log AND live_meta,
            # and put the last state in the FlowError itself: a
            # timeout with last state READY means "waiting for a
            # burst that never came" (raise --timeout), while a
            # state that never leaves AUTO points at the trigger
            # condition/level instead.
            parsed = parse_trigger_state(state)
            self.live_meta["acquire_timeout"] = {
                "timeout_s": self.timeout_s,
                "last_trigger_state": state,
                "last_trigger_state_parsed": parsed,
                "states_seen": states_seen,
                "n_polls": n_polls,
            }
            self.log.record("8-acquire", "failed",
                            detail="timeout after %.0f s waiting for "
                            "trigger; last TRIGger:STATE?=%r (parsed "
                            "%s), states seen: %s, polls=%d; no "
                            "waveform taken, old data is NOT reused"
                            % (self.timeout_s, state, parsed,
                               states_seen, n_polls))
            raise FlowError("step 8: not triggered within %.0f s — "
                            "last TRIGger:STATE? was %r (parsed: %s); "
                            "check wiring, trigger condition, and that "
                            "the DUT is transmitting"
                            % (self.timeout_s, state, parsed))
        self.s.query("*OPC?")
        # Capture completion time (Maintainer 2026-12-14 HTML point 3):
        # local time with UTC offset, recorded the moment the single
        # acquisition is known complete — the HTML header shows it
        # as 擷取時間. Offline run_full strips it (a test-double run
        # time is not a capture time).
        self.live_meta["capture_time"] = datetime.now().astimezone(
            ).isoformat(timespec="seconds")
        self.log.record("8-acquire", "done",
                        detail="trigger state=%r" % state)
        _check_errors(self.s, self.log, "8-acquire")

    # -- step 10: waveform fetch ----------------------------------------
    def step10_fetch(self):
        step_t0 = time.perf_counter()
        # Read back the ACTUAL horizontal state at fetch time and
        # record it in live_meta: the scope may hold a different
        # record length / sample rate than the flow asked for (S1
        # v11, run-report §23: asked 250000 pts, scope holds
        # 625000 @ 1.5625 GS/s after Autoset — step 4's readback is
        # from before Autoset and step 7c only re-runs step 4 when
        # the window/dt fails). The fetch itself is driven by the
        # preamble's NR_PT (waveform_fetch), so either value works;
        # the readback here is what lets a later run explain which
        # record length the measurement actually used.
        rl_actual = sr_actual = None
        try:
            rl_actual = int(float(self.s.query(
                "HORizontal:RECOrdlength?")))
        except (TypeError, ValueError):
            pass
        try:
            sr_actual = float(self.s.query(
                "HORizontal:SAMPLERate?"))
        except (TypeError, ValueError):
            pass
        timing = {"readback_s": time.perf_counter() - step_t0}
        self.live_meta["fetch"] = {
            "record_length_readback": rl_actual,
            "samplerate_hz_readback": sr_actual,
            "timing_s": timing}
        # Final horizontal readback wins for capture_window: Autoset
        # may have changed record length/samplerate after step 4
        # without triggering a re-apply (window still selected, dt
        # still <= 150 ns), and a record-length cap shortfall must
        # reflect the record actually fetched (run-report §29).
        if rl_actual is not None and sr_actual:
            self._record_capture_window(
                rl_actual, sr_actual, "step10-fetch")
            # Top-level readbacks follow the fetch-time actuals
            # too (v30): HTML/GUI capture text reads
            # record_length / samplerate_hz / dt_ns, and a capped
            # record (MSO24: 500000 pts, dt 0.8 ns at 400 us)
            # must not be presented with step 4's earlier values
            # if Autoset changed them after step 4.
            self.live_meta.update({
                "record_length": rl_actual,
                "samplerate_hz": sr_actual,
                "dt_ns": 1e9 / sr_actual})
        if self.fetch_mode == "wfm":
            if (self.cap.model or "").startswith("MDO3"):
                # MDO3 SAVe:WAVEform ALL writes ISF files
                # (FILEFormat INTERNal, manual pp.578-584),
                # not the .WFM pair this route parses.
                # Refuse explicitly; CURVe? is the MDO path.
                raise FlowError(
                    "step 10: WFM fetch route is not available "
                    "on %s (MDO3 saves ISF, not WFM); use the "
                    "default CURVe? fetch" % self.cap.model)
            return self._step10_fetch_wfm(
                rl_actual, sr_actual, step_t0, timing)
        rl = self.live_meta.get("record_length", self.record_length)
        sr = sr_actual or self.live_meta.get("samplerate_hz")
        fetch_path = "curve"
        t, ch, pre, warnings = fetch_both_channels(
            self.s, rl, sr, self.chunk_points, self.on_progress,
            timing=timing, model=self.cap.model)
        self.live_meta["fetch_path"] = fetch_path
        self.live_meta["fetch"]["preamble_nr_pt"] = {
            ch: pre[ch]["NR_PT"] for ch in pre}
        self.live_meta["fetch"]["n_points"] = len(t)
        for w in warnings:
            self.log.record("10-fetch", "degraded", detail=w)
        self.log.record("10-fetch", "done",
                        detail="CH1+CH2 fetched via %s, n=%d points "
                        "(requested %d, scope record length readback "
                        "%s, preamble NR_PT %s), dt=%.1f ns"
                        % (fetch_path, len(t), rl, rl_actual,
                           self.live_meta["fetch"]["preamble_nr_pt"],
                           float(np_median_dt(t)) * 1e9))
        _check_errors(self.s, self.log, "10-fetch")
        timing["total_s"] = time.perf_counter() - step_t0
        return t, ch

    # -- step 10 (WFM route): save on scope, read files back ----------
    def _step10_fetch_wfm(self, rl_actual, sr_actual, step_t0,
                          timing):
        """WFM file route (Maintainer 2026-12-11 16:27, run-report §26).

        SAVe:WAVEform:GATing NONe (full record, manual p.1186) ->
        SAVe:WAVEform ALL,"C:/Temp/Temp.WFM" (pp.1184-1185; ALL
        writes Temp_ch1.WFM / Temp_ch2.WFM, one file per displayed
        waveform) -> *OPC? -> FILESystem:DIR? confirms the actual
        filenames -> FILESystem:READFile each file to the PC as
        <stem>_ch1.WFM / <stem>_ch2.WFM -> delete the scope temp
        files -> parse with tm_data_types (wfm_isf.read_wfm).

        The PC files are written BEFORE parsing, so a parser or
        dependency failure never loses the capture: the FlowError
        names the saved paths. C:/Temp is created if needed
        (MKDir, manual p.623; an "already exists" error is
        tolerated only because CWD+DIR? then verifies the
        directory), stale Temp_ch*.WFM from a previous run are
        deleted before saving so DIR? confirmation cannot be
        fooled by old files, and the original FILESystem:CWD is
        restored afterwards.
        """
        if not self.wfm_outdir or not self.wfm_stem:
            raise FlowError(
                "step 10: fetch_mode='wfm' needs wfm_outdir and "
                "wfm_stem (PC destination for <stem>_ch1.WFM / "
                "<stem>_ch2.WFM); run_live.py passes both")
        setup_t0 = time.perf_counter()
        os.makedirs(self.wfm_outdir, exist_ok=True)
        pc_paths = {ch: os.path.join(
            self.wfm_outdir, "%s_ch%d.WFM" % (self.wfm_stem, ch))
            for ch in (1, 2)}
        scope_actual = {}
        pc_saved = {}
        pc_bytes = {}
        pc_sha256 = {}
        original_cwd = None
        cleanup_t0 = None
        try:
            original_cwd = _parse_scope_cwd(
                self.s.query(cmd_filesystem_cwd_query()))
            # Ensure C:/Temp exists. MKDir on an existing directory
            # errors on the scope; that alone is not fatal — the
            # CWD + DIR? below is the verification. Any other
            # MKDir failure (no such drive, permission) surfaces
            # there as a fatal CWD/DIR error.
            self.s.write(cmd_filesystem_mkdir(SCOPE_WFM_DIR))
            _info, errs = split_event_messages(
                self.s.drain_errors())
            esr = self.s.check_esr()
            if errs or esr:
                self.log.record(
                    "10-fetch", "degraded",
                    detail="FILESystem:MKDir %r reported EVMsg?=%r "
                    "ESR=%s (expected if the directory already "
                    "exists); verifying via CWD + DIR?"
                    % (SCOPE_WFM_DIR, errs, esr))
            self.s.write(cmd_filesystem_cwd(SCOPE_WFM_DIR))
            _check_errors(self.s, self.log, "10-fetch")
            listing = _quoted_strings(
                self.s.query(cmd_filesystem_dir_query()))
            expected = {name.lower(): ch for ch, name in
                        SCOPE_WFM_CHANNEL_FILES.items()}
            for name in listing:
                if name.lower() in expected:
                    self.s.write(cmd_delete_file(
                        SCOPE_WFM_DIR + "/" + name))
                    _check_errors(self.s, self.log, "10-fetch")
            self.s.write(cmd_save_waveform_gating("NONe"))
            _check_errors(self.s, self.log, "10-fetch")
            timing["scope_setup_s"] = (
                time.perf_counter() - setup_t0)
            save_t0 = time.perf_counter()
            self.s.write(cmd_save_waveform_all(SCOPE_WFM_FILE))
            # Two ~1.25 MB files at 625000 pts: give the save a
            # full minute before calling it a timeout.
            self.s.wait_opc(timeout_s=60.0)
            _check_errors(self.s, self.log, "10-fetch")
            listing = _quoted_strings(
                self.s.query(cmd_filesystem_dir_query()))
            actual_by_lower = {name.lower(): name for name in listing}
            missing = [SCOPE_WFM_CHANNEL_FILES[ch] for ch in (1, 2)
                       if SCOPE_WFM_CHANNEL_FILES[ch].lower()
                       not in actual_by_lower]
            if missing:
                self.log.record(
                    "10-fetch", "failed",
                    detail="SAVe:WAVEform ALL did not produce %s; "
                    "%s listing: %r" % (missing, SCOPE_WFM_DIR,
                                         listing))
                raise FlowError(
                    "step 10: SAVe:WAVEform ALL did not produce %s "
                    "in %s (listing: %r); CH1/CH2 must be displayed "
                    "to be saved (manual p.1184)"
                    % (missing, SCOPE_WFM_DIR, listing))
            scope_actual = {
                ch: actual_by_lower[
                    SCOPE_WFM_CHANNEL_FILES[ch].lower()]
                for ch in (1, 2)}
            timing["scope_save_s"] = time.perf_counter() - save_t0
            extra = [name for name in listing
                     if name.lower().startswith("temp_")
                     and name not in scope_actual.values()]
            # READFile timeout scaled by expected size: WFM holds
            # ~2 bytes/sample + header; budget 4 bytes/sample with
            # a 30 s floor (625000 pts -> ~2.5 MB budget).
            expected_bytes = max(
                2 * 1024 * 1024,
                int(rl_actual or self.record_length) * 4)
            read_timeout = max(30.0,
                               timeout_for_bytes(expected_bytes))
            readfile_t0 = time.perf_counter()
            for ch in (1, 2):
                scope_path = SCOPE_WFM_DIR + "/" + scope_actual[ch]
                raw = self.s.query_binary(
                    cmd_read_file(scope_path),
                    timeout_s=read_timeout)
                payload = _unwrap_readfile_payload(raw)
                if not payload:
                    raise FlowError(
                        "step 10: FILESystem:READFile %r returned "
                        "0 bytes" % scope_path)
                part = pc_paths[ch] + ".part"
                with open(part, "wb") as f:
                    f.write(payload)
                os.replace(part, pc_paths[ch])
                pc_saved[ch] = pc_paths[ch]
                pc_bytes[ch] = len(payload)
                pc_sha256[ch] = hashlib.sha256(payload).hexdigest()
            _check_errors(self.s, self.log, "10-fetch")
            timing["readfile_s"] = (
                time.perf_counter() - readfile_t0)
            cleanup_t0 = time.perf_counter()
            # Delete scope temp files. The capture is already safe
            # on the PC, so a cleanup failure is degraded, never a
            # measurement failure; the next run deletes stale
            # Temp_ch*.WFM before saving anyway.
            for ch in (1, 2):
                scope_path = SCOPE_WFM_DIR + "/" + scope_actual[ch]
                self.s.write(cmd_delete_file(scope_path))
                _info, errs = split_event_messages(
                    self.s.drain_errors())
                esr = self.s.check_esr()
                if errs or esr:
                    self.log.record(
                        "10-fetch", "degraded",
                        detail="scope temp file %r not deleted "
                        "(EVMsg?=%r ESR=%s); PC copy is safe"
                        % (scope_path, errs, esr))
        except FlowError:
            raise
        except Exception as e:
            self.log.record("10-fetch", "failed", detail=str(e))
            raise FlowError(
                "step 10: WFM fetch failed: %s; PC files saved so "
                "far: %s" % (e, [pc_saved[ch] for ch in sorted(
                    pc_saved)] or "none"))
        finally:
            if original_cwd:
                try:
                    self.s.write(cmd_filesystem_cwd(original_cwd))
                    _info, errs = split_event_messages(
                        self.s.drain_errors())
                    esr = self.s.check_esr()
                    if errs or esr:
                        self.log.record(
                            "10-fetch", "degraded",
                            detail="FILESystem:CWD not restored to "
                            "%r (EVMsg?=%r ESR=%s)"
                            % (original_cwd, errs, esr))
                except Exception as e:
                    self.log.record(
                        "10-fetch", "degraded",
                        detail="FILESystem:CWD restore to %r failed: "
                        "%s" % (original_cwd, e))
            if cleanup_t0 is not None:
                timing["scope_cleanup_s"] = (
                    time.perf_counter() - cleanup_t0)
        self.waveform_files = [pc_saved[1], pc_saved[2]]
        self.live_meta["fetch"].update({
            "scope_dir": SCOPE_WFM_DIR,
            "scope_save_file": SCOPE_WFM_FILE,
            "scope_files": {ch: scope_actual[ch] for ch in (1, 2)},
            "pc_files": {ch: os.path.basename(pc_saved[ch])
                         for ch in (1, 2)},
            "pc_file_bytes": pc_bytes,
            "pc_file_sha256": pc_sha256,
            "gating": "NONe",
        })
        if extra:
            self.live_meta["fetch"]["extra_scope_files"] = extra
        parse_t0 = time.perf_counter()
        # Parse AFTER the PC files are safe. A real MSO46B WFM has
        # never been validated (D-4): failure here must be loud
        # and must name the saved files, never silent.
        try:
            t1, v1 = read_wfm(pc_saved[1])
            t2, v2 = read_wfm(pc_saved[2])
            if len(t1) != len(t2):
                raise UnsupportedFormatError(
                    "CH1/CH2 point counts differ (%d vs %d)"
                    % (len(t1), len(t2)))
            dt = float(np_median_dt(t1)) if len(t1) > 1 else 0.0
            if len(t1) > 1:
                import numpy as np
                skew = float(np.max(np.abs(
                    np.asarray(t1, dtype=float)
                    - np.asarray(t2, dtype=float))))
                if skew > max(1e-12, dt * 1e-6):
                    raise UnsupportedFormatError(
                        "CH1/CH2 time axes differ (max skew %.3g s, "
                        "dt %.3g s)" % (skew, dt))
        except Exception as e:
            timing["parse_s"] = time.perf_counter() - parse_t0
            timing["total_s"] = time.perf_counter() - step_t0
            self.live_meta["fetch_path"] = "wfm"
            self.log.record(
                "10-fetch", "failed",
                detail="WFM files saved to PC (%s, %s) but parsing "
                "failed: %s" % (pc_saved[1], pc_saved[2], e))
            raise FlowError(
                "step 10: WFM files saved to PC at %s and %s, but "
                "parsing failed: %s; measurement not run — fix "
                "the parser/dependency, then measure the saved "
                "files (the capture is not lost)"
                % (pc_saved[1], pc_saved[2], e))
        timing["parse_s"] = time.perf_counter() - parse_t0
        warnings = []
        if rl_actual and len(t1) != rl_actual:
            warnings.append(
                "parsed %d points, scope record length readback "
                "was %d" % (len(t1), rl_actual))
        if sr_actual and dt and abs(dt * sr_actual - 1.0) > 0.01:
            warnings.append(
                "parsed dt %.4g s does not match samplerate "
                "readback %.6g Hz" % (dt, sr_actual))
        self.live_meta["fetch_path"] = "wfm"
        self.live_meta["fetch"]["n_points"] = len(t1)
        self.live_meta["fetch"]["parsed_dt_s"] = dt
        for w in warnings:
            self.log.record("10-fetch", "degraded", detail=w)
        self.log.record(
            "10-fetch", "done",
            detail="CH1+CH2 saved on scope as %s/%s (GATing NONe), "
            "read back to %s (%d bytes) / %s (%d bytes), scope "
            "temp files deleted, parsed n=%d points, dt=%.1f ns"
            % (scope_actual[1], scope_actual[2],
               pc_saved[1], pc_bytes[1], pc_saved[2], pc_bytes[2],
               len(t1), dt * 1e9))
        timing["total_s"] = time.perf_counter() - step_t0
        return t1, {1: v1, 2: v2}


    # -- step 13: disconnect --------------------------------------------
    def step13_disconnect(self):
        try:
            self.s.write(cmd_acquire_stop())
        finally:
            self.s.close()
        self.log.record("13-disconnect", "done")

    # -- full Stage 1 run ------------------------------------------------
    def run(self):
        """Run steps 0-8 + 10, then return (t, {1,2}) for measure().
        Step 13 is the caller's responsibility (finally block).

        Order (Maintainer 2026-12-11, run-report §21/§22; identify
        moved before default setup, Verifier F1-UX 2026-12-23, so an
        unsupported model is refused BEFORE *RST can reset it):
        identify -> default setup -> cleanup -> channels
        (+enable) -> horizontal -> decode -> [W0' if bus]
        -> trigger -> Autoset -> conditional horizontal
        re-apply -> acquire -> fetch.
        Step 5 (scope measurement reference levels) is NOT run
        here: the engine thresholds the fetched waveform in Python
        at 0.3/0.7 x VDD and never reads the scope's ref levels,
        and Maintainer' recorded manual operation leaves them at
        defaults (TYPE SAME, +/-1.0 V, TENNINETY) — see
        step5_ref_levels. Horizontal targets come from the
        selected capture window (run-report §29; CLI default
        400 us = 40 us/div + 625000 pts, dt 0.64 ns).
        """
        with self.timing.segment("scope_setup"):
            self.step0_connect()
            # Identify/model check BEFORE *RST (Verifier F1-UX): an
            # unsupported model must not be reset first.
            self.step1_identify()
            self.step_default_setup()
            self.step2_cleanup()
            self.step3_channels()
            self.step4_horizontal()
            self.step6_decode()
            if self.trigger == "bus":
                self.step_w0prime()
            self.step7_trigger()
        with self.timing.segment("auto_set"):
            rec = self.step_autoset()
        reasons = _autoset_needs_reapply(
            rec, self.cap, min_window_s=self.window_us * 1e-6,
            target_dt_s=(self.window_target_dt_s
                         if self.window_target_record_length
                         is not None else None),
            target_record_length=self.window_target_record_length)
        if reasons:
            self.live_meta["autoset"]["reapply_reasons"] = reasons
            with self.timing.segment("reapply_setup"):
                self.step_reapply_setup(reasons)
        with self.timing.segment("trigger_wait"):
            self.step8_acquire()
        with self.timing.segment("fetch"):
            return self.step10_fetch()


def np_median_dt(t):
    import numpy as np
    return float(np.median(np.diff(t)))


class Stage2Flow(Stage1Flow):
    """Stage 2 (decode/trigger) + Stage 3 (traceability/decode
    table/HTML report) live flow (design §2.2 steps 0-13).

    Order (measure sits between fetch and the post-measurement
    steps, because steps 9b/11/12 all need Python results):
      0-6  as Stage 1
      W0'  G2 functional verification (BEFORE any trigger setup)
      7    Bus trigger if W0' passed; EDGE trigger + Python search
           if W0' failed (degraded — BUS START needs the Bus
           trigger type too); FlowError if W0' never ran
      8    single acquisition
      9a   event-table fetch + schema discovery + parse
      10   waveform fetch
      --   measure() with the UNCHANGED Phase 1 engine
      9b   event-table cross-check against Python classification
      11   built-in measurement cross-check (medians only, never
           a judgment)
      12   cursors on worst instances + screenshot + setup save
      --   Stage 3: packetize, traceability, decode table, HTML
      13   disconnect

    Invariant (b) still applies to setup/acquire/fetch steps. Steps
    9/11/12 are documentation/cross-check steps: a failure there is
    recorded as "degraded" and never invalidates the measurement —
    the measurement values always follow the waveform (Python) side.
    """

    def __init__(self, session, capability, vdd=5.0, mode="Fm",
                 record_length=250000, timebase_s_per_div=40e-6,
                 trigger="bus", timeout_s=60.0,
                 decode_threshold_v=None, bus_address7=0x50,
                 bus_data=(0x17,), bus_direction="NOCARE",
                 fetch_mode="curve", chunk_points=None,
                 on_progress=None, wfm_outdir=None, wfm_stem=None,
                 window_us=None, bus_address10=None,
                 channel_bandwidth="full",
                 bus_address_pattern=None, include_rw_bit=False):
        super().__init__(session, capability, vdd=vdd, mode=mode,
                         record_length=record_length,
                         timebase_s_per_div=timebase_s_per_div,
                         trigger=trigger, timeout_s=timeout_s,
                         decode_threshold_v=decode_threshold_v,
                         bus_address7=bus_address7, bus_data=bus_data,
                         bus_address10=bus_address10,
                         bus_direction=bus_direction,
                         fetch_mode=fetch_mode,
                         chunk_points=chunk_points,
                         on_progress=on_progress,
                         wfm_outdir=wfm_outdir, wfm_stem=wfm_stem,
                         window_us=window_us,
                         channel_bandwidth=channel_bandwidth,
                         bus_address_pattern=bus_address_pattern,
                         include_rw_bit=include_rw_bit)
        self.stage2 = {"w0prime": None, "event_table": None,
                       "builtin": None, "cursors": None}
        self.outdir = None

    # -- W0': G2 functional verification (before trigger) --------------
    def step_w0prime(self):
        # W0' trial needs a known address+data even when the user
        # trigger is a plain condition or a blank field: the trial
        # proves Bus-trigger capability, it is not the user trigger.
        rep = verify_bus_trigger_functional(
            self.s, self.cap,
            address7=(self.bus_address7
                      if self.bus_address7 is not None else 0x50),
            data=list(self.bus_data) if self.bus_data else [0x17],
            direction=self.bus_direction)
        self.stage2["w0prime"] = rep
        self.log.record("W0'-g2", rep["w0prime"], detail=rep["note"])
        self.live_meta["bus_trigger"] = rep["bus_trigger"]
        self.live_meta["trigger_license_source"] = \
            rep["trigger_license_source"]
        return rep

    # -- step 7 (override): Bus trigger, degraded, or blocked ---------
    def step7_trigger(self):
        if self.trigger == "bus":
            mode, reason = degraded_trigger_plan(self.cap)
            if mode == "blocked":
                raise FlowError(
                    "Bus trigger availability is unknown: run W0' "
                    "functional verification first; do not configure "
                    "any trigger before that.")
            if mode == "degraded":
                # EDGE, not BUS START: START trigger is itself a Bus
                # trigger type (TRIGger:A:TYPe BUS), so an instrument
                # without Bus trigger rejects it too. EDGE on CH1
                # needs no option; Python finds the transactions.
                _write_all(self.s, cmd_setup_edge_trigger(
                    ch=1, slope="RISe"))
                self.live_meta["trigger"] = {
                    "type": "edge",
                    "detail": "degraded: " + reason}
                self.log.record("7-trigger", "degraded", detail=reason)
                _check_errors(self.s, self.log, "7-trigger")
                return
            self.step7_trigger_bus(address7=self.bus_address7,
                                   data=(list(self.bus_data)
                                         if self.bus_data else None),
                                   direction=self.bus_direction,
                                   condition=self.trigger_condition)
            return
        super().step7_trigger()

    # -- step 9a: event-table fetch + parse -----------------------------
    def step9_event_table(self):
        try:
            text = event_table.fetch_event_table(
                self.s, model=self.cap.model)
        except Exception as e:
            self.stage2["event_table"] = {
                "status": "unavailable",
                "note": "event table fetch failed (%s); measurement "
                        "continues without scope-decode cross-check" % e}
            self.log.record("9-event-table", "degraded",
                            detail="fetch failed: %s" % e)
            return None
        if self.outdir:
            with open(os.path.join(
                    self.outdir, "event_table_raw.csv"), "w", encoding="utf-8") as f:
                f.write(text)
        try:
            schema = event_table.discover_schema_text(text)
            events = event_table.parse_event_table_text(
                text, schema["mapping"])
        except Exception as e:
            self.stage2["event_table"] = {
                "status": "unparseable",
                "note": "event table fetched but cannot be parsed "
                        "(%s); raw text saved as event_table_raw.csv; "
                        "mapping must be fixed by hand, never guessed"
                        % e}
            self.log.record("9-event-table", "degraded",
                            detail="parse failed: %s" % e)
            return None
        self.stage2["event_table"] = {
            "status": "fetched", "schema": schema, "events": events,
            "n_events": len(events),
            "unresolved": schema.get("unresolved", [])}
        self.log.record("9-event-table", "done",
                        detail="%d events parsed; unresolved columns: "
                        "%s" % (len(events),
                                schema.get("unresolved") or "none"))
        return events

    # -- step 9b: event-table cross-check (after measure) --------------
    def step9_cross_check(self, detail):
        ev = self.stage2.get("event_table") or {}
        events = ev.get("events")
        if not events:
            return {"status": "skipped",
                    "note": "no event table to cross-check"}
        report = event_table.cross_check(events, detail)
        report["status"] = ("match" if report["bytes_match"]
                            and report["boundaries_match"]
                            else "mismatch")
        self.stage2["event_table"]["cross_check"] = report
        self.log.record("9-cross-check", "done" if report["status"] == "match" else "degraded",
                        detail="python %d bytes vs scope %d bytes, "
                        "bytes_match=%s boundaries_match=%s; "
                        "mismatches: %s"
                        % (report["python_bytes"], report["scope_bytes"],
                           report["bytes_match"],
                           report["boundaries_match"],
                           "; ".join(report["mismatches"]) or "none"))
        return report

    # -- step 11: built-in measurement cross-check ---------------------
    def step11_builtin(self, results):
        cmds, slot_map = builtin_check.setup_commands(
            model=self.cap.model)
        try:
            _write_all(self.s, cmds)
            _check_errors(self.s, self.log, "11-builtin-setup")
        except Exception as e:
            self.stage2["builtin"] = {
                "status": "error",
                "note": "built-in measurement setup failed (%s); "
                        "cross-check skipped, measurement unaffected"
                        % e}
            self.log.record("11-builtin", "degraded", detail=str(e))
            return self.stage2["builtin"]
        py_values = builtin_check.python_values(results)
        scope_values = {}
        for slot in sorted(slot_map):
            mtype = slot_map[slot]
            key = builtin_check.TYPE_TO_PYTHON[mtype]
            try:
                raw = self.s.query(
                    builtin_check.read_query(
                        slot, model=self.cap.model))
                scope_values[key] = float(raw)
            except Exception as e:
                # A rejected measurement type is recorded and skipped,
                # never a flow failure (design §1.4).
                scope_values[key] = None
                self.log.record("11-builtin", "degraded",
                                detail="%s (slot %d) rejected by the "
                                "instrument (%s); skipped" % (mtype, slot, e))
        dt_ns = self.live_meta.get("dt_ns")
        report = builtin_check.compare(
            scope_values, py_values, dt_ns or 0.0,
            slots=[(slot, slot_map[slot],
                    builtin_check.TYPE_TO_PYTHON[slot_map[slot]])
                   for slot in sorted(slot_map)])
        report["status"] = ("match" if report["n_flagged"] == 0
                            and report["n_error"] == 0 else "flagged")
        self.stage2["builtin"] = report
        self.log.record("11-builtin", "done" if report["status"] == "match" else "degraded",
                        detail="%d match / %d flagged / %d error "
                        "(tolerance 2*dt=%.1f ns; FREQUENCY compared "
                        "in the period domain)"
                        % (report["n_match"], report["n_flagged"],
                           report["n_error"], 2.0 * (dt_ns or 0.0)))
        return report

    # -- step 12: cursors + screenshot ----------------------------------
    def step12_cursors(self, results, detail, zoom_pngs):
        recs = []
        for item in results:
            rep = cursors.cursor_commands_for_item(
                item, results[item].get("worst"), self.vdd,
                model=self.cap.model)
            if not rep["commands"]:
                recs.append({"item": item, "status": "skipped",
                             "note": rep["note"]})
                continue
            try:
                _write_all(self.s, rep["commands"])
                _check_errors(self.s, self.log, "12-cursors-%s" % item)
                readbacks = {}
                for q in rep["readbacks"]:
                    readbacks[q] = self.s.query(q)
                recs.append({"item": item, "status": "done",
                             "verification": rep["verification"],
                             "readbacks": readbacks,
                             "note": rep["note"]})
            except Exception as e:
                # Cursor failure is documentation failure, not a
                # measurement failure: record the G5 fallback and
                # continue with the next item.
                recs.append({"item": item, "status": "degraded",
                             "verification": rep["verification"],
                             "note": "cursor write failed (%s); "
                             "fallback commands (BPosition + DELTa?) "
                             "recorded, not yet sent: %s"
                             % (e, rep["fallback"])})
        # Screenshot round-trip (5 Series HardCopy example pattern):
        # SAVe:IMAGe to instrument disk -> *OPC? (wait for the write)
        # -> FILESystem:READFile back to the PC -> FILESystem:DELEte
        # the instrument temp file. Previously only the SAVe:IMAGe
        # write was sent, so the screenshot never reached the PC.
        # A screenshot failure is documentation failure, never a
        # measurement failure: record degraded and continue.
        shot = {"status": "skipped", "scope_file": SCOPE_SCREENSHOT_FILE,
                "local_path": None, "bytes": 0, "note": ""}
        try:
            _write_all(self.s, cmd_save_image_setup(
                model=self.cap.model))
            self.s.write(cmd_save_image(SCOPE_SCREENSHOT_FILE))
            self.s.write(cmd_save_setup("LIVE_SETUP.set"))
            self.s.query("*OPC?")
            local_png = os.path.join(self.outdir, "scope_screenshot.png")
            n_bytes = cursors.fetch_scope_image(
                self.s, SCOPE_SCREENSHOT_FILE, local_png)
            shot.update({"status": "done", "local_path": local_png,
                         "bytes": n_bytes})
            self.s.write(cmd_delete_file(SCOPE_SCREENSHOT_FILE))
            self.log.record("12-cursors-screenshot", "done",
                            detail="cursors set on worst instances; "
                            "scope screenshot read back to %s (%d bytes), "
                            "instrument temp file deleted "
                            "(G5-fallback: VBArs:APOSition write accepted "
                            "live 2026-12-11, WAVEform readbacks are the "
                            "9.91E+37 sentinel, DELTa? is the criterion; "
                            "BPosition + DELTa? is the supported path)"
                            % (local_png, n_bytes))
        except Exception as e:
            shot.update({"status": "degraded", "note": str(e)})
            self.log.record("12-cursors-screenshot", "degraded",
                            detail="screenshot round-trip failed: %s" % e)
        self.stage2["cursors"] = {"records": recs, "screenshot": shot}
        return recs

    # -- full Stage 2 + Stage 3 run -------------------------------------
    def run_full(self, outdir, name, items=None, source_label="LIVE",
                 statistics=None, cross_capture_worst=None):
        """Run the whole Stage 2/3 flow and write all outputs.
        Returns a dict with results/detail/packets/traceability/
        decode_table/cross_check/builtin/html/csv/json/log."""
        import i2c_phase1 as p1
        self.outdir = outdir
        os.makedirs(outdir, exist_ok=True)
        if self.fetch_mode == "wfm":
            self.wfm_outdir = self.wfm_outdir or outdir
            self.wfm_stem = self.wfm_stem or ("live_" + name)
        if items is None:
            items = p1.load_profile(p1.REGISTRY_PATH, self.vdd, self.mode)
        try:
            with self.timing.segment("scope_setup"):
                self.step0_connect()
                self.step1_identify()
                self.step2_cleanup()
                self.step3_channels()
                self.step4_horizontal()
                self.step5_ref_levels()
                self.step6_decode()
                self.step_w0prime()
                self.step7_trigger()
            with self.timing.segment("trigger_wait"):
                self.step8_acquire()
            self.step9_event_table()
            with self.timing.segment("fetch"):
                t, ch = self.step10_fetch()
            with self.timing.segment("measure_core"):
                results, detail = measure_live(
                    t, ch[1], ch[2], self.vdd, self.mode, items)
            cross_check = self.step9_cross_check(detail)
            builtin = self.step11_builtin(results)
            # Stage 3: packetize, traceability, decode table.
            pkt_summary = build_packets(detail)
            packets = pkt_summary["packets"]
            # scope_cross_check per packet (PM §2.2): offline mode
            # has no scope event table, so it is ALWAYS
            # "no_scope_decode" — even though the offline harness
            # cross-checks the fake event-table text (that only
            # proves the parse pipeline, not the scope's decode).
            # Live: match / mismatch from the real cross-check,
            # "not_checked" when no event table was available.
            if source_label.startswith("OFFLINE"):
                cc_value = "no_scope_decode"
            elif cross_check.get("status") == "match":
                cc_value = "match"
            elif cross_check.get("status") == "mismatch":
                cc_value = "mismatch"
            else:
                cc_value = "not_checked"
            for p in packets:
                p["scope_cross_check"] = cc_value
            traceability = build_traceability(results, detail, packets)
            decode_rows = decode_table.build_decode_table(
                packets, traceability, results,
                p1.decode_declaration())
            # Zoom PNGs (offline equivalent of the scope screenshot).
            zoom_pngs = cursors.worst_zoom_pngs(
                t, ch[1], ch[2], self.vdd, results, detail,
                outdir, "live_" + name)
            self.step12_cursors(results, detail, zoom_pngs)
            # Outputs.
            live_meta = dict(self.live_meta)
            if source_label.startswith("OFFLINE"):
                # step 8 stamps capture_time on every acquire; an
                # offline test-double run time is not a capture
                # time, so the field is omitted (HTML header then
                # omits the row — Maintainer 2026-12-14 HTML point 3).
                live_meta.pop("capture_time", None)
            live_meta["source"] = source_label
            live_meta["offline_csv"] = name
            live_meta["vdd"] = self.vdd
            live_meta["mode"] = self.mode
            live_meta["w0prime"] = self.stage2["w0prime"]
            csv_out, json_out = write_live_outputs(
                "live_" + name, outdir, results, detail, items,
                self.mode, live_meta, self.log.to_dict(),
                traceability, packets=packets,
                decode_table=decode_rows,
                cross_check=(cross_check if cross_check.get("status")
                             != "skipped" else None),
                statistics=statistics,
                cross_capture_worst=cross_capture_worst,
                builtin_comparison=builtin)
            decode_csv = decode_table.write_decode_table_csv(
                os.path.join(outdir, "live_%s_decode_table.csv" % name),
                decode_rows, p1.decode_declaration())
            unc = sampling_uncertainty(live_meta.get("dt_ns"), results)
            html_out = html_report.generate_html_report(
                os.path.join(outdir, "live_%s_report.html" % name),
                "live_" + name, results, detail, items, self.mode,
                self.vdd, live_meta, traceability, packets,
                decode_rows, zoom_pngs,
                execution_log=self.log.to_dict(),
                cross_check=(cross_check if cross_check.get("status")
                             != "skipped" else None),
                statistics=statistics,
                cross_capture_worst=cross_capture_worst,
                sampling_uncertainty=unc)
            return {"name": name, "results": results, "detail": detail,
                    "packets": packets, "packet_summary": pkt_summary,
                    "traceability": traceability,
                    "decode_table": decode_rows,
                    "cross_check": cross_check,
                    "builtin": builtin,
                    "zoom_pngs": zoom_pngs,
                    "csv": csv_out, "json": json_out,
                    "decode_csv": decode_csv, "html": html_out,
                    "log": self.log.to_dict(),
                    "live_meta": live_meta}
        finally:
            self.step13_disconnect()
