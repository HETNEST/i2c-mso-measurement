#!/usr/bin/env python3
"""Two-wire bus structure layer (stage 1.5).

Shared structure classification for the SCL/SDA two-wire bus
family: START / repeated START (Sr) / STOP event walk, SCL
rising-edge classification (bit clock vs STOP-setup vs idle,
with transaction/byte/bit numbering), bit counting with ACK
slot classification, and fragment-bit marking (bits before the
first START, whose byte phase is unknown). Extracted verbatim
from the first protocol pack's engine; the pack keeps item
extraction and pool policy (which instances a report pool
excludes is the pack's declared policy, not this layer's).

Inputs are the platform edge detectors for the two lines
(platform_core.ChannelEdges, duck-typed: .edges with
dir/t_lo/t_hi/t_mid, .level_at(t)). Event classification uses
mid-threshold crossings only; timing anchors (low/high
threshold crossings) stay with the caller's item extraction.
This module knows no item ids, limits or report copy.

Public API:
  walk_events(scl, sda) -> dict with starts / stops /
      sr_times (mid-crossing seconds, sorted) and
      scl_mid_falls / scl_mid_rises
  classify_scl_rises(scl_edges, starts, sr_times, stops)
      -> per-rise classification records (see docstring)
  walk_data_bits(sda, starts, stops, scl_mid_falls,
                 scl_mid_rises)
      -> (bit_slots, decoded_bits, fragment_bits); each slot
      is {r_prev, is_ack, is_fragment, bit_val} in time order
  classify_structure(scl, sda) -> all of the above plus
      rise_class and the mid-time anchor maps, as one dict
      (the structure context item extraction consumes)
"""
import bisect


# ---------------------------------------------------------------- events
def walk_events(scl, sda):
    """START / Sr / STOP event walk over mid crossings.

    A START is an SDA fall while SCL is high, a STOP an SDA
    rise while SCL is high; a repeated START is a START that
    occurs while a transaction is open (the second and later
    STARTs before any STOP). Classification only: no timing
    anchors are taken here."""
    # merged mid-edge events: (time, channel, dir)
    events = []
    for e in scl.edges:
        if e["t_mid"] is not None:
            events.append((e["t_mid"], "SCL", e["dir"]))
    for e in sda.edges:
        if e["t_mid"] is not None:
            events.append((e["t_mid"], "SDA", e["dir"]))
    events.sort()
    scl_mid_falls = [e["t_mid"] for e in scl.edges
                     if e["dir"] < 0 and e["t_mid"] is not None]
    scl_mid_rises = [e["t_mid"] for e in scl.edges
                     if e["dir"] > 0 and e["t_mid"] is not None]
    starts, stops = [], []  # (time,) SDA fall/rise while SCL high
    for tt, ch, d in events:
        if ch != "SDA":
            continue
        if scl.level_at(tt) != "high":
            continue
        if d < 0:
            starts.append(tt)
        else:
            stops.append(tt)
    # repeated START = a START that occurs while a transaction is open:
    # the second and later STARTs before any STOP.
    sr_times, txn_open = [], False
    for tt, ch, d in events:
        if ch != "SDA" or scl.level_at(tt) != "high":
            continue
        if d < 0:
            if txn_open:
                sr_times.append(tt)
            txn_open = True
        else:
            txn_open = False
    return {"starts": starts, "stops": stops, "sr_times": sr_times,
            "scl_mid_falls": scl_mid_falls,
            "scl_mid_rises": scl_mid_rises}


# ---------------------------------------------------------------- rises
def classify_scl_rises(scl_edges, starts, sr_times, stops):
    """Classify every SCL rising edge (structure verification
    2026-12-10, STOP-setup rise analysis §5, §7).

    Returns a list of dicts, one per SCL rise (time order), each:
      t_lo / t_hi / t_mid (seconds), kind, txn, byte, bit, sr_preamble.
    kind:
      "bit_clock"  - a controller clock pulse: the next SCL transition
                     after it is a fall, and no STOP event lies between
                     the rise and that fall. This INCLUDES the rise
                     whose HIGH phase hosts a repeated START (Sr): that
                     pulse is a genuine clock pulse (the period ending
                     at it is a real SCL period), but no bit
                     is transferred on it, so its byte/bit are None and
                     sr_preamble is True.
      "stop_setup" - the first SCL rise after a transaction's last
                     byte's 9th clock; SCL then stays HIGH while SDA
                     rises to form STOP (the STOP-setup timing
                     anchor). NOT a bit clock (bus specification:
                     after NACK the controller generates STOP, not
                     another clock pulse).
      "idle"       - defensive: a rise while no transaction is open
                     (e.g. the capture started mid-transaction). Not
                     expected in current captures; such rises are not
                     counted as bit clocks.
    txn/byte/bit (1-based) come from bit counting from START/Sr
    (method (i)): 9 clocks per byte; an Sr resets the bit count
    without consuming a byte number; stop_setup and Sr-preamble rises
    are not counted as bits.
    """
    def edge_t(e):
        return e["t_lo"] if e["t_lo"] is not None else e["t_mid"]

    # pass 1: kind by the next-edge test + STOP guard (method (ii))
    # Next-fall lookup precomputed in one reverse pass (v37.17:
    # slicing scl_edges[idx+1:] per rise was O(n^2)).
    next_fall = [None] * len(scl_edges)
    _nf = None
    for _i in range(len(scl_edges) - 1, -1, -1):
        next_fall[_i] = _nf
        if scl_edges[_i]["dir"] < 0:
            _nf = scl_edges[_i]
    recs = []
    for idx, e in enumerate(scl_edges):
        if e["dir"] <= 0 or e["t_lo"] is None:
            continue
        t_lo = e["t_lo"]
        nxt_fall = next_fall[idx]
        nxt_t = edge_t(nxt_fall) if nxt_fall is not None else None
        if nxt_t is None:
            # capture ends while SCL is HIGH: a STOP after the rise
            # means it set STOP up; otherwise it is an (incomplete)
            # bit clock whose low phase runs past the capture end
            # (stops/sr_times are sorted; bisect keeps this O(log n))
            _i = bisect.bisect_right(stops, t_lo)
            kind = ("stop_setup" if _i < len(stops) else "bit_clock")
            _i = bisect.bisect_right(sr_times, t_lo)
            sr_between = _i < len(sr_times)
        else:
            _i = bisect.bisect_right(stops, t_lo)
            stop_between = _i < len(stops) and stops[_i] < nxt_t
            kind = "stop_setup" if stop_between else "bit_clock"
            _i = bisect.bisect_right(sr_times, t_lo)
            sr_between = _i < len(sr_times) and sr_times[_i] < nxt_t
        recs.append({"t_lo": t_lo, "t_hi": e["t_hi"], "t_mid": e["t_mid"],
                     "kind": kind, "txn": None, "byte": None,
                     "bit": None, "sr_preamble": bool(sr_between)})
    # pass 2: byte/bit numbering by bit counting (method (i))
    txn_starts = [s for s in starts if s not in sr_times]
    events = ([("start", t, None) for t in txn_starts]
              + [("sr", t, None) for t in sr_times]
              + [("stop", t, None) for t in stops]
              + [("rise", (r["t_mid"] if r["t_mid"] is not None
                           else r["t_lo"]), r) for r in recs])
    events.sort(key=lambda ev: ev[1])
    txn, byte, bit, in_txn = -1, 0, 0, False
    for kind_ev, _tt, rec in events:
        if kind_ev == "start":
            txn += 1
            byte, bit, in_txn = 1, 0, True
        elif kind_ev == "sr":
            bit = 0  # new byte starts, but the aborted byte keeps its number
            if not in_txn:
                txn += 1
                byte, in_txn = 1, True
        elif kind_ev == "stop":
            in_txn = False
        else:  # rise
            if rec["kind"] == "stop_setup":
                rec["txn"] = txn if in_txn else None
                continue
            if not in_txn:
                # no open transaction: cannot attribute; keep it out of
                # the bit-clock pool by relabelling it (defensive,
                # not seen in current captures)
                rec["kind"] = "idle"
                continue
            if rec["sr_preamble"]:
                # hosts the Sr condition: a clock pulse, but no bit is
                # transferred on it; the Sr event below resets the bit
                # count, so the next byte keeps its correct number
                rec["txn"] = txn
                continue
            bit += 1
            if bit > 9:
                byte += 1
                bit = 1
            rec["txn"], rec["byte"], rec["bit"] = txn, byte, bit
    return recs


# ---------------------------------------------------------------- bits
def _prev_rise(tt, rises):
    i = bisect.bisect_left(rises, tt) - 1
    return rises[i] if i >= 0 else None


def walk_data_bits(sda, starts, stops, scl_mid_falls, scl_mid_rises):
    """Bit counting over SCL falls: ACK-slot classification,
    decode sampling and fragment marking.

    Returns (bit_slots, decoded_bits, fragment_bits).
    bit_slots holds one dict per counted bit, in time order:
    {r_prev (preceding SCL rise, mid seconds), is_ack (9th
    clock of a byte), is_fragment (before the first START:
    byte phase unknown), bit_val (SDA level sampled at the
    rise)}. decoded_bits is [(r_prev, bit_val, is_ack), ...]
    for the same bits. Fragment slots stay in both lists,
    flagged; whether a report pool excludes them is the
    caller's pool policy. No START at all -> every bit is
    fragment.

    Bit phase resets at START (incl. Sr) AND STOP: resetting
    only at Sr let a mid-transaction capture start carry a
    wrong ACK phase across STOP->START into the next
    transaction (ACK flags off by 2 bits, decode garbled,
    data/ACK pools swapped one instance; Verifier Stage 2
    2026-12-11). A fall whose preceding rise hosts a START or
    STOP is a preamble fall, not a bit."""
    bit_slots = []
    decoded_bits = []  # (time of SCL rise, bit value, is_ack)
    # Fragment bits: bits before the first START (capture began
    # mid-transaction). Their byte phase is unknown. No START
    # at all -> every bit is fragment.
    first_start = starts[0] if starts else float("inf")
    fragment_bits = 0
    bit_count = 0  # rises since last START/Sr (1..9; 9 = ACK)
    for f in scl_mid_falls:
        # preceding SCL rise
        r_prev = _prev_rise(f, scl_mid_rises)
        if r_prev is None:
            continue
        # START (incl. Sr) or STOP in (r_prev, f)? then this fall is
        # a preamble fall, not a bit, and the byte phase restarts
        # from zero (see docstring: reset at START and STOP).
        _i = bisect.bisect_right(starts, r_prev)
        if _i < len(starts) and starts[_i] < f:
            bit_count = 0
            continue
        _i = bisect.bisect_right(stops, r_prev)
        if _i < len(stops) and stops[_i] < f:
            bit_count = 0
            continue
        bit_count += 1
        is_ack = (bit_count == 9)
        is_fragment = r_prev < first_start
        if is_fragment:
            fragment_bits += 1
        # SDA level sampled at this rise = the bit value
        bit_val = 0 if sda.level_at(r_prev + 0.1e-6) == "low" else 1
        decoded_bits.append((r_prev, bit_val, is_ack))
        bit_slots.append({"r_prev": r_prev, "is_ack": is_ack,
                          "is_fragment": is_fragment,
                          "bit_val": bit_val})
        if bit_count == 9:
            bit_count = 0
    return bit_slots, decoded_bits, fragment_bits


# ---------------------------------------------------------------- entry
def classify_structure(scl, sda):
    """Full structure layer for one capture: event walk, SCL
    rise classification, anchor maps and bit/fragment walk,
    as one dict for item extraction to consume.

    Keys: starts / stops / sr_times, scl_mid_falls /
    scl_mid_rises, rise_class, sda_fall_by_mid /
    sda_rise_by_mid / scl_fall_by_mid (mid time -> edge dict,
    for timing-anchor lookup), bit_slots, decoded_bits,
    fragment_bits. Pure classification: no item values, no
    pool policy, no mutation of the edge detectors."""
    struct = walk_events(scl, sda)
    # Classified SCL rising edges (STOP-setup rise analysis
    # §5, §7): bit-clock periods and byte/bit attribution come
    # from this list.
    struct["rise_class"] = classify_scl_rises(
        scl.edges, struct["starts"], struct["sr_times"],
        struct["stops"])
    # anchor maps: mid time -> edge dict (for timing anchors)
    struct["sda_fall_by_mid"] = {
        e["t_mid"]: e for e in sda.edges
        if e["dir"] < 0 and e["t_mid"] is not None}
    struct["sda_rise_by_mid"] = {
        e["t_mid"]: e for e in sda.edges
        if e["dir"] > 0 and e["t_mid"] is not None}
    struct["scl_fall_by_mid"] = {
        e["t_mid"]: e for e in scl.edges
        if e["dir"] < 0 and e["t_mid"] is not None}
    (struct["bit_slots"], struct["decoded_bits"],
     struct["fragment_bits"]) = walk_data_bits(
        sda, struct["starts"], struct["stops"],
        struct["scl_mid_falls"], struct["scl_mid_rises"])
    return struct
