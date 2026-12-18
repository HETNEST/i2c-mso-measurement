#!/usr/bin/env python3
"""
Phase 2 live measurement adapter (design §3.6).

The ONLY junction between the live path and the Phase 1 engine:
take (t, {1: SCL, 2: SDA}) arrays — from the instrument or from the
offline test double — and call the UNCHANGED Phase 1 measure().
Judgment rules, anchors, worst-case selection, fSCL pool logic and
the tBUF n/a prompt all live in Phase 1 and are not re-implemented
here. This module only adds live_meta / execution_log / traceability
placeholder fields around the identical results structure.

Output files per live run (name includes a timestamp; offline Phase 1
outputs are never overwritten):
  <name>_result.csv        — 13 rows, Table 11 order, same columns
  <name>_measurements.json — {results, detail, live_meta,
                              execution_log, traceability}
"""
import json
import os
import sys

# Phase 1 engine import (read-only reuse; phase1/ is never modified).
_HERE = os.path.dirname(os.path.abspath(__file__))
_GOAL_DIR = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_GOAL_DIR, "phase1"))
import i2c_phase1 as p1  # noqa: E402


def measure_live(t, scl, sda, vdd, mode, items=None):
    """Run the Phase 1 engine on live arrays. Returns
    (results, detail) with the exact Phase 1 structure."""
    if items is None:
        items = p1.load_profile(p1.PROFILE_PATH, vdd, mode)
    return p1.measure(t, scl, sda, vdd, items)


def write_live_outputs(name, outdir, results, detail, items, mode,
                       live_meta, execution_log, traceability=None,
                       packets=None, decode_table=None,
                       cross_check=None, statistics=None,
                       cross_capture_worst=None, builtin_comparison=None):
    """Write <name>_result.csv + <name>_measurements.json.

    The CSV is byte-identical in format to Phase 1's (Screenshot
    column points at the live worst-case zoom files, which Stage 3
    will generate; Stage 1 writes the waveform plot instead).
    Stage 2/3 extras (packets, decode table, cross-check, statistics,
    cross-capture worst) are additional JSON fields only — the CSV
    and the result values are untouched. sampling_uncertainty (F2)
    is computed from live_meta["dt_ns"] and added here.
    """
    os.makedirs(outdir, exist_ok=True)
    p1.write_result_csv(os.path.join(outdir, "%s_result.csv" % name),
                        results, items, mode, name)
    payload = {
        "results": results,
        "detail": detail,
        "live_meta": live_meta,
        "execution_log": execution_log,
        "traceability": traceability or {},
        "sampling_uncertainty": sampling_uncertainty(
            live_meta.get("dt_ns"), results),
    }
    if packets is not None:
        payload["packets"] = packets
    if decode_table is not None:
        payload["decode_table"] = decode_table
    if cross_check is not None:
        payload["cross_check"] = cross_check
    if statistics is not None:
        payload["statistics"] = statistics
    if cross_capture_worst is not None:
        payload["cross_capture_worst"] = cross_capture_worst
    if builtin_comparison is not None:
        # Step 11 structured per-item comparison (scope value vs
        # Python median, tolerance, status) — previously only a
        # one-line summary in the execution log, so the GUI/report
        # could not show the per-item comparison.
        payload["builtin_comparison"] = builtin_comparison
    with open(os.path.join(outdir, "%s_measurements.json" % name),
              "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1, default=float)
    return (os.path.join(outdir, "%s_result.csv" % name),
            os.path.join(outdir, "%s_measurements.json" % name))


def sampling_uncertainty(dt_ns, results):
    """Machine-readable sampling-uncertainty flags (the reviewer F2, TC-SMP).

    The Phase 1 engine's pass/fail is NOT changed here — this is a
    reporting layer on top of it, so a GUI or downstream program
    reading only JSON does not mistake an unconfirmable value for a
    confirmed Pass.

    Rules (plan §2.5, verification update §2.5):
      * tr/tf are ns-scale edges. One sample of uncertainty is
        dt_ns; a value whose |margin| is smaller than 2*dt_ns cannot
        be confirmed at this sampling rate -> "inconclusive".
      * tf is special: when the Fail direction is robust, the value
        is an interpolation but the Fail direction is certain ->
        "direction_only". Two ways the direction is certain:
        (a) even value + dt_ns is still below the min limit;
        (b) the interpolated edge is shorter than one sampling
        interval (value < dt_ns) AND the interval itself is below
        the min limit (dt_ns < lo): the transition completes within
        a single sample step, so the true duration is bounded by
        dt_ns, which is already below the limit. Case (b) is the
        Phase 1 run-report rule for this DUT (Tek001: tf 6.8 ns
        interpolated, true tf < ~16 ns < 18.18 ns lower limit) —
        it holds because this DUT's edges are ~2 ns, far below one
        16 ns step. If a future DUT had slower edges, the flag
        would need raw-sample evidence instead.
      * Other items are us-scale and unaffected by ns sampling.
    Returns {"dt_ns": float, "items": {item: {...}}, "notes": [...]}.
    Items with no sampling concern are omitted from "items".
    """
    out = {"dt_ns": dt_ns, "items": {}, "notes": []}
    if dt_ns is None:
        return out
    for item in ("tr", "tf"):
        r = results.get(item)
        if r is None or r.get("value") is None:
            continue
        value = float(r["value"])
        margin = r.get("margin")
        lo = r.get("min_lim")
        hi = r.get("max_lim")
        if item == "tf" and lo is not None and value + dt_ns < lo:
            out["items"][item] = {
                "status": "direction_only",
                "reason": ("tf %.2f ns + %.1f ns sampling uncertainty "
                           "is still below the %.2f ns min limit: the "
                           "Fail direction is certain, the value itself "
                           "is a linear-interpolation estimate"
                           % (value, dt_ns, lo))}
            continue
        if (item == "tf" and lo is not None and value < dt_ns
                and dt_ns < lo):
            out["items"][item] = {
                "status": "direction_only",
                "reason": ("tf %.2f ns is shorter than one sampling "
                           "interval (%.1f ns) and the interval itself "
                           "is below the %.2f ns min limit: the edge "
                           "completes within a single sample step, so "
                           "the true duration is < %.1f ns < limit; "
                           "the Fail direction is certain, the value "
                           "itself is a linear-interpolation estimate"
                           % (value, dt_ns, lo, dt_ns))}
            continue
        if item == "tf" and hi is not None and value - dt_ns > hi:
            out["items"][item] = {
                "status": "direction_only",
                "reason": ("tf %.2f ns - %.1f ns sampling uncertainty "
                           "is still above the %.2f ns max limit: the "
                           "Fail direction is certain, the value itself "
                           "is a linear-interpolation estimate"
                           % (value, dt_ns, hi))}
            continue
        if margin is not None and abs(float(margin)) < 2.0 * dt_ns:
            out["items"][item] = {
                "status": "inconclusive",
                "reason": ("|margin| %.2f ns < 2 x sampling interval "
                           "(%.1f ns): this %s cannot be confirmed at "
                           "this sampling rate; record as inconclusive, "
                           "not Pass" % (abs(float(margin)), dt_ns, item))}
    if out["items"]:
        out["notes"].append(
            "Sampling interval %.1f ns: tr/tf values carry the flags "
            "above. The engine pass/fail is unchanged; the flags are "
            "the machine-readable record (the reviewer F2)." % dt_ns)
    return out


def summarize(results):
    """(n_pass, n_fail, n_na) over the 13 items."""
    n_pass = sum(1 for r in results.values() if r["pass"] is True)
    n_fail = sum(1 for r in results.values() if r["pass"] is False)
    n_na = sum(1 for r in results.values() if r["pass"] is None)
    return n_pass, n_fail, n_na


def worst_traceability_stub(results, detail):
    """Stage 1 placeholder for the Stage 3 traceability structure
    (design §4.3). It records, per item, the worst instance's anchor
    time and line — the inputs the packetizer will later join to a
    packet. It does NOT guess a packet: packet fields stay None until
    Stage 3 packet grouping exists.
    """
    out = {}
    for item, r in results.items():
        wc = r.get("worst") or {}
        out[item] = {
            "worst_packet_id": None,
            "worst_byte_index": None,
            "worst_ack": None,
            "packet_address_7bit": None,
            "packet_address_byte": None,
            "packet_data_summary": None,
            "packet_t_start_us": None,
            "packet_t_stop_us": None,
            "attribution": "unattributed",
            "note": "Stage 1: packet grouping not yet implemented "
                    "(Stage 3). Worst anchor time %.3f us, line %s."
                    % (wc.get("instance_time_us") or float("nan"),
                       wc.get("line")),
        }
    return out
