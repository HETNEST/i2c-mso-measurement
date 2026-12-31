#!/usr/bin/env python3
"""Two-wire packetizer skeleton (stage 1.8).

Shared packet grouping for the SCL/SDA two-wire bus family:
groups the structure layer's flat classification into packets
(transactions) and byte records. This module is an INDEX, not
a re-measurement: it only reorganises data the engine already
produced (starts/stops/Sr, classified SCL rises, decoded_bits).
It never changes a measurement value, margin, or Pass/Fail.

Packet definition: one START (Sr does NOT split a packet -- it
is a repeated START inside the same transaction) to the next
STOP. An Sr opens a new segment inside the packet (direction
may change, e.g. write -> read).

Inputs -- all from the engine `detail` dict:
  starts_us / stops_us / sr_us: transaction boundary times (mid).
  scl_rise_classification: per SCL rise {t_lo_us, t_mid_us, kind,
      txn, byte, bit, sr_preamble} (1-based txn/byte/bit).
  decoded_bits: [(t_us, bit, is_ack)] in time order (SCL rise
      sampling, MSB first, 8 data bits + ACK bit).

Rules that must not be bent:
  * Bytes are grouped 9 bits at a time (8 data + ACK) inside one
    packet, in time order. A leftover group of < 9 bits is NOT
    guessed into a byte: the packet is marked undecodable with
    the leftover count.
  * Bits before the first START (capture began mid-transaction)
    and bits that fall in no packet interval are counted as
    head/gap bits, never assigned to a packet by guessing.
  * A packet with no STOP before the capture end is marked
    complete=False ("capture truncated at the tail"); its bytes
    are still listed.
  * The first byte of a packet is the address byte; its LSB is
    the R/W direction. What the address bits MEAN (7-bit vs
    10-bit header vs reserved-range frame) is protocol-pack
    semantics and arrives through the `annotate` hook below --
    this skeleton never interprets address bits itself.
  * scope_cross_check starts as "not_checked"; the live/offline
    flow overrides it per mode before building the decode table
    (offline -> "no_scope_decode"; live with an event table ->
    "match"/"mismatch"; live without one -> "not_checked");
    only the event-table cross-check may change it.

Annotation hook (protocol pack):
  annotate(segments, byte_recs) -> dict
      Called once per packet after segment/byte grouping. It
      resolves each segment's address semantics in place
      (segments gain address / address_bits /
      address_byte_indexes, direction may be refined) and
      returns the packet-level annotation fields
      {address_7bit, address, address_bits}. With no hook the
      skeleton still groups packets/bytes/segments and the
      address fields stay None -- grouping never guesses an
      address interpretation.
"""
import bisect

# Rise-classification lookup tolerance (us). decoded_bits times and
# rise-classification mid times come from the same float, so exact
# equality is expected; the tolerance only guards float rounding.
_RISE_TOL_US = 0.05


def _rise_index(rise_class):
    """(times, entries) sorted for nearest-rise lookup.
    Times cached once (v37.17: rebuilding per call was O(n^2))."""
    entries = [(r["t_mid_us"], r) for r in rise_class
               if r.get("t_mid_us") is not None]
    entries.sort(key=lambda e: e[0])
    return [e[0] for e in entries], entries


def _nearest_rise(index, t_us):
    """Nearest classified rise to t_us, or None if further than the
    tolerance. Returns the rise record."""
    times, entries = index
    if not entries:
        return None
    i = bisect.bisect_left(times, t_us)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(entries):
            if abs(entries[j][0] - t_us) <= _RISE_TOL_US:
                if best is None or abs(entries[j][0] - t_us) < abs(
                        best[0] - t_us):
                    best = entries[j]
    return best[1] if best else None


def build_packets(detail, annotate=None):
    """Group one capture's classification into packets.

    Returns {"packets": [...], "head_bits": int, "gap_bits": int,
             "total_bytes": int, "consistency_mismatches": [...]}.
    Packet record shape follows design section 4.2 (plus "notes"
    and "undecodable_bits" for the cases the design says must be
    flagged, not guessed). `annotate` is the protocol pack's
    address-semantics hook (see module docstring); the shipped
    product passes its pack hook through the phase2 wrapper.
    """
    starts = sorted(detail.get("starts_us", []))
    stops = sorted(detail.get("stops_us", []))
    sr_times = sorted(detail.get("sr_us", []))
    sr_set = set(sr_times)
    txn_starts = [s for s in starts if s not in sr_set]
    bits = list(detail.get("decoded_bits", []))
    rise_class = detail.get("scl_rise_classification", [])
    rise_entries = _rise_index(rise_class)

    packets = []
    head_bits = 0
    gap_bits = 0
    mismatches = []
    bit_i = 0  # index into bits (time order)

    for pkt_id, t_start in enumerate(txn_starts):
        # STOP ending this packet: first stop after the START.
        j = bisect.bisect_right(stops, t_start)
        t_stop = stops[j] if j < len(stops) else None
        # Bits belonging to this packet: [t_start, t_stop) -- or,
        # for a truncated tail packet, up to the next packet's
        # start.
        if t_stop is not None:
            t_end = t_stop
        elif pkt_id + 1 < len(txn_starts):
            t_end = txn_starts[pkt_id + 1]
        else:
            t_end = float("inf")
        pkt_bits = []
        while bit_i < len(bits) and bits[bit_i][0] < t_start:
            # Bits with no packet: before the first packet they
            # are the capture's truncated head; between packets
            # they are gap bits. Either way they are counted,
            # never assigned.
            if pkt_id == 0:
                head_bits += 1  # capture began mid-transaction
            else:
                gap_bits += 1
            bit_i += 1
        while bit_i < len(bits) and bits[bit_i][0] < t_end:
            pkt_bits.append(bits[bit_i])
            bit_i += 1
        packets.append(_build_one_packet(
            pkt_id, t_start, t_stop, sr_times, pkt_bits,
            rise_entries, mismatches, annotate))

    # Remaining bits after the last packet: in no packet interval.
    while bit_i < len(bits):
        gap_bits += 1
        bit_i += 1

    return {"packets": packets,
            "head_bits": head_bits,
            "gap_bits": gap_bits,
            "total_bytes": sum(len(p["bytes"]) for p in packets),
            "consistency_mismatches": mismatches}


def _build_one_packet(pkt_id, t_start, t_stop, sr_times, pkt_bits,
                      rise_entries, mismatches, annotate):
    notes = []
    # Segments: packet start + every Sr inside the packet.
    seg_starts = [t_start] + [s for s in sr_times
                              if t_start < s and
                              (t_stop is None or s < t_stop)]
    # Group bits 9 at a time. A leftover < 9 bits is undecodable.
    byte_recs = []
    leftover = len(pkt_bits) % 9
    n_full = len(pkt_bits) - leftover
    for b in range(0, n_full, 9):
        group = pkt_bits[b:b + 9]
        value = 0
        for _, bit, _ in group[:8]:
            value = (value << 1) | int(bit)
        ack_bit = int(group[8][1])
        rec = {"index": len(byte_recs),
               "value": value,
               "is_address": len(byte_recs) == 0,
               "ack": "ACK" if ack_bit == 0 else "NACK",
               "t_first_clock_us": float(group[0][0]),
               "t_last_clock_us": float(group[8][0]),
               "t_ack_us": float(group[8][0])}
        # Consistency check against the rise classification (the
        # grouping must agree with classify_scl_rises numbering).
        rise = _nearest_rise(rise_entries, float(group[0][0]))
        if rise is not None:
            rec["rise_txn"] = rise.get("txn")
            rec["rise_byte"] = rise.get("byte")
            if rise.get("txn") != pkt_id or \
                    rise.get("byte") != len(byte_recs) + 1:
                mismatches.append(
                    {"packet_id": pkt_id,
                     "byte_index": len(byte_recs),
                     "rise_txn": rise.get("txn"),
                     "rise_byte": rise.get("byte"),
                     "expected_txn": pkt_id,
                     "expected_byte": len(byte_recs) + 1})
                notes.append(
                    "byte %d rise numbering disagrees with grouping "
                    "(rise txn=%s byte=%s)" % (len(byte_recs),
                                               rise.get("txn"),
                                               rise.get("byte")))
        byte_recs.append(rec)
    if leftover:
        notes.append("undecodable: %d leftover bit(s) (< 9) at "
                     "packet end, not guessed into a byte"
                     % leftover)

    first = byte_recs[0] if byte_recs else None
    segments = []  # filled below, then address-resolved by hook
    for s in seg_starts:
        # Direction of a segment: R/W bit of the first byte whose
        # first clock follows the segment start.
        direction = None
        for rec in byte_recs:
            if rec["t_first_clock_us"] > s:
                direction = ("READ" if rec["value"] & 1 else "WRITE")
                break
        segments.append({"t_start_us": float(s),
                         "direction": direction,
                         "byte_index_start": next(
                             (rec["index"] for rec in byte_recs
                              if rec["t_first_clock_us"] > s), None)})
    # Address semantics are the protocol pack's annotation hook
    # (stage 1.8); without one the address fields stay None and
    # only the grouping above is claimed.
    if annotate is not None:
        annotation = annotate(segments, byte_recs) or {}
    else:
        for seg in segments:
            seg["address"] = None
            seg["address_bits"] = None
            seg["address_byte_indexes"] = []
        annotation = {}
    return {"packet_id": pkt_id,
            "t_start_us": float(t_start),
            "t_stop_us": (float(t_stop) if t_stop is not None
                          else None),
            "complete": t_stop is not None,
            "segments": segments,
            "address_7bit": annotation.get("address_7bit"),
            "address": annotation.get("address"),
            "address_bits": annotation.get("address_bits"),
            "address_byte": (first["value"] if first is not None
                             else None),
            "rw": (("READ" if first["value"] & 1 else "WRITE")
                   if first is not None else None),
            "bytes": byte_recs,
            "undecodable_bits": leftover,
            "notes": notes,
            "scope_cross_check": "not_checked",
            "scope_event_table_ref": None}


def packet_data_summary(packet):
    """Byte summary string, e.g. "A0 17 A1 3E". Empty packet -> "".
    Address byte first -- presentation frozen by Maintainer 2026-12-17
    pending his confirmation; do not reorder here."""
    return " ".join("%02X" % b["value"] for b in packet["bytes"])


def packet_ack_summary(packet):
    """Per-byte ACK/NACK string, e.g. "ACK ACK ACK NACK"."""
    return " ".join(b["ack"] for b in packet["bytes"])
