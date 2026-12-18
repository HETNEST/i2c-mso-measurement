#!/usr/bin/env python3
"""
Phase 2 packetizer — Stage 3 (design §4.2).

Groups the Phase 1 engine's flat protocol classification into
packets (transactions) and byte records. This module is an INDEX, not
a re-measurement: it only reorganises data the engine already
produced (starts/stops/Sr, classified SCL rises, decoded_bits). It
never changes a measurement value, margin, or Pass/Fail.

Packet definition (design §4.2): one START (Sr does NOT split a
packet — it is a repeated START inside the same transaction, UM10204
§3.1.4) to the next STOP. An Sr opens a new segment inside the
packet (direction may change, e.g. write -> read).

Inputs — all from the UNCHANGED Phase 1 `detail` dict:
  starts_us / stops_us / sr_us: transaction boundary times (mid).
  scl_rise_classification: per SCL rise {t_lo_us, t_mid_us, kind,
      txn, byte, bit, sr_preamble} (1-based txn/byte/bit).
  decoded_bits: [(t_us, bit, is_ack)] in time order (SCL rise
      sampling, MSB first, 8 data bits + ACK bit).

Rules that must not be bent:
  * Bytes are grouped 9 bits at a time (8 data + ACK) inside one
    packet, in time order. A leftover group of < 9 bits is NOT
    guessed into a byte: the packet is marked undecodable with the
    leftover count.
  * Bits before the first START (capture began mid-transaction) and
    bits that fall in no packet interval are counted as head/gap
    bits, never assigned to a packet by guessing.
  * A packet with no STOP before the capture end is marked
    complete=False ("capture truncated at the tail"); its bytes are
    still listed.
  * The first byte of a packet is the address byte; its value >> 1
    is the 7-bit address, its LSB is the R/W direction.
  * scope_cross_check starts as "not_checked"; the Stage 2/3 flow
    overrides it per mode before building the decode table
    (the PM §2.2: offline -> "no_scope_decode"; live with an event
    table -> "match"/"mismatch"; live without one -> "not_checked");
    only the event-table
    cross-check (event_table.cross_check) may change it.
"""
import bisect

# Rise-classification lookup tolerance (us). decoded_bits times and
# rise-classification mid times come from the same float, so exact
# equality is expected; the tolerance only guards float rounding.
_RISE_TOL_US = 0.05


def _rise_index(rise_class):
    """Sorted (t_mid_us, record) list for nearest-rise lookup."""
    entries = [(r["t_mid_us"], r) for r in rise_class
               if r.get("t_mid_us") is not None]
    entries.sort(key=lambda e: e[0])
    return entries


def _nearest_rise(entries, t_us):
    """Nearest classified rise to t_us, or None if further than the
    tolerance. Returns the rise record."""
    if not entries:
        return None
    times = [e[0] for e in entries]
    i = bisect.bisect_left(times, t_us)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(entries):
            if abs(entries[j][0] - t_us) <= _RISE_TOL_US:
                if best is None or abs(entries[j][0] - t_us) < abs(
                        best[0] - t_us):
                    best = entries[j]
    return best[1] if best else None


def build_packets(detail):
    """Group one capture's classification into packets.

    Returns {"packets": [...], "head_bits": int, "gap_bits": int,
             "total_bytes": int, "consistency_mismatches": [...]}.
    Packet record shape follows design §4.2 (plus "notes" and
    "undecodable_bits" for the cases the design says must be
    flagged, not guessed).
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
        # Bits belonging to this packet: [t_start, t_stop) — or, for
        # a truncated tail packet, up to the next packet's start.
        if t_stop is not None:
            t_end = t_stop
        elif pkt_id + 1 < len(txn_starts):
            t_end = txn_starts[pkt_id + 1]
        else:
            t_end = float("inf")
        pkt_bits = []
        while bit_i < len(bits) and bits[bit_i][0] < t_start:
            # Bits with no packet: before the first packet they are
            # the capture's truncated head; between packets they are
            # gap bits. Either way they are counted, never assigned.
            if pkt_id == 0:
                head_bits += 1  # capture began mid-transaction
            else:
                gap_bits += 1
            bit_i += 1
        while bit_i < len(bits) and bits[bit_i][0] < t_end:
            pkt_bits.append(bits[bit_i])
            bit_i += 1
        packets.append(_build_one_packet(
            pkt_id, t_start, t_stop, sr_times, pkt_bits, rise_entries,
            mismatches))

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
                      rise_entries, mismatches):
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
                    {"packet_id": pkt_id, "byte_index": len(byte_recs),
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
        notes.append("undecodable: %d leftover bit(s) (< 9) at packet "
                     "end, not guessed into a byte" % leftover)

    first = byte_recs[0] if byte_recs else None
    segments = []  # filled below, then address-resolved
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
    _resolve_segment_addresses(segments, byte_recs)
    return {"packet_id": pkt_id,
            "t_start_us": float(t_start),
            "t_stop_us": (float(t_stop) if t_stop is not None else None),
            "complete": t_stop is not None,
            "segments": segments,
            "address_7bit": (segments[0].get("address")
                             if segments and segments[0].get(
                                 "address_bits") == 7 else None),
            "address": (segments[0].get("address")
                        if segments else None),
            "address_bits": (segments[0].get("address_bits")
                             if segments else None),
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
    """Byte summary string, e.g. "A0 17 A1 3E". Empty packet -> ""."""
    return " ".join("%02X" % b["value"] for b in packet["bytes"])


def packet_ack_summary(packet):
    """Per-byte ACK/NACK string, e.g. "ACK ACK ACK NACK"."""
    return " ".join(b["ack"] for b in packet["bytes"])


def _resolve_segment_addresses(segments, byte_recs):
    """Per-segment address resolution incl. 10-bit (the project owner
    2026-12-14 16:43).

    Discriminator rule (G6-2 preserved): a first byte 11110XXr is
    a 10-bit header ONLY if it is ACKed and either (write) a
    second byte follows in the segment — address =
    (XX << 8) | second byte — or (read, after Sr) an earlier
    segment of the same packet was a 10-bit write header with
    the same XX. A NACKed 11110XXr is a 7-bit reserved-range
    frame (0x78|XX, e.g. the DUT's 0x79 = 0xF2 NACK) and stays
    7-bit — never misread as 10-bit. Each segment gains
    address/address_bits/direction/address_byte_indexes."""
    prev_10bit_xx = None
    for seg in segments:
        idx = seg["byte_index_start"]
        seg["address"] = None
        seg["address_bits"] = None
        seg["address_byte_indexes"] = []
        if idx is None or idx >= len(byte_recs):
            continue
        first = byte_recs[idx]
        value = first["value"]
        if (value & 0xF8) == 0xF0 and first["ack"] == "ACK":
            xx = (value >> 1) & 0x3
            rw = value & 1
            if rw == 0 and idx + 1 < len(byte_recs):
                seg["address"] = (xx << 8) | byte_recs[idx + 1][
                    "value"]
                seg["address_bits"] = 10
                seg["address_byte_indexes"] = [idx, idx + 1]
                seg["direction"] = "WRITE"
                prev_10bit_xx = xx
                continue
            if rw == 1 and prev_10bit_xx == xx:
                # Read header after Sr: low byte came in the
                # earlier write segment; address completed there.
                prev = next(s for s in segments
                            if s.get("address_bits") == 10
                            and s.get("address") is not None
                            and (s["address"] >> 8) == xx)
                seg["address"] = prev["address"]
                seg["address_bits"] = 10
                seg["address_byte_indexes"] = [idx]
                seg["direction"] = "READ"
                continue
        seg["address"] = value >> 1
        seg["address_bits"] = 7
        seg["address_byte_indexes"] = [idx]
        seg["direction"] = "READ" if value & 1 else "WRITE"
