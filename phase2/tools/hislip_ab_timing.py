#!/usr/bin/env python3
"""HiSLIP vs VXI-11 CURVe? A/B timing probe (Windows PC, Maintainer).

Maintainer ruling 2026-12-23 (HiSLIP batch): before any speed claim,
measure the SAME instrument over HiSLIP 1.0 (plaintext,
TCPIP0::<host>::hislip0::INSTR) and VXI-11
(TCPIP0::<host>::inst0::INSTR): connection-establishment time
and CURVe? transfer time SEPARATELY, for the three capture
windows the GUI offers (400 us / 1 ms / 2 ms, record lengths
625000 / 1562500 / 3125000 points, dt ~0.64 ns), each repeated
N times. The default connect path stays HiSLIP-first until
these numbers say otherwise -- this script is the evidence,
not a claim.

Safety / honesty rules:
  * Identity preflight BEFORE any timing or horizontal change
    (Verifier M2, 2026-12-23): each leg is opened once for *IDN?
    only; both must report the SAME serial and a supported
    model (capability.MODEL_TABLE), or the run aborts having
    changed nothing -- timing two different instruments (or a
    stale IP) would produce a meaningless table, and an
    unknown model (MDO34) must not have its horizontal setup
    rewritten before being refused.
  * If HiSLIP does not answer, the script prints the error and
    the backend/firmware checklist and exits nonzero. It never
    prints invented numbers and never silently substitutes the
    VXI-11 time for the HiSLIP column.
  * HiSLIP 2.0 TLS/authentication is NOT implemented (known
    limitation, README): this probes HiSLIP 1.0 plaintext only.
    If the instrument requires secure HiSLIP, the HiSLIP leg
    fails here exactly as it would in the GUI.
  * The script changes the horizontal setup (record length /
    timebase per window) and the CH1 waveform-fetch settings
    (DATa:SOUrce/ENCdg/BYT_Nr/STARt/STOP). It does NOT *RST.
    The original horizontal scale / record length are read
    first (HORizontal:SCAle? / RECOrdlength?) and restored at
    the end of each leg; the restore is verified against the
    error queue (EVMsg?) and a failed restore is reported as
    an explicit warning in the output, never swallowed
    (Verifier H1, 2026-12-23). Run it when the scope setup is
    disposable.
  * Unknown models are refused in the preflight
    (capability.MODEL_TABLE), same as the measurement flow.
    Supported-but-no-HiSLIP models (MDO32/MDO34, non-B 4/5
    Series -- v2.30.14 covers 2/4B/5B only) are also refused
    here explicitly: there is no HiSLIP leg to time.

Usage (PowerShell, inside the phase2 folder):
    python -X utf8 hislip_ab_timing.py --host 192.0.2.10
    python -X utf8 hislip_ab_timing.py --host 192.0.2.10 --repeats 10
    python -X utf8 hislip_ab_timing.py --host 192.0.2.10 --backend @py

Paste back: the whole output (IDN lines, table, any error).
"""

# v37.7 slimming: probes moved to phase2/tools/; keep imports working
import os as _os, sys as _sys
_TOOLS_DIR = _os.path.dirname(_os.path.abspath(__file__))
_PHASE2_DIR = _os.path.dirname(_TOOLS_DIR)
for _p in (_PHASE2_DIR, _os.path.join(_os.path.dirname(_PHASE2_DIR), "phase1")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import argparse
import os
import sys
import time

import i18n

# window_us -> (record_length, timebase_s_per_div); the GUI /
# run_live --window-us mapping (Maintainer 2026-12-11, run-report
# section 29). Kept as data here; acquisition.py owns the flow.
WINDOWS = ((400, 625000, 40e-6),
           (1000, 1562500, 100e-6),
           (2000, 3125000, 200e-6))

HISLIP_HINT = (
    "HiSLIP 連不上時的檢查清單（本程式只做 HiSLIP 1.0 明文，"
    "不做 2.0 TLS／認證）：\n"
    "  1. 儀器韌體：MSO2/4B/5B v2.30.14 起 HiSLIP 2.0＋保留 1.0；"
    "非 B 版 4/5 系列與 MDO3 無 HiSLIP，不在此計時；"
    "較舊韌體的 1.0 支援度以實機為準。\n"
    "  2. 儀器端 HiSLIP 1.0（明文）是否啟用、是否被設成只允許"
    "安全連線（TLS／認證）——只允許安全連線時本程式無法連。\n"
    "  3. VISA 後端：NI-VISA 5.1 以上支援 HiSLIP（NI 官方 KB，"
    "且明言不支援 HiSLIP 2.0）；pyvisa-py（@py）內建 HiSLIP "
    "實作，zeroconf 只影響 HiSLIP 探索（mDNS），手動 resource "
    "連線不需要。\n"
    "  4. 網路：HiSLIP 用 TCP 4880，防火牆／網段是否放行；"
    "先用 test_discovery.py --host <IP> 確認 LAN-HiSLIP 列"
    "是否可連線。")
# HISLIP_HINT keeps the zh identity for compatibility; display
# goes through i18n (v34) so the checklist follows the GUI
# language persisted in settings.json.


def hislip_hint():
    return i18n.t("cli.hislip_timing_hint")


class TimingError(RuntimeError):
    """A/B timing cannot produce an honest table."""


def summarize(times):
    """Median/min/mean of a timing list (seconds)."""
    if not times:
        raise TimingError("no timing samples")
    # Hand-rolled: phase2/statistics.py shadows the stdlib
    # module of the same name in this directory.
    ordered = sorted(times)
    mid = len(ordered) // 2
    median = (ordered[mid] if len(ordered) % 2
              else (ordered[mid - 1] + ordered[mid]) / 2.0)
    return {"n": len(times), "median_s": median,
            "min_s": min(times),
            "mean_s": sum(times) / len(times),
            "samples_s": list(times)}


def _check_model(model):
    """Preflight model gate: unknown model, or a supported
    model with no HiSLIP (MDO3 / non-B 4/5), is refused
    before any horizontal write."""
    from capability import MODEL_TABLE
    if model not in MODEL_TABLE:
        raise TimingError(
            "model %s is not supported by this software "
            "(supported: %s); not timing it"
            % (model, ", ".join(MODEL_TABLE)))
    if not MODEL_TABLE[model]["hislip"]:
        raise TimingError(
            "model %s has no HiSLIP (firmware v2.30.14 covers "
            "2/4B/5B Series only; MDO3 and non-B 4/5 Series "
            "are not supported for HiSLIP timing); use "
            "VXI-11/USB for measurement" % model)


def _open(rm, resource, timeout_s):
    inst = rm.open_resource(
        resource, open_timeout=int(timeout_s * 1000))
    inst.timeout = int(timeout_s * 1000)
    return inst


def _identify(rm, resource, timeout_s):
    """Open + *IDN? once; returns (connect_s, ident dict)."""
    from capability import parse_idn
    t0 = time.perf_counter()
    inst = _open(rm, resource, timeout_s)
    try:
        idn = inst.query("*IDN?").strip()
    finally:
        try:
            inst.close()
        except Exception:
            pass
    connect_s = time.perf_counter() - t0
    return connect_s, parse_idn(idn), idn


def _transfer_once(inst, record_length):
    """One CURVe? fetch of CH1 at the current horizontal setup.

    Returns (transfer_s, payload_bytes). The fetch SCPI comes
    from instrument.cmd_waveform_fetch (SCPI strings live only
    there); the timed span is WFMOutpre? + CURVe? write/read,
    i.e. what the live flow's step 10 pays per channel.
    """
    import instrument
    from live_session import parse_ieee488_block
    cmds = instrument.cmd_waveform_fetch(1, record_length)
    for cmd in cmds[:-2]:
        inst.write(cmd)
    t0 = time.perf_counter()
    inst.query(cmds[-2])            # WFMOutpre?
    inst.write(cmds[-1])            # CURVe?
    raw = inst.read_raw()
    transfer_s = time.perf_counter() - t0
    payload, _used = parse_ieee488_block(raw)
    return transfer_s, len(payload)


def _restore_horizontal(inst, original):
    """Write back the original (scale, record_length); return a
    warning string when the restore cannot be confirmed, else
    None. Never raises and never fails silently (Verifier H1):
    a write exception, or a non-informational EVMsg? queued by
    the restore writes, becomes an explicit warning the caller
    surfaces in the result table / error message."""
    import instrument
    from live_session import evmsg_is_empty, evmsg_is_info
    scale, record_length = original
    try:
        for cmd in instrument.cmd_restore_horizontal(
                scale, record_length):
            inst.write(cmd)
    except Exception as e:
        return ("WARNING: horizontal restore failed (%s: %s); "
                "scope may be left at the last timing window -- "
                "original scale %g s/div, record length %d "
                "were NOT confirmed restored"
                % (type(e).__name__, e, scale, record_length))
    errors = []
    try:
        for _ in range(100):
            msg = inst.query(instrument.cmd_read_errors()).strip()
            if not msg or evmsg_is_empty(msg):
                break
            if not evmsg_is_info(msg):
                errors.append(msg)
    except Exception as e:
        return ("WARNING: horizontal restore sent (scale %g "
                "s/div, record length %d) but the error queue "
                "could not be checked (%s: %s); verify the "
                "horizontal setup on the scope"
                % (scale, record_length, type(e).__name__, e))
    if errors:
        return ("WARNING: horizontal restore (scale %g s/div, "
                "record length %d) queued instrument errors: "
                "%s; verify the horizontal setup on the scope"
                % (scale, record_length, "; ".join(errors)))
    return None


def _time_protocol(rm, label, resource, repeats, timeout_s,
                   windows=WINDOWS):
    """Connect times + per-window transfer times for one leg.

    The caller (run_ab) has already run the identity preflight;
    the model check is repeated here before any horizontal
    write so a direct call cannot rewrite an unknown model's
    setup either (Verifier M2)."""
    import instrument
    from capability import MODEL_TABLE
    connect_times = []
    ident = idn = None
    for _ in range(repeats):
        connect_s, ident, idn = _identify(rm, resource, timeout_s)
        connect_times.append(connect_s)
    _check_model(ident["model"])
    inst = _open(rm, resource, timeout_s)
    transfers = {}
    original = None
    restore_warning = None
    primary_error = None
    try:
        inst.query("*IDN?")
        # Original horizontal setup, restored at the end.
        # Named queries, one value each: cmd_horizontal_
        # readback() is [RECOrdlength?, SAMPLERate?], and
        # unpacking it as (scale, record) restored the
        # samplerate as the record length (Verifier H1).
        original = (float(inst.query(
            instrument.cmd_horizontal_scale_query())),
            int(float(inst.query(
                instrument.cmd_horizontal_record_length_query()))))
        for window_us, record_length, scale in windows:
            for cmd in instrument.cmd_setup_horizontal(
                    record_length, scale, model=ident["model"]):
                inst.write(cmd)
            times, payloads = [], []
            for _ in range(repeats):
                t_s, n_bytes = _transfer_once(inst, record_length)
                times.append(t_s)
                payloads.append(n_bytes)
            entry = summarize(times)
            entry["window_us"] = window_us
            entry["record_length"] = record_length
            entry["payload_bytes"] = payloads[-1]
            # BYT_Nr 2: payload should be 2 bytes/point; a short
            # payload means the scope capped the record length --
            # reported, never hidden (the time is then for fewer
            # points and the table says so).
            entry["points"] = payloads[-1] // 2
            transfers[window_us] = entry
    except BaseException as e:  # restore, then re-raise below
        primary_error = e
    finally:
        if original is not None:
            restore_warning = _restore_horizontal(inst, original)
        try:
            inst.close()
        except Exception:
            pass
    if primary_error is not None:
        if restore_warning:
            # Do not let the restore failure hide behind the
            # timing failure (or vice versa): name both.
            raise TimingError(
                "%s: %s; %s" % (type(primary_error).__name__,
                                 primary_error, restore_warning))
        raise primary_error
    return {"label": label, "resource": resource, "idn": idn,
            "model": ident["model"], "serial": ident["serial"],
            "firmware": ident["firmware"],
            "connect": summarize(connect_times),
            "transfers": transfers,
            "original_horizontal": original,
            "restore_warning": restore_warning}


def run_ab(host, repeats=5, backend=None, timeout_s=10.0,
           rm_factory=None, windows=WINDOWS):
    """Time HiSLIP vs VXI-11 on one host. Returns result dict.

    Identity preflight first (Verifier M2): each leg answers *IDN?
    once -- no timing, no horizontal writes, no CURVe? -- and
    the run refuses unknown models / serial mismatch before
    either leg is timed. The preflight connect is not counted
    in the connect-time samples. Raises TimingError (with the
    checklist) when HiSLIP does not answer, when the two legs
    are different instruments, or when the model is
    unsupported -- no partial table. rm_factory is injectable
    for offline fake tests.
    """
    import discovery
    from capability import MODEL_TABLE
    if repeats < 1:
        raise TimingError("--repeats must be >= 1")
    hislip_res = discovery.tcpip_resource(host, hislip=True)
    vxi11_res = discovery.tcpip_resource(host)
    if rm_factory is None:
        from live_session import (open_resource_manager,
                                  require_pyvisa)
        pyvisa = require_pyvisa()
        rm_factory = lambda: open_resource_manager(  # noqa: E731
            pyvisa, backend)
    rm = rm_factory()
    try:
        # --- identity preflight: *IDN? only, both legs ------
        try:
            _cs, h_ident, h_idn = _identify(
                rm, hislip_res, timeout_s)
        except Exception as e:
            raise TimingError(
                "HiSLIP leg failed (%s): %s: %s\n%s"
                % (hislip_res, type(e).__name__, e, hislip_hint()))
        try:
            _cs, v_ident, _v_idn = _identify(
                rm, vxi11_res, timeout_s)
        except Exception as e:
            raise TimingError(
                "VXI-11 leg failed (%s): %s: %s -- HiSLIP answered "
                "(%s) but there is no honest A/B table without "
                "both legs" % (vxi11_res, type(e).__name__, e,
                               h_idn))
        for ident in (h_ident, v_ident):
            _check_model(ident["model"])
        if h_ident["serial"] != v_ident["serial"] or \
                h_ident["model"] != v_ident["model"]:
            raise TimingError(
                "serial mismatch: HiSLIP answered %s (S/N %s), "
                "VXI-11 answered %s (S/N %s) -- refusing to "
                "compare two different instruments"
                % (h_ident["model"], h_ident["serial"],
                   v_ident["model"], v_ident["serial"]))
        # --- timing legs (identity already proven) ----------
        try:
            hislip = _time_protocol(
                rm, "HiSLIP", hislip_res, repeats, timeout_s,
                windows)
        except Exception as e:
            raise TimingError(
                "HiSLIP leg failed (%s): %s: %s\n%s"
                % (hislip_res, type(e).__name__, e, hislip_hint()))
        try:
            vxi11 = _time_protocol(
                rm, "VXI-11", vxi11_res, repeats, timeout_s,
                windows)
        except Exception as e:
            raise TimingError(
                "VXI-11 leg failed (%s): %s: %s -- HiSLIP answered "
                "(%s) but there is no honest A/B table without "
                "both legs" % (vxi11_res, type(e).__name__, e,
                               hislip["idn"]))
    finally:
        try:
            rm.close()
        except Exception:
            pass
    return {"host": host, "repeats": repeats,
            "hislip": hislip, "vxi11": vxi11}


def format_table(result):
    """Human table: connect + per-window transfer, both legs."""
    h, v = result["hislip"], result["vxi11"]
    lines = [
        "HiSLIP vs VXI-11 CURVe? A/B timing -- %s (S/N %s, FW %s)"
        % (h["model"], h["serial"], h["firmware"] or "?"),
        "  HiSLIP : %s" % h["resource"],
        "  VXI-11 : %s" % v["resource"],
        "  repeats: %d (median / min / mean, seconds)"
        % result["repeats"],
        "",
        "%-22s %28s %28s" % ("", "HiSLIP", "VXI-11"),
        "%-22s %28s %28s" % (
            "connect (open+*IDN?)",
            "%.3f / %.3f / %.3f" % (h["connect"]["median_s"],
                                    h["connect"]["min_s"],
                                    h["connect"]["mean_s"]),
            "%.3f / %.3f / %.3f" % (v["connect"]["median_s"],
                                    v["connect"]["min_s"],
                                    v["connect"]["mean_s"])),
    ]
    for window_us, _rl, _scale in WINDOWS:
        ht = h["transfers"].get(window_us)
        vt = v["transfers"].get(window_us)
        if ht is None or vt is None:
            continue
        label = "CURVe? %s (%d pts)" % (
            {400: "400 us", 1000: "1 ms",
             2000: "2 ms"}[window_us], ht["points"])
        lines.append("%-22s %28s %28s" % (
            label,
            "%.3f / %.3f / %.3f" % (ht["median_s"], ht["min_s"],
                                    ht["mean_s"]),
            "%.3f / %.3f / %.3f" % (vt["median_s"], vt["min_s"],
                                    vt["mean_s"])))
        if ht["points"] != vt["points"]:
            lines.append(
                "  NOTE: payload points differ (HiSLIP %d, "
                "VXI-11 %d) -- record-length cap or setup "
                "difference; compare with care"
                % (ht["points"], vt["points"]))
    for leg in (h, v):
        if leg.get("restore_warning"):
            lines.append("  %s leg: %s"
                         % (leg["label"], leg["restore_warning"]))
    lines.append("")
    lines.append(
        "Default connect path stays HiSLIP-first until these "
        "numbers are reviewed (Maintainer 2026-12-23); no speed "
        "claim is made by this script.")
    return lines


def main(argv=None):
    # Follow the GUI language choice when present (v34);
    # absent/invalid settings keep the zh default.
    try:
        from settings import SETTINGS_FILENAME, load_settings
        _settings, _warnings = load_settings(os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            SETTINGS_FILENAME))
        i18n.set_language(_settings.get("language") or "zh")
    except Exception:
        i18n.set_language("zh")
    ap = argparse.ArgumentParser(
        description="HiSLIP vs VXI-11 CURVe? A/B timing "
                    "(same instrument, connect + transfer "
                    "timed separately).")
    ap.add_argument("--host", required=True,
                    metavar="IP_OR_HOSTNAME",
                    help="instrument IP/hostname (both legs are "
                         "derived: hislip0 + inst0)")
    ap.add_argument("--repeats", type=int, default=5,
                    help="repetitions per measurement "
                         "(default 5)")
    ap.add_argument("--backend", default=None,
                    help="VISA backend, e.g. @py for pyvisa-py "
                         "(default: system default)")
    ap.add_argument("--timeout", type=float, default=10.0,
                    help="per-operation timeout s (default 10)")
    args = ap.parse_args(argv)
    try:
        result = run_ab(args.host, repeats=args.repeats,
                        backend=args.backend,
                        timeout_s=args.timeout)
    except (TimingError, RuntimeError) as e:
        print("A/B timing aborted -- no table produced:")
        print(e)
        return 2
    for line in format_table(result):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
