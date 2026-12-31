#!/usr/bin/env python3
"""
Phase 2 waveform fetch (design §3.3, §2.2 step 10).

Output contract — identical to Phase 1 load_tek_merged():
    (t_seconds: np.ndarray, {1: scl_volts, 2: sda_volts})
This contract is the ONLY junction between the live path and the
Phase 1 measurement engine: any array pair in this shape can be fed
to measure() unchanged.

Post-fetch validation (runs immediately, before measure() sees the
data — a bad array must never reach the engine):
  * point count == WFMOutpre:NR_Pt?
  * XINCR consistent with HORizontal:SAMPLERate? readback
    (|XINCR - 1/samplerate| within 1%)
  * voltage range sane for a 5 V I2C bus (-0.5 .. 5.5 V nominal;
    outside range only warns — a different VDD is legal)
  * time axis strictly increasing
"""
import time

import numpy as np

from live_session import parse_ieee488_block, timeout_for_bytes
from instrument import (cmd_waveform_fetch, parse_wfmoutpre,
                        binary_to_volts, build_time_axis)

VOLTAGE_WARN_LO = -1.0
VOLTAGE_WARN_HI = 6.0


class FetchValidationError(Exception):
    pass


def preflight_sources(session, channels=(1, 2), model=None):
    """curvequery-style source discovery + pre-download check, with
    the command set verified against the 4-5-6 Programmer Manual:
    DATa:SOUrce:AVAILable? (p.491) lists the sources available for
    :CURVe?; DISPlay:GLOBal:CH<x>:STATE? (p.502) tells whether the
    channel is displayed (curvequery treats display-off as no data).

    Warning-only by design: returns ({ch: {"available": bool,
    "display_on": bool|None}}, [warnings]) and never raises. Our
    flow turns the channels on at step 3, so a display-off channel
    can still hold data — this is a heads-up before a 25 MB
    download, not a gate. A scope that does not implement
    AVAILable? (older firmware / other series) is noted once and
    the fetch proceeds. MSO 2 / MDO 3 availability of these two
    commands is NOT verified here — see run-report §13 (DPO1
    discussion deferred per Maintainer 2026-12-10 23:11)."""
    if (model or "").startswith("MDO3"):
        # MDO3 manual has no DATa:SOUrce:AVAILable? and no
        # DISPlay:GLOBal group: sending them would queue
        # undefined-header errors. Skip the (warning-only)
        # pre-check explicitly instead.
        return {}, ["MDO3: DATa:SOUrce:AVAILable? / "
                    "DISPlay:GLOBal pre-check not available "
                    "on this series; skipped"]
    try:
        reply = session.query("DATa:SOUrce:AVAILable?")
    except Exception:
        return {}, ["DATa:SOUrce:AVAILable? not supported by this "
                    "instrument; skipping source pre-check"]
    # HEADer ON replies prefix "DATA:SOURCE:AVAILABLE " — the
    # channel list is always the last whitespace token.
    token = reply.strip().split()[-1]
    available = {s.strip().upper() for s in token.split(",") if s.strip()}
    result, warnings = {}, []
    for ch in channels:
        name = "CH%d" % ch
        ok = name in available
        display_on = None
        try:
            display_on = session.query(
                "DISPlay:GLOBal:CH%d:STATE?" % ch).strip() == "1"
        except Exception:
            pass
        result[ch] = {"available": ok, "display_on": display_on}
        if not ok:
            warnings.append(
                "CH%d is not listed by DATa:SOUrce:AVAILable? "
                "(available: %s) — the fetch may return no data"
                % (ch, ",".join(sorted(available)) or "none"))
        elif display_on is False:
            warnings.append(
                "CH%d display is OFF (DISPlay:GLOBal:CH%d:STATE? = 0); "
                "curvequery treats this as no data — continuing anyway"
                % (ch, ch))
    return result, warnings


def _add_timing(timing, key, elapsed_s):
    if timing is not None:
        timing[key] = timing.get(key, 0.0) + float(elapsed_s)


def fetch_channel(session, ch, record_length, samplerate_hz=None,
                  chunk_points=None, on_progress=None, timing=None):
    """Fetch one channel via CURVe? and convert to volts.

    session: LiveSession or FakeSession (same query/query_binary API).
    Returns (t_seconds, volts, preamble, warnings).

    chunk_points (curvequery mode 3, borrowed as a pattern only —
    curvequery itself is archived 2023-08-25 and is NOT a runtime
    dependency): when set, the record is downloaded in DATa:STARt /
    DATa:STOP windows of chunk_points points (manual p.492) instead
    of one 25 MB read_raw, and on_progress(ch, done_points,
    total_points) is called after each chunk so a 12.5M-point
    download (Tek001) reports progress instead of looking hung.
    No tqdm dependency: the callback prints plain text by default
    (run_live.py); a caller may wrap it in tqdm if installed.
    Default chunk_points=None keeps the original single-read path.
    """
    if chunk_points is not None and chunk_points <= 0:
        raise ValueError("chunk_points must be a positive integer")
    setup_t0 = time.perf_counter()
    for cmd in cmd_waveform_fetch(ch, record_length)[:-2]:
        session.write(cmd)
    preamble = parse_wfmoutpre(session.query("WFMOutpre?"))
    # NR_PT drives the fetch, not the requested record_length: the
    # scope may hold a different record than the flow asked for —
    # S1 v11 (run-report §23) asked 250000 pts and the scope kept
    # Autoset's 1.5625 GS/s, so the preamble reports NR_PT 625000
    # while DATa:STOP was still 250000. WFMOutpre:NR_Pt is the full
    # record length, not the DATa:STOP window (manual App. D:
    # NR_PT "is typically equal to the full record length"), so
    # fetching only `record_length` points would fail the
    # point-count validation below. Re-write DATa:STOP to NR_PT
    # and fetch the whole record (dt is finer than requested —
    # 640 ps vs 1.6 ns — never coarser).
    nr = preamble["NR_PT"]
    warnings = []
    if nr != record_length:
        session.write("DATa:STOP %d" % nr)
        warnings.append(
            "CH%d record length is %d points, not the requested %d "
            "(scope kept its sample rate after Autoset); fetching "
            "the full record" % (ch, nr, record_length))
    _add_timing(timing, "setup_preamble_s",
                time.perf_counter() - setup_t0)
    if chunk_points is None or chunk_points >= nr:
        n_bytes = nr * preamble["BYT_NR"]
        transfer_t0 = time.perf_counter()
        raw = session.query_binary(
            "CURVe?",
            timeout_s=timeout_for_bytes(n_bytes))
        payload, _ = parse_ieee488_block(raw)
        _add_timing(timing, "transfer_s",
                    time.perf_counter() - transfer_t0)
        convert_t0 = time.perf_counter()
        volts = binary_to_volts(payload, preamble)
        _add_timing(timing, "convert_validate_s",
                    time.perf_counter() - convert_t0)
        if on_progress is not None:
            on_progress(ch, nr, nr)
    else:
        parts, done = [], 0
        start = 1
        while start <= nr:
            stop = min(start + chunk_points - 1, nr)
            transfer_t0 = time.perf_counter()
            session.write("DATa:STARt %d" % start)
            session.write("DATa:STOP %d" % stop)
            n_bytes = (stop - start + 1) * preamble["BYT_NR"]
            raw = session.query_binary(
                "CURVe?",
                timeout_s=timeout_for_bytes(n_bytes))
            payload, _ = parse_ieee488_block(raw)
            _add_timing(timing, "transfer_s",
                        time.perf_counter() - transfer_t0)
            convert_t0 = time.perf_counter()
            parts.append(binary_to_volts(payload, preamble))
            _add_timing(timing, "convert_validate_s",
                        time.perf_counter() - convert_t0)
            done = stop
            if on_progress is not None:
                on_progress(ch, done, nr)
            start = stop + 1
        convert_t0 = time.perf_counter()
        volts = np.concatenate(parts)
        _add_timing(timing, "convert_validate_s",
                    time.perf_counter() - convert_t0)
    convert_t0 = time.perf_counter()
    t = build_time_axis(preamble)
    warnings += validate_fetch(preamble, volts, t, samplerate_hz)
    _add_timing(timing, "convert_validate_s",
                time.perf_counter() - convert_t0)
    return t, volts, preamble, warnings


def validate_fetch(preamble, volts, t, samplerate_hz=None):
    """Validate a fetched waveform. Returns [warning strings].
    Raises FetchValidationError on hard failures."""
    warnings = []
    if len(volts) != preamble["NR_PT"]:
        raise FetchValidationError(
            "point count mismatch: CURVe? gave %d points, "
            "WFMOutpre:NR_Pt? says %d"
            % (len(volts), preamble["NR_PT"]))
    if len(t) != len(volts):
        raise FetchValidationError("time axis length != voltage length")
    if len(t) > 1 and not np.all(np.diff(t) > 0):
        raise FetchValidationError("time axis is not strictly increasing")
    if samplerate_hz:
        expected_dt = 1.0 / samplerate_hz
        dt = preamble["XINCR"]
        if abs(dt - expected_dt) / expected_dt > 0.01:
            raise FetchValidationError(
                "XINCR %.3e s disagrees with HORizontal:SAMPLERate? "
                "%.3e Sa/s (expected dt %.3e s)"
                % (dt, samplerate_hz, expected_dt))
    vmin, vmax = float(np.min(volts)), float(np.max(volts))
    if vmin < VOLTAGE_WARN_LO or vmax > VOLTAGE_WARN_HI:
        warnings.append(
            "voltage range %.2f..%.2f V is outside the expected I2C "
            "range (%.1f..%.1f V); check probe / coupling / VDD"
            % (vmin, vmax, VOLTAGE_WARN_LO, VOLTAGE_WARN_HI))
    return warnings


def fetch_both_channels(session, record_length, samplerate_hz=None,
                        chunk_points=None, on_progress=None,
                        timing=None, model=None):
    """Fetch CH1 (SCL) then CH2 (SDA). Returns
    (t, {1: scl, 2: sda}, preambles, warnings). The two channels share
    one time axis (same XINCR/XZERO); a mismatch raises.

    Runs the curvequery-style source pre-check first (warning-only,
    see preflight_sources); chunk_points / on_progress are passed
    through to fetch_channel for progress feedback on large
    records."""
    preflight_t0 = time.perf_counter()
    _, pre_warnings = preflight_sources(session, (1, 2),
                                        model=model)
    _add_timing(timing, "preflight_s",
                time.perf_counter() - preflight_t0)
    t1, scl, pre1, w1 = fetch_channel(session, 1, record_length,
                                      samplerate_hz, chunk_points,
                                      on_progress, timing=timing)
    t2, sda, pre2, w2 = fetch_channel(session, 2, record_length,
                                      samplerate_hz, chunk_points,
                                      on_progress, timing=timing)
    if not np.array_equal(t1, t2):
        raise FetchValidationError(
            "CH1 and CH2 time axes differ (XINCR/XZERO mismatch)")
    return t1, {1: scl, 2: sda}, {1: pre1, 2: pre2}, \
        pre_warnings + w1 + w2
