#!/usr/bin/env python3
"""
Phase 2 live runner — Stage 0 + Stage 1 (the developer, 2026-12-10).

Modes:
  --offline CSV        Run the full Stage 1 flow against FakeSession
                       built from a real offline capture CSV, then
                       measure with the UNCHANGED Phase 1 engine and
                       write live outputs. This is the offline test
                       harness — it is NOT a live connection.
  --stage2 / --stage3  Run the full Stage 2 + Stage 3 flow offline
                       (W0' Bus trigger verification, event-table
                       fetch/parse/cross-check, built-in measurement
                       cross-check, cursors + screenshot commands,
                       packetize, traceability, decode table, HTML
                       report). --stage3 additionally prints the
                       traceability / decode-table summary. The fake
                       event table and built-in values are derived
                       from the SAME Python classification, so the
                       cross-checks here prove the format/parse
                       pipeline, not decode correctness — the
                       independent check is a real-instrument step
                       (G6-2).
  --degraded           Same as --stage2 but the fake instrument
                       rejects Bus trigger (bus_trigger_ok=False):
                       W0' fails and the flow must fall back to
                       START trigger + Python transaction search.
  --statistics         Cross-capture statistics (D-1) over the three
                       golden captures (i2c_ALL / Tek000 / Tek001),
                       computed from per-capture worst values.
  --dry-run-checklist  Print the Stage 0 real-instrument checklist
                       (dry-run-checklist.md) to stdout.
  --resource VISA      Attempt a REAL connection (Windows PC only).
                       On this Linux VM it fails with the guided
                       PyVISA error — that failure is the correct
                       behaviour here, not a bug. On the PC the
                       live path measures the fetched waveform with
                       the Phase 1 engine and writes
                       live_S1_<timestamp>_result.csv /
                       _measurements.json. The raw capture is
                       live_S1_<timestamp>_waveform.csv on the
                       default CURVe? route (--fetch curve,
                       the project owner 2026-12-11 16:53), or _ch1.WFM /
                       _ch2.WFM on the retained WFM file route
                       (--fetch wfm, run-report §26).

Phase 2 entry criteria (plan §5.2 EN-1..EN-6): EN-3 is satisfied —
the project owner confirmed the consolidated plan 2026-12-10 16:53. EN-4/EN-5
(real instrument + VISA on the Windows PC) are NOT satisfied on this
VM; the real-instrument steps are listed in dry-run-checklist.md and
must be executed on the Windows PC with the instrument present.
"""
import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "..", "phase1"))

import numpy as np  # noqa: E402
import i2c_phase1 as p1  # noqa: E402
from capability import CapabilityProfile  # noqa: E402
from acquisition import Stage1Flow, Stage2Flow, FlowError  # noqa: E402
from fake_session import FakeSession  # noqa: E402
from live_measure import (measure_live, write_live_outputs, summarize,  # noqa: E402
                          worst_traceability_stub)
from live_session import LiveSession, list_resources  # noqa: E402
import statistics as p2stats  # noqa: E402
import builtin_check  # noqa: E402
import event_table  # noqa: E402
import decode_table  # noqa: E402

GOAL_DIR = os.path.dirname(_HERE)
# files/ (example captures + goldens) exists only in the VM goal
# workspace; it is NOT in the shipped package. The offline modes
# below check for it and say so plainly instead of crashing with a
# bare FileNotFoundError on the PC (v14, run-report §25). The live
# --resource path never touches files/.
FILES_DIR = os.path.join(GOAL_DIR, "files")
OUT_DIR = os.path.join(_HERE, "output")
CAPTURES = [
    ("i2c_ALL", os.path.join(FILES_DIR, "example_waveforms", "i2c_ALL.csv"),
     os.path.join(GOAL_DIR, "phase1", "output", "real_result.csv")),
    ("Tek000", os.path.join(FILES_DIR, "example_waveforms", "Tek000_ALL.csv"),
     os.path.join(GOAL_DIR, "phase1", "output", "tek000",
                  "tek000_result.csv")),
    ("Tek001", os.path.join(FILES_DIR, "example_waveforms", "Tek001_ALL.csv"),
     os.path.join(GOAL_DIR, "phase1", "output", "tek001",
                  "tek001_result.csv")),
]


def _offline_inputs_missing(paths):
    """Print a clear error and return True if any offline input
    capture is absent (package layout has no files/ directory)."""
    missing = [p for p in paths if not os.path.isfile(p)]
    if not missing:
        return False
    print("offline capture(s) not found:\n  %s\n"
          "The example captures live in the dev workspace files/ "
          "directory, which is not part of the shipped package. "
          "Pass --offline <capture.csv> with your own capture, or "
          "use --resource for a live run."
          % "\n  ".join(missing))
    return True


def run_offline(csv_path, name, vdd=5.0, mode="Fm", outdir=OUT_DIR):
    """Stage 1 flow on FakeSession + Phase 1 engine. Returns a dict
    with the live results and a comparison against the Phase 1 golden
    CSV (same capture, same rules — must match value-for-value)."""
    t, ch = p1.load_tek_merged(csv_path)
    cap = CapabilityProfile()
    flow = Stage1Flow(FakeSession(t, ch[1], ch[2]), cap, vdd=vdd,
                      mode=mode, record_length=len(t),
                      timebase_s_per_div=40e-6, trigger="edge")
    try:
        t_live, ch_live = flow.run()
    finally:
        flow.step13_disconnect()
    items = p1.load_profile(p1.PROFILE_PATH, vdd, mode)
    results, detail = measure_live(t_live, ch_live[1], ch_live[2],
                                   vdd, mode, items)
    live_meta = dict(flow.live_meta)
    live_meta.update({
        "source": "OFFLINE TEST DOUBLE (FakeSession) — NOT a live "
                  "connection",
        "offline_csv": os.path.basename(csv_path),
        "vdd": vdd, "mode": mode,
        "bus_trigger": cap.bus_trigger,
        "trigger_license_source": cap.trigger_license_source,
    })
    traceability = worst_traceability_stub(results, detail)
    csv_out, json_out = write_live_outputs(
        "live_" + name, outdir, results, detail, items, mode,
        live_meta, flow.log.to_dict(), traceability)
    return {"name": name, "results": results, "detail": detail,
            "csv": csv_out, "json": json_out,
            "log": flow.log.to_dict(), "live_meta": live_meta,
            "summary": summarize(results)}


def live_run_stem(prefix="live_S1"):
    """Timestamped output stem for a REAL live run, e.g.
    live_S1_20261211_155700. A fixed stem would overwrite the
    previous live run on disk; the offline stems (live_i2c_ALL,
    live_Tek000, live_Tek001, live_*_degraded) are never touched
    by a live run."""
    return "%s_%s" % (prefix, time.strftime("%Y%m%d_%H%M%S",
                                            time.localtime()))


def write_waveform_csv(path, t, ch):
    """Save a fetched waveform as a Tektronix merged CSV
    (TIME,CH1,CH2) — the same format load_tek_merged reads, so the
    file reloads exactly and doubles as the GUI waveform-preview
    source. CH1 = SCL, CH2 = SDA. Values are written %.8e,
    matching the scope's own CSV exports."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    arr = np.column_stack([np.asarray(t, dtype=float),
                           np.asarray(ch[1], dtype=float),
                           np.asarray(ch[2], dtype=float)])
    np.savetxt(path, arr, fmt="%.8e", delimiter=",",
               header="Model,MSO46B\nChannel,CH1,,Channel,CH2\n"
                      "TIME,CH1,CH2", comments="")
    return path


def format_fetch_timing(live_meta):
    """One-line step-10 timing for the CURVe?/WFM A/B comparison.

    The structured values live in live_meta["fetch"]["timing_s"];
    this only renders the segments that route actually recorded.
    """
    fetch = live_meta.get("fetch") or {}
    timing = fetch.get("timing_s") or {}
    if "total_s" not in timing:
        return None
    route = live_meta.get("fetch_path") or "fetch"
    labels = (
        ("readback_s", "readback"),
        ("preflight_s", "preflight"),
        ("setup_preamble_s", "setup/preamble"),
        ("transfer_s", "transfer"),
        ("convert_validate_s", "convert/validate"),
        ("transfer_convert_s", "transfer/convert"),
        ("hsi_failed_s", "HSI failed"),
        ("scope_setup_s", "scope setup"),
        ("scope_save_s", "scope save"),
        ("readfile_s", "READFile+PC write"),
        ("scope_cleanup_s", "scope cleanup"),
        ("parse_s", "WFM parse"),
    )
    parts = ["%s %.3f s" % (label, timing[key])
             for key, label in labels if key in timing]
    return "fetch timing (%s): total %.3f s%s" % (
        route, timing["total_s"],
        " (%s)" % ", ".join(parts) if parts else "")


def finish_live_run(flow, t, ch, vdd, mode, outdir, source_label,
                    cap=None, stem=None, elapsed_s=None,
                    raw_waveform_files=None,
                    write_waveform_csv_file=True):
    """Measure a fetched live waveform and write live outputs.

    The junction the v12 live path was missing (run-report §24):
    flow.run() returns (t, {1: SCL, 2: SDA}) and main() used to
    throw it away and print "live run complete (unexpected on this
    VM)" — no measurement, no outputs. This runs the UNCHANGED
    Phase 1 engine on the fetched arrays and writes
    <stem>_result.csv / <stem>_measurements.json, then prints the
    result summary. Shared by the REAL --resource path and the
    regression test (which drives it with a FakeSession flow —
    no instrument, no PyVISA).

    Raw capture preservation: on the CURVe?/HSI routes the
    waveform CSV is written FIRST (v14, run-report §25). On the
    WFM route (v15, §26) step 10 has already saved
    <stem>_ch1.WFM / <stem>_ch2.WFM to the PC before parsing, so
    raw_waveform_files names them and no waveform CSV is written
    (the WFM pair IS the raw capture; a 625000-row CSV would only
    duplicate it). Either way a later failure never loses the
    acquisition.

    live_meta["dt_ns"] is the ACTUAL fetched waveform sampling
    interval (median diff of t), not the step-4 pre-Autoset value:
    Autoset + the step-7c re-apply can leave a different rate
    (S1 v11: step 4 said 1.6 ns, the fetched waveform is 640 ps),
    and the sampling-uncertainty flags must be computed from the
    rate the measurement actually used.

    The waveform CSV is written FIRST (v14, run-report §25): the
    v13 live run fetched successfully, then crashed in
    load_profile (hard-coded dev-VM profile path) and the capture
    was lost with it. Saving the raw capture before anything that
    can fail means a later error never loses the acquisition.
    Returns the same dict shape as run_offline() plus "waveform"
    (CSV path, or None on the WFM route) and "waveform_files"
    (raw WFM paths, empty on the CURVe?/HSI routes).
    """
    stem = stem or live_run_stem()
    os.makedirs(outdir, exist_ok=True)
    raw_waveform_files = list(raw_waveform_files or [])
    waveform_csv = None
    if write_waveform_csv_file:
        waveform_csv = write_waveform_csv(
            os.path.join(outdir, "%s_waveform.csv" % stem), t, ch)
        print("waveform saved: %s" % waveform_csv)
    for path in raw_waveform_files:
        print("waveform saved: %s" % path)
    items = p1.load_profile(p1.PROFILE_PATH, vdd, mode)
    results, detail = measure_live(t, ch[1], ch[2], vdd, mode, items)
    live_meta = dict(flow.live_meta)
    dt_ns = float(np.median(np.diff(t))) * 1e9
    live_meta["dt_ns"] = dt_ns
    live_meta["fetch"] = dict(live_meta.get("fetch") or {})
    live_meta["fetch"]["dt_ns"] = dt_ns
    live_meta.update({
        "source": source_label,
        "vdd": vdd, "mode": mode,
        "bus_trigger": (flow.live_meta.get("bus_trigger")
                        if flow.live_meta.get("bus_trigger") is not None
                        else (cap.bus_trigger if cap is not None
                              else None)),
        "trigger_license_source": (
            flow.live_meta.get("trigger_license_source")
            if flow.live_meta.get("trigger_license_source") is not None
            else (cap.trigger_license_source if cap is not None
                  else None)),
    })
    traceability = worst_traceability_stub(results, detail)
    if waveform_csv:
        live_meta["waveform_csv"] = os.path.basename(waveform_csv)
    if raw_waveform_files:
        live_meta["waveform_files"] = [
            os.path.basename(p) for p in raw_waveform_files]
    csv_out, json_out = write_live_outputs(
        stem, outdir, results, detail, items, mode,
        live_meta, flow.log.to_dict(), traceability)
    n_pass, n_fail, n_na = summarize(results)
    elapsed = (" (%.1f s)" % elapsed_s) if elapsed_s is not None else ""
    print("%s (LIVE): %d Pass, %d Fail, %d n/a%s"
          % (stem, n_pass, n_fail, n_na, elapsed))
    timing_line = format_fetch_timing(live_meta)
    if timing_line:
        print("  " + timing_line)
    capture_window = live_meta.get("capture_window") or {}
    if capture_window.get("degraded") and \
            capture_window.get("warning"):
        print("  warning: " + capture_window["warning"])
    for item in p1.TABLE11_ORDER:
        r = results[item]
        unit = items[item]["unit"]
        if r["value"] is None:
            print("  %s: n/a (%s)"
                  % (item, r.get("status_reason") or ""))
        else:
            margin = r["margin"]
            m = ("margin %+.4g %s" % (margin, unit)
                 if margin is not None else "no limit")
            print("  %s: %.4g %s — %s (%s)"
                  % (item, r["value"], unit,
                     "Pass" if r["pass"] else "Fail", m))
    print("  csv : %s" % csv_out)
    print("  json: %s" % json_out)
    if waveform_csv:
        print("  waveform: %s" % waveform_csv)
    for path in raw_waveform_files:
        print("  waveform: %s" % path)
    return {"name": stem, "results": results, "detail": detail,
            "csv": csv_out, "json": json_out, "waveform": waveform_csv,
            "waveform_files": raw_waveform_files,
            "log": flow.log.to_dict(), "live_meta": live_meta,
            "summary": (n_pass, n_fail, n_na)}


def compare_with_golden(live_csv, golden_csv):
    """Compare a live result CSV against the Phase 1 golden CSV for
    the same capture. Returns (n_equal, n_diff, diffs). Comparison is
    on the Measurement value + Margin + Pass/Fail columns (display
    rounding in the CSV is identical by construction)."""
    def _read(path):
        import csv
        out = {}
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                out[row["Item"]] = (row["Measurement value"],
                                    row["Margin"], row["Pass/Fail"])
        return out
    live, gold = _read(live_csv), _read(golden_csv)
    diffs = []
    for item in gold:
        if live.get(item) != gold[item]:
            diffs.append((item, gold[item], live.get(item)))
    return len(gold) - len(diffs), len(diffs), diffs


def run_stage2_offline(csv_path, name, vdd=5.0, mode="Fm",
                       outdir=OUT_DIR, bus_trigger_ok=True,
                       bus_address7=0x50, bus_data=(0x17,), bus_address10=None,
                       statistics=None, cross_capture_worst=None):
    """Stage 2 + Stage 3 offline harness (FakeSession).

    The fake instrument is scripted from the SAME capture before the
    flow runs: the event-table text is the Python classification
    re-serialized in the scope's export format, and the built-in
    measurement values are the Python medians (like-for-like). The
    flow then exercises the real W0'/fetch/parse/cross-check/cursor
    code paths. Returns the Stage2Flow.run_full() result dict.
    """
    t, ch = p1.load_tek_merged(csv_path)
    items = p1.load_profile(p1.PROFILE_PATH, vdd, mode)
    results_pre, detail_pre = p1.measure(t, ch[1], ch[2], vdd, items)
    ev_text = event_table.build_scope_style_csv(detail_pre)
    pyv = builtin_check.python_values(results_pre)
    builtin_values = {}
    for _slot, mtype, key in builtin_check.SLOTS:
        if pyv.get(key) is not None:
            builtin_values[mtype] = pyv[key]
    cap = CapabilityProfile()
    fake = FakeSession(t, ch[1], ch[2], bus_trigger_ok=bus_trigger_ok,
                       event_table_text=ev_text,
                       builtin_values=builtin_values)
    flow = Stage2Flow(fake, cap, vdd=vdd, mode=mode,
                      record_length=len(t), timebase_s_per_div=40e-6,
                      trigger="bus", bus_address7=bus_address7,
                      bus_address10=bus_address10,
                      bus_data=bus_data)
    # F4: the bus and degraded runs used to write the same output
    # stem ("live_<name>_*"), so the degraded rerun silently
    # overwrote the bus run on disk. Give the degraded run its own
    # stem so both outputs are kept.
    out_name = name if bus_trigger_ok else name + "_degraded"
    return flow.run_full(outdir, out_name, items=items,
                         source_label="OFFLINE TEST DOUBLE "
                         "(FakeSession) — NOT a live connection",
                         statistics=statistics,
                         cross_capture_worst=cross_capture_worst)


def run_statistics(vdd=5.0, mode="Fm"):
    """D-1: aggregate the three captures' per-capture worst values.
    Re-measures each capture with the Phase 1 engine (no shortcuts),
    then aggregates. Returns (stats, per_capture)."""
    items = p1.load_profile(p1.PROFILE_PATH, vdd, mode)
    per_capture = []
    for name, csv_path, _ in CAPTURES:
        t, ch = p1.load_tek_merged(csv_path)
        results, _ = p1.measure(t, ch[1], ch[2], vdd, items)
        dt_ns = float(np.median(np.diff(t))) * 1e9
        per_capture.append({"name": name, "dt_ns": dt_ns,
                            "results": results})
    stats = p2stats.aggregate(per_capture)
    return stats, per_capture


def build_arg_parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", default=None,
                    help="offline capture CSV for the FakeSession harness")
    ap.add_argument("--name", default="i2c_ALL")
    ap.add_argument("--vdd", type=float, default=5.0)
    ap.add_argument("--mode", default="Fm", choices=["Sm", "Fm", "Fm+"])
    ap.add_argument("--statistics", action="store_true")
    ap.add_argument("--stage2", action="store_true")
    ap.add_argument("--stage3", action="store_true")
    ap.add_argument("--degraded", action="store_true",
                    help="fake instrument rejects Bus trigger (W0' "
                    "fails); the flow must take the degraded path "
                    "(EDGE trigger + Python transaction search)")
    ap.add_argument("--bus-address", default="0x50",
                    help="7-bit address for the W0' trigger trial")
    ap.add_argument("--bus-data", default="17",
                    help="comma-separated data bytes (hex) for the "
                    "W0' trigger trial")
    ap.add_argument("--search", default=None,
                    help="full-text search query over a decode table "
                    "CSV (use with --decode-table)")
    ap.add_argument("--decode-table", default=None,
                    help="decode table CSV to search")
    ap.add_argument("--dry-run-checklist", action="store_true")
    ap.add_argument("--fetch", default="curve",
                    choices=["curve", "wfm"],
                    help="live waveform fetch route (default curve, "
                    "the project owner 2026-12-11 16:53: efficiency first): "
                    "'curve' is the VISA CURVe? route; 'wfm' is "
                    "the retained file route (SAVe:WAVEform ALL "
                    "to C:/Temp/Temp.WFM on the scope, "
                    "Temp_ch1.WFM/Temp_ch2.WFM read back to "
                    "phase2/output and measured). --hsi "
                    "overrides both (TekHSI opt-in).")
    ap.add_argument("--hsi", action="store_true",
                    help="fetch waveforms via TekHSI gRPC instead of "
                    "the CURVe?/WFM fetch routes (opt-in; supported models "
                    "only, MSO46B yes, MSO24/DPO1/MDO3 no; falls "
                    "back to CURVe? if the HSI transfer fails)")
    ap.add_argument("--hsi-host", default=None,
                    help="TekHSI server host (default: IP parsed "
                    "from --resource; HSI needs a LAN connection)")
    ap.add_argument("--settings", default=None,
                    help="settings JSON file written by the GUI "
                    "switch (phase2/settings.json): waveform_source "
                    "curve|hsi and hsi_host. CLI --hsi / --hsi-host "
                    "override it.")
    ap.add_argument("--window-us", type=int, default=400,
                    choices=[400, 1000, 2000],
                    help="capture window in microseconds (default "
                    "400, the project owner 2026-12-11 17:12): HORizontal:SCAle "
                    "= window/10 (40/100/200 us/div) and record "
                    "length scales to keep dt ~0.64 ns "
                    "(625000/1562500/3125000 pts). Choose 1000 or "
                    "2000 to include STOP -> next START for tBUF. "
                    "If the scope record-length cap is below the "
                    "target, the run continues with coarser dt and "
                    "warns (actual dt in live_meta). The GUI "
                    "capture-window option maps to this parameter.")
    ap.add_argument("--chunk-points", type=int, default=None,
                    help="download CURVe? in DATa:STARt/STOP windows "
                    "of N points with progress output (curvequery "
                    "pattern); default is one single read")
    ap.add_argument("--resource", default=None,
                    help="VISA resource string for a REAL connection")
    ap.add_argument("--backend", default=None,
                    help="PyVISA backend, e.g. '@py' for the pure-Python "
                    "PyVISA-py backend (pip install pyvisa-py); default "
                    "is the system backend (Tektronix VISA on the PC). "
                    "Never pass None through to ResourceManager: "
                    "pyvisa 1.16.2 rsplit()s the argument and a None "
                    "backend crashes (fixed 2026-12-11, run-report §16).")
    ap.add_argument("--list-resources", action="store_true")
    ap.add_argument("--out", default=OUT_DIR)
    ap.add_argument("--timeout", type=float, default=60.0,
                    help="step-8 trigger wait in seconds (default 60). "
                    "The DUT transmits in sparse bursts — the old 10 s "
                    "default timed out on the live S1 run (run-report "
                    "§21); raise this if bursts are rarer than 60 s.")
    ap.add_argument("--trigger", default="bus",
                    choices=["edge", "start", "bus"],
                    help="S1 trigger (default bus, the project owner 2026-12-11): "
                    "Bus Address/Data (0x50 + 0x17, --bus-address / "
                    "--bus-data override). 'edge' is the CH1 rising "
                    "fallback, 'start' the BUS START condition.")
    return ap


def main():
    args = build_arg_parser().parse_args()

    if args.search is not None:
        if not args.decode_table:
            print("--search needs --decode-table <csv>")
            return 2
        rows = decode_table.read_decode_table_csv(args.decode_table)
        hits = decode_table.search(rows, args.search)
        print("search %r over %s: %d/%d rows match"
              % (args.search, args.decode_table, len(hits), len(rows)))
        for row in hits[:20]:
            print("  #%d 0x%s %s %s %s"
                  % (row["packet_id"], row["address_hex"], row["rw"],
                     row["data_hex"], row["ack_flags"]))
        return 0

    if args.dry_run_checklist:
        with open(os.path.join(_HERE, "dry-run-checklist.md"), encoding="utf-8") as f:
            print(f.read())
        return 0

    if args.list_resources:
        print("VISA resources: %s" % list_resources(args.backend))
        return 0

    if args.resource:
        # REAL connection path — expected to fail on this VM with the
        # guided PyVISA error. That is correct behaviour here.
        cap = CapabilityProfile()
        hsi = None
        # GUI switch backing store (settings.py): the GUI writes
        # waveform_source/hsi_host; CLI flags win over the file.
        # Only the TekHSI opt-in is read from settings: a legacy
        # waveform_source="curve" agrees with the CURVe? default
        # the project owner set 2026-12-11 16:53, and must not override an
        # explicit --fetch wfm either (run-report §26/§28).
        from settings import load_settings
        settings, settings_warnings = load_settings(args.settings)
        for w in settings_warnings:
            print("settings: " + w)
        use_hsi = args.hsi or settings["waveform_source"] == "hsi"
        hsi_host = args.hsi_host or settings["hsi_host"]
        explicit_fetch = any(a == "--fetch"
                             or a.startswith("--fetch=")
                             for a in sys.argv[1:])
        if use_hsi and explicit_fetch:
            print("--hsi and --fetch conflict: TekHSI is its own "
                  "fetch route; drop one of them.")
            return 2
        fetch_mode = "hsi" if use_hsi else args.fetch
        if args.chunk_points and fetch_mode == "wfm":
            print("--chunk-points applies to the CURVe?/TekHSI "
                  "routes only; the WFM file route has no "
                  "chunking. Drop --chunk-points or use "
                  "--fetch curve.")
            return 2
        # One stem for the whole run: WFM files (step 10), result
        # CSV and measurements JSON all share it.
        stem = live_run_stem()
        # Chunked CURVe? progress (curvequery pattern): plain-text
        # lines, no tqdm dependency.
        on_progress = None
        if args.chunk_points:
            def on_progress(ch, done, total):
                print("fetch CH%d: %d/%d points (%.0f%%)"
                      % (ch, done, total, 100.0 * done / total))
        with LiveSession(args.resource, visa_backend=args.backend) as s:
            if use_hsi:
                # Order matters: enable the HSI server on the scope
                # via VISA FIRST (manual p.663), then open the gRPC
                # channel. A LAN host is required (USB cannot use HSI).
                from hsi_fetch import (connect_hsi, host_from_resource,
                                       HSIUnavailableError)
                from instrument import cmd_hsi_enable
                host = hsi_host or host_from_resource(args.resource)
                if not host:
                    print("HSI needs a LAN host: --resource must be "
                          "a TCPIP resource (or pass --hsi-host). "
                          "USB resources cannot use TekHSI.")
                    return 2
                s.write(cmd_hsi_enable())
                try:
                    hsi = connect_hsi(host)
                except HSIUnavailableError as e:
                    print(str(e))
                    return 2
            bus_data = tuple(int(x, 16)
                             for x in args.bus_data.split(",") if x)
            flow = Stage1Flow(s, cap, vdd=args.vdd, mode=args.mode,
                              timeout_s=args.timeout,
                              trigger=args.trigger,
                              bus_address7=(int(args.bus_address, 16)
                          if int(args.bus_address, 16) <= 0x7F
                          else None),
            bus_address10=(int(args.bus_address, 16)
                           if int(args.bus_address, 16) > 0x7F
                           else None),
                              bus_data=bus_data,
                              fetch_mode=fetch_mode, hsi=hsi,
                              chunk_points=args.chunk_points,
                              on_progress=on_progress,
                              wfm_outdir=(args.out
                                          if fetch_mode == "wfm"
                                          else None),
                              wfm_stem=(stem if fetch_mode == "wfm"
                                        else None),
                              window_us=args.window_us)
            t0 = time.time()
            try:
                t, ch = flow.run()
            except FlowError as e:
                # e.g. WFM files saved to the PC but parsing
                # failed: the message names the saved paths and
                # the fix; show it plainly, not as a traceback.
                print("live run failed: %s" % e)
                return 1
            finally:
                flow.step13_disconnect()
                if hsi is not None:
                    hsi.close()
        # §24: the v12 live path threw (t, ch) away here and printed
        # "live run complete (unexpected on this VM)" — no
        # measurement, no outputs. Measure + write now (the
        # waveform is already in memory; disconnect is done).
        finish_live_run(flow, t, ch, args.vdd, args.mode, args.out,
                        source_label="LIVE (VISA %s)" % args.resource,
                        cap=cap, stem=stem,
                        elapsed_s=time.time() - t0,
                        raw_waveform_files=(
                            flow.waveform_files
                            if fetch_mode == "wfm" else None),
                        write_waveform_csv_file=(
                            fetch_mode != "wfm"))
        # Remember this resource for discovery (run-report §33):
        # VISA enumeration misses unconfigured LAN addresses, so
        # the last successful resource is probed as an extra
        # candidate next time. Best-effort; never fails the run.
        # Writes the GUI store (phase2/settings.json) even when
        # --settings was not passed; loading above is unchanged.
        from settings import SETTINGS_FILENAME, remember_resource
        remember_resource(
            args.settings or os.path.join(_HERE, SETTINGS_FILENAME),
            args.resource)
        return 0

    if args.statistics:
        if _offline_inputs_missing([p for _, p, _ in CAPTURES]):
            return 2
        t0 = time.time()
        stats, per_capture = run_statistics(args.vdd, args.mode)
        items = p1.load_profile(p1.PROFILE_PATH, args.vdd, args.mode)
        units = {k: v["unit"] for k, v in items.items()}
        print("D-1 cross-capture statistics (worst value per capture):")
        for line in p2stats.format_stats_table(
                stats, p1.TABLE11_ORDER, units):
            print("  " + line)
        print("captures: %s (%.0f s)"
              % ([c["name"] for c in per_capture], time.time() - t0))
        with open(os.path.join(args.out, "statistics.json"), "w", encoding="utf-8") as f:
            json.dump({"stats": stats,
                       "cross_capture_worst": p2stats.cross_capture_worst(
                           per_capture),
                       "per_capture": {c["name"]: summarize(c["results"])
                                       for c in per_capture}},
                      f, indent=1, default=float)
        return 0

    if args.stage2 or args.stage3 or args.degraded:
        csv_path = args.offline or CAPTURES[0][1]
        if _offline_inputs_missing([csv_path]):
            return 2
        name = args.name
        golden = next((g for n, _, g in CAPTURES if n == name), None)
        t0 = time.time()
        bus_data = tuple(int(x, 16)
                         for x in args.bus_data.split(",") if x)
        res = run_stage2_offline(
            csv_path, name, args.vdd, args.mode, args.out,
            bus_trigger_ok=not args.degraded,
            bus_address7=(int(args.bus_address, 16)
                          if int(args.bus_address, 16) <= 0x7F
                          else None),
            bus_address10=(int(args.bus_address, 16)
                           if int(args.bus_address, 16) > 0x7F
                           else None),
            bus_data=bus_data)
        n_pass, n_fail, n_na = summarize(res["results"])
        w0 = res["live_meta"].get("w0prime") or {}
        print("live_%s Stage 2/3 (OFFLINE TEST DOUBLE): %d Pass, "
              "%d Fail, %d n/a (%.1f s)"
              % (name, n_pass, n_fail, n_na, time.time() - t0))
        print("  W0' G2: %s (bus_trigger=%s, source=%s)"
              % (w0.get("w0prime"), w0.get("bus_trigger"),
                 w0.get("trigger_license_source")))
        print("  trigger: %s" % res["live_meta"].get("trigger"))
        cc = res["cross_check"]
        print("  event-table cross-check: %s (python %d bytes vs "
              "scope %d bytes)"
              % (cc.get("status"), cc.get("python_bytes"),
                 cc.get("scope_bytes")))
        bi = res["builtin"] or {}
        print("  built-in cross-check: %s (%d match / %d flagged / "
              "%d error)" % (bi.get("status"), bi.get("n_match"),
                             bi.get("n_flagged"), bi.get("n_error")))
        print("  packets: %d, bytes: %d; decode table: %s"
              % (len(res["packets"]),
                 sum(len(p["bytes"]) for p in res["packets"]),
                 res["decode_csv"]))
        print("  html: %s" % res["html"])
        print("  csv : %s" % res["csv"])
        print("  json: %s" % res["json"])
        if args.stage3:
            tr = res["traceability"]
            for item in ("tVD;ACK", "tVD;DAT"):
                e = tr.get(item, {})
                print("  trace %s: packet #%s 0x%02X %s (%s)"
                      % (item, e.get("worst_packet_id"),
                         e.get("packet_address_7bit") or 0,
                         e.get("packet_data_summary"),
                         e.get("attribution")))
        if golden and os.path.isfile(golden):
            n_eq, n_diff, diffs = compare_with_golden(res["csv"], golden)
            print("  vs Phase 1 golden %s: %d/13 identical, %d differ"
                  % (os.path.basename(golden), n_eq, n_diff))
            for d in diffs:
                print("    DIFF %s golden=%s live=%s" % d)
            if n_diff:
                return 1
        # A failed W0' is a recorded verification outcome (the
        # instrument has no Bus trigger), not a flow failure — the
        # degraded path is the correct continuation.
        failed = [s for s in res["log"]["steps"]
                  if s["status"] == "failed"
                  and s["step"] != "W0'-g2"]
        if failed:
            print("  FLOW FAILED: %s" % failed)
            return 1
        return 0

    csv_path = args.offline or CAPTURES[0][1]
    if _offline_inputs_missing([csv_path]):
        return 2
    name = args.name
    golden = next((g for n, _, g in CAPTURES if n == name), None)
    t0 = time.time()
    res = run_offline(csv_path, name, args.vdd, args.mode, args.out)
    n_pass, n_fail, n_na = res["summary"]
    print("live_%s (OFFLINE TEST DOUBLE): %d Pass, %d Fail, %d n/a "
          "(%.1f s)" % (name, n_pass, n_fail, n_na, time.time() - t0))
    print("  csv : %s" % res["csv"])
    print("  json: %s" % res["json"])
    if golden and os.path.isfile(golden):
        n_eq, n_diff, diffs = compare_with_golden(res["csv"], golden)
        print("  vs Phase 1 golden %s: %d/13 identical, %d differ"
              % (os.path.basename(golden), n_eq, n_diff))
        for d in diffs:
            print("    DIFF %s golden=%s live=%s" % d)
        if n_diff:
            return 1
    failed = res["log"]["steps"] and [s for s in res["log"]["steps"]
                                      if s["status"] == "failed"]
    if failed:
        print("  FLOW FAILED: %s" % failed)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
