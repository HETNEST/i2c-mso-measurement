#!/usr/bin/env python3
"""
Phase 2 traceability — Stage 3 (design §4.3).

Maps every item's worst single instance to the packet (transaction)
it belongs to, so a user can see WHICH packet's address/data a
Failing worst instance came from. This module is an INDEX: it reads
anchor times the Phase 1 engine already computed and points at
packets the packetizer already built. It never changes a measurement
value, margin, or Pass/Fail.

Anchor-time rule (design §4.3), one rule per item family:
  * fSCL, tLOW, tHIGH, tr, tf — instance midpoint
    (worst["instance_time_us"]).
  * tHD;STA, tSU;STA, tSU;DAT, tHD;DAT, tSU;STO — instance start
    anchor t0 (worst["instance_t_lo_us"]).
  * tVD;DAT, tVD;ACK — instance start anchor t0, resolved DIRECTLY
    through the classified SCL rise numbering: the nearest bit_clock
    rise before t0 carries txn/byte/bit, so the instance maps to
    "packet txn, byte N" without a time-interval guess. For tVD;ACK
    that rise must be bit 8: per Figure 38 the tVD;ACK anchor is the
    SCL falling edge that ENDS the 8th data clock, so the preceding
    rise is that clock's rising edge (bit 8); the ACK clock itself
    is bit 9 and follows the anchor. Anything else is noted.
  * tBUF — special: the instance spans STOP -> next START, so it
    points at BOTH packets (packet_before / packet_after).

Attribution values:
  "direct"       — mapped through txn/byte/bit rise numbering
                   (tVD;DAT / tVD;ACK).
  "interval"     — anchor time falls inside a packet interval
                   (packet interval widened by 0.5 us for the
                   Figure 38 anchor vs mid-time offset, which is at
                   most one edge transition, ~250 ns).
  "unattributed" — anchor time falls in no packet interval (idle
                   gap, truncated capture head/tail), or the item
                   has no instance (n/a). A reason is always given;
                   a packet is never guessed.
"""
import bisect

# Packet interval widening for anchor lookup (us). Figure 38 anchors
# (@30%/@70%) sit at most one edge transition away from the mid-time
# event boundaries the packetizer uses; edge transitions here are
# <= ~300 ns, so 0.5 us covers the offset without reaching across a
# real idle gap (idle gaps in the golden captures are >= ~100 us).
_INTERVAL_TOL_US = 0.5
# Direct rise lookup: the clock rise preceding a tVD anchor must be
# within one bit period (~7.5 us at 133 kHz slowest); 20 us is a
# generous bound that still cannot jump to another byte.
_DIRECT_MAX_GAP_US = 20.0

EDGE_ITEMS = ("fSCL", "tLOW", "tHIGH", "tr", "tf")
EVENT_ITEMS = ("tHD;STA", "tSU;STA", "tSU;DAT", "tHD;DAT", "tSU;STO")
TVD_ITEMS = ("tVD;DAT", "tVD;ACK")


def _packet_at(packets, t_us):
    """Packet whose [t_start - tol, t_stop + tol] contains t_us.
    t_stop None (truncated tail) means open-ended. Returns the
    packet dict or None."""
    for p in packets:
        lo = p["t_start_us"] - _INTERVAL_TOL_US
        hi = (p["t_stop_us"] + _INTERVAL_TOL_US
              if p["t_stop_us"] is not None else float("inf"))
        if lo <= t_us <= hi:
            return p
    return None


def _rise_before(rise_entries, t_us):
    """Nearest bit_clock rise with t_mid_us <= t_us, or None. rise
    entries: sorted [(t_mid_us, record)] from the classification.
    Non-bit-clock rises (stop_setup / idle) are skipped by scanning
    backwards — the anchor's own clock is the nearest bit_clock rise
    before it, not the nearest rise of any kind."""
    times = [e[0] for e in rise_entries]
    i = bisect.bisect_right(times, t_us) - 1
    while i >= 0:
        rec = rise_entries[i][1]
        if rec.get("kind") == "bit_clock":
            if t_us - rec["t_mid_us"] > _DIRECT_MAX_GAP_US:
                return None
            return rec
        i -= 1
    return None


def _rise_index(detail):
    entries = [(r["t_mid_us"], r)
               for r in detail.get("scl_rise_classification", [])
               if r.get("t_mid_us") is not None]
    entries.sort(key=lambda e: e[0])
    return entries


def _base_entry(item, worst):
    return {"worst_packet_id": None,
            "worst_byte_index": None,
            "worst_ack": worst.get("ack") if worst else None,
            "packet_address_7bit": None,
            "packet_address_byte": None,
            "packet_data_summary": None,
            "packet_t_start_us": None,
            "packet_t_stop_us": None,
            "attribution": "unattributed",
            "anchor_time_us": (worst.get("instance_time_us")
                               if worst else None),
            "note": None}


def _fill_from_packet(entry, packet, byte_index=None):
    from packetizer import packet_data_summary
    entry["worst_packet_id"] = packet["packet_id"]
    entry["worst_byte_index"] = byte_index
    entry["packet_address_7bit"] = packet["address_7bit"]
    entry["packet_address_byte"] = packet["address_byte"]
    entry["packet_data_summary"] = packet_data_summary(packet)
    entry["packet_t_start_us"] = packet["t_start_us"]
    entry["packet_t_stop_us"] = packet["t_stop_us"]
    if byte_index is not None and 0 <= byte_index < len(packet["bytes"]):
        entry["worst_ack"] = packet["bytes"][byte_index]["ack"]
    return entry


def build_traceability(results, detail, packets):
    """Build the per-item traceability index.

    results: Phase 1 results dict (item -> result-dict with "worst").
    detail: Phase 1 detail dict (for the rise classification).
    packets: packetizer.build_packets(detail)["packets"].
    Returns {item: traceability entry} for every item in results.
    Also attaches packet_id / byte_index to each result's "worst"
    record (additional fields only; existing fields untouched).
    """
    rise_entries = _rise_index(detail)
    out = {}
    for item, r in results.items():
        worst = r.get("worst")
        entry = _base_entry(item, worst)
        if worst is None:
            entry["note"] = ("no measurable instance in this capture: "
                             "%s" % (r.get("status_reason") or "n/a"))
            out[item] = entry
            continue
        t0 = worst.get("instance_t_lo_us")
        t1 = worst.get("instance_t_hi_us")
        tmid = worst.get("instance_time_us")

        if item == "tBUF":
            entry.update(_trace_tbuf(entry, packets, t0, t1))
        elif item in TVD_ITEMS:
            entry.update(_trace_tvd(entry, packets, rise_entries,
                                    t0, item))
        elif item in EDGE_ITEMS:
            entry["anchor_time_us"] = tmid
            pkt = _packet_at(packets, tmid) if tmid is not None else None
            if pkt is None:
                entry["note"] = ("worst instance midpoint %.3f us falls "
                                 "in no packet interval (idle gap or "
                                 "truncated capture)" % (tmid or float("nan")))
            else:
                entry["attribution"] = "interval"
                _fill_from_packet(entry, pkt)
        else:  # EVENT_ITEMS and anything else: start anchor
            entry["anchor_time_us"] = t0
            pkt = _packet_at(packets, t0) if t0 is not None else None
            if pkt is None:
                entry["note"] = ("worst instance start anchor %.3f us "
                                 "falls in no packet interval (idle gap "
                                 "or truncated capture)"
                                 % (t0 or float("nan")))
            else:
                entry["attribution"] = "interval"
                _fill_from_packet(entry, pkt)
        out[item] = entry
        # Attach to the result's worst record (additional fields only).
        if entry["worst_packet_id"] is not None:
            worst["packet_id"] = entry["worst_packet_id"]
            worst["byte_index"] = entry["worst_byte_index"]
    return out


def _trace_tvd(entry, packets, rise_entries, t0, item):
    """tVD;DAT / tVD;ACK: direct mapping through the classified rise
    numbering. Returns a dict to merge into the entry."""
    if t0 is None:
        entry["note"] = "worst instance has no start anchor time"
        return {}
    rise = _rise_before(rise_entries, t0)
    if rise is None:
        pkt = _packet_at(packets, t0)
        if pkt is None:
            entry["note"] = ("no bit_clock rise precedes the %.3f us "
                             "anchor and it falls in no packet interval"
                             % t0)
            return {}
        entry["attribution"] = "interval"
        entry["note"] = ("no direct rise mapping; fell back to "
                         "interval attribution")
        return _fill_from_packet(entry, pkt)
    txn, byte, bit = rise.get("txn"), rise.get("byte"), rise.get("bit")
    if txn is None or byte is None:
        entry["note"] = ("preceding rise at %.3f us has no txn/byte "
                         "numbering (idle rise)" % rise["t_mid_us"])
        return {}
    if not (0 <= txn < len(packets)):
        entry["note"] = ("preceding rise txn=%s is outside the packet "
                         "list" % txn)
        return {}
    pkt = packets[txn]
    byte_index = byte - 1
    if not (0 <= byte_index < len(pkt["bytes"])):
        entry["note"] = ("preceding rise byte=%s is outside packet %d "
                         "(%d bytes)" % (byte, txn, len(pkt["bytes"])))
        return {}
    entry["attribution"] = "direct"
    _fill_from_packet(entry, pkt, byte_index=byte_index)
    if item == "tVD;ACK" and bit != 8:
        entry["note"] = ("expected the 8th data clock (bit 8); "
                         "preceding rise is bit %s — check "
                         "classification" % bit)
    return {}


def _trace_tbuf(entry, packets, t0, t1):
    """tBUF spans STOP -> next START: point at BOTH packets."""
    if t0 is None or t1 is None:
        entry["note"] = "tBUF worst instance has no anchor times"
        return {}
    before = None
    for p in packets:
        if p["t_stop_us"] is not None and \
                p["t_stop_us"] <= t0 + _INTERVAL_TOL_US:
            before = p
    after = None
    for p in packets:
        if p["t_start_us"] >= t1 - _INTERVAL_TOL_US:
            after = p
            break
    if before is None or after is None:
        entry["note"] = ("tBUF spans STOP %.3f us -> START %.3f us but "
                         "%s packet is missing"
                         % (t0, t1,
                            "the preceding" if before is None
                            else "the following"))
        return {}
    _fill_from_packet(entry, before)
    entry["attribution"] = "interval"
    entry["packet_before"] = before["packet_id"]
    entry["packet_after"] = after["packet_id"]
    entry["packet_before_address_7bit"] = before["address_7bit"]
    entry["packet_after_address_7bit"] = after["address_7bit"]
    entry["note"] = ("tBUF spans two packets: STOP ends packet %d "
                     "(0x%02X), next START begins packet %d (0x%02X)"
                     % (before["packet_id"],
                        before["address_7bit"]
                        if before["address_7bit"] is not None else -1,
                        after["packet_id"],
                        after["address_7bit"]
                        if after["address_7bit"] is not None else -1))
    return {}
