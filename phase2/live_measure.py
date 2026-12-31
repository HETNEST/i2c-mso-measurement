#!/usr/bin/env python3
"""
Phase 2 live measurement adapter (design §3.6).

The ONLY junction between the live path and the protocol pack
engine: take (t, {1: SCL, 2: SDA}) arrays — from the instrument
or from the offline test double — and dispatch through the
protocol-pack interface (stage 1.8; the shipped pack
for the product, an explicit `pack=` for another pack or a
test double). Judgment rules, anchors, worst-case selection,
fSCL pool logic and the tBUF n/a prompt all live in the pack
and are not re-implemented here. This module only adds
live_meta / execution_log / traceability placeholder fields
around the identical results structure. The registry is passed
to the engine explicitly on every dispatch (stage 1.8 ruling);
no product path relies on the engine's implicit default.

Output files per live run (name includes a timestamp; offline Phase 1
outputs are never overwritten):
  <name>_result.csv        — 13 rows, Table 11 order, same columns
  <name>_measurements.json — {results, detail, live_meta,
                              execution_log, traceability}
"""
import json
import os
import sys

# Protocol-pack interface (stage 1.8): the pack ships in the
# sibling phase1/ directory (package layout: phase1/ + phase2/).
_HERE = os.path.dirname(os.path.abspath(__file__))
_GOAL_DIR = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_GOAL_DIR, "phase1"))
from i2c_pack import default_pack as _default_pack  # noqa: E402


def _pack(pack):
    return pack if pack is not None else _default_pack()


def measure_live(t, scl, sda, vdd, mode, items=None, pack=None,
                 reg=None, vih_v=None,
                 attribution_premise=False):
    """Run the pack engine on live arrays. Returns
    (results, detail) with the exact engine structure.

    Dispatch is through the pack interface with the registry
    passed explicitly (stage 1.8): `reg` defaults to the pack's
    registry handle -- the identical object the engine's lazy
    default would have used, so values are unchanged. When
    `items` is None it is loaded through the pack (registry
    file re-read + validated, historical semantics), or derived
    from an explicitly supplied `reg`."""
    pack = _pack(pack)
    if items is None:
        items = (pack.items_from_registry(reg, vdd, mode)
                 if reg is not None
                 else pack.load_items(vdd, mode))
    if reg is None:
        reg = pack.registry()
    if getattr(pack, "protocol_id", None) == "smbus":
        # SMBus VIH version selection (v37) + attribution
        # premise declaration (v37.15 stretch grading).
        return pack.measure(
            t, scl, sda, vdd, items, reg=reg, vih_v=vih_v,
            attribution_premise=attribution_premise)
    return pack.measure(t, scl, sda, vdd, items, reg=reg)


def write_live_outputs(name, outdir, results, detail, items, mode,
                       live_meta, execution_log, traceability=None,
                       packets=None, decode_table=None,
                       cross_check=None, statistics=None,
                       cross_capture_worst=None, builtin_comparison=None,
                       pack=None):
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
    _pack(pack).write_result_csv(
        os.path.join(outdir, "%s_result.csv" % name),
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
        # v37.17: one dumps+write -- json.dump to file emits
        # millions of token writes on 311-packet captures
        # (30 MB payload); compact separators too.
        f.write(json.dumps(payload, separators=(",", ":"),
                           default=float))
    return (os.path.join(outdir, "%s_result.csv" % name),
            os.path.join(outdir, "%s_measurements.json" % name))


def sampling_uncertainty(dt_ns, results):
    """Machine-readable sampling-uncertainty flags (Verifier F2, TC-SMP).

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
      * Other items are us-scale and unaffected by ns sampling
        at live dt -- but a coarse offline file (dt = 1 us WFM)
        makes even us items unconfirmable near their limits
        (v37.3): any time-unit item whose |margin| is smaller
        than 2*dt is flagged inconclusive the same way.
        fSMB/fSCL (kHz) are converted through the period
        margin. Reporting only; verdicts unchanged.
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
    # v37.3: coarse-dt flagging for the remaining time items.
    _unit_ns = {"ns": 1.0, "us": 1e3, "ms": 1e6}
    _item_unit = {
        "tHD;STA": "us", "tLOW": "us", "tHIGH": "us",
        "tSU;STA": "us", "tSU;STO": "us", "tBUF": "us",
        "tSU;DAT": "ns", "tLOW:TEXT": "ms", "tLOW:CEXT": "ms",
        "tTIMEOUT": "ms",
        # tHD;DAT is us for I2C, ns for SMBus (Table 2 unit);
        # results carry min_lim/value in the item unit, and
        # the SMBus value is >= 1000x the I2C-scale value, so
        # infer: a margin above 100 in an SMBus result set
        # (tLOW:TEXT present) is ns.
        "tHD;DAT": "ns" if "tLOW:TEXT" in results else "us",
        "tVD;DAT": "us", "tVD;ACK": "us"}
    for item, unit in _item_unit.items():
        if item in out["items"]:
            continue
        r = results.get(item)
        if r is None or r.get("value") is None:
            continue
        margin = r.get("margin")
        if margin is None:
            continue
        margin_ns = abs(float(margin)) * _unit_ns[unit]
        if margin_ns < 2.0 * dt_ns:
            out["items"][item] = {
                "status": "inconclusive",
                "reason": ("|margin| %.1f ns < 2 x sampling "
                           "interval (%.1f ns): this %s cannot "
                           "be confirmed at this sampling rate; "
                           "record as inconclusive, not Pass"
                           % (margin_ns, dt_ns, item))}
    for item in ("fSMB", "fSCL"):
        r = results.get(item)
        if r is None or r.get("value") is None:
            continue
        value = float(r["value"])
        lo, hi = r.get("min_lim"), r.get("max_lim")
        # period margin against the nearer frequency limit
        gaps_ns = []
        if hi and value > 0:
            gaps_ns.append(abs(1.0 / value - 1.0 / hi) * 1e6)
        if lo and value > 0:
            gaps_ns.append(abs(1.0 / value - 1.0 / lo) * 1e6)
        if gaps_ns and min(gaps_ns) < 2.0 * dt_ns:
            out["items"][item] = {
                "status": "inconclusive",
                "reason": ("period margin %.1f ns < 2 x sampling "
                           "interval (%.1f ns): this %s cannot "
                           "be confirmed at this sampling rate; "
                           "record as inconclusive, not Pass"
                           % (min(gaps_ns), dt_ns, item))}
    if out["items"]:
        out["notes"].append(
            "Sampling interval %.1f ns: flagged values carry the "
            "flags above. The engine pass/fail is unchanged; the "
            "flags are the machine-readable record (Verifier F2)."
            % dt_ns)
    return out


def summarize(results):
    """Legacy (n_pass, n_fail, n_na): Timeout event counts
    with Fail, Indeterminate in the n/a bucket.  Use
    verdict_summary() for the v37.15 five-state counts."""
    n_pass = sum(1 for r in results.values() if r["pass"] is True)
    n_fail = sum(1 for r in results.values() if r["pass"] is False)
    n_na = sum(1 for r in results.values() if r["pass"] is None)
    return n_pass, n_fail, n_na


def verdict_summary(results):
    """({verdict: count}, overall verdict) over core items
    (v37.15).  Non-required observations are not in results
    and cannot affect the overall verdict."""
    import smbus_stretch
    verdicts = [smbus_stretch.verdict_of(r)
                for r in results.values()]
    return (smbus_stretch.verdict_counts(verdicts),
            smbus_stretch.overall_verdict(verdicts))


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
                    "(Stage 3). Worst anchor time %.3f µs, line %s."
                    % (wc.get("instance_time_us") or float("nan"),
                       wc.get("line")),
        }
    return out
