#!/usr/bin/env python3
"""I2C protocol pack: packet annotation + traceability policy
(stage 1.8).

The packetizer / traceability SKELETONS are two-wire family
shared code (twowire_packetizer.py / twowire_traceability.py):
packet grouping, byte grouping, segment splitting, worst-
instance anchor lookup. What stays in this pack is the I2C
SEMANTICS the skeletons must not guess:

  * annotate_packet(segments, byte_recs) -- per-segment address
    resolution incl. the 10-bit discriminator (ACKed 11110XXr
    header vs NACKed reserved-range frame staying 7-bit, G6-2;
    Maintainer 2026-12-14 16:43). Moved verbatim from
    phase2/packetizer.py at stage 1.8. A future SMBus/PMBus
    pack adds its command/PEC/Alert annotation beside this
    hook instead of editing the skeleton.
  * TRACEABILITY_POLICY -- which anchor rule each Table 11
    item uses (design section 4.3), the tVD;ACK bit-8 sanity
    note, and the tBUF two-packet note text. Moved from
    phase2/traceability.py at stage 1.8; the skeleton executes
    the generic midpoint/start/direct/span rules.

Presentation frozen by Maintainer 2026-12-17 (address byte first in
the data summary, A1/A0/F2) is untouched: packet_data_summary
stays in the skeleton exactly as shipped.
"""


def _resolve_segment_addresses(segments, byte_recs):
    """Per-segment address resolution incl. 10-bit (Maintainer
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

def annotate_packet(segments, byte_recs):
    """Packetizer annotation hook: resolve segment addresses
    (10-bit discriminator above) and return the packet-level
    address fields the skeleton stamps onto the packet record.
    Field derivation is the historical packetizer code verbatim:
    address_7bit only when the first segment resolved 7-bit."""
    _resolve_segment_addresses(segments, byte_recs)
    return {
        "address_7bit": (segments[0].get("address")
                         if segments and segments[0].get(
                             "address_bits") == 7 else None),
        "address": (segments[0].get("address")
                    if segments else None),
        "address_bits": (segments[0].get("address_bits")
                         if segments else None),
    }


# ------------------------------------------------------ traceability
# Anchor-time rule per item family (design section 4.3):
#   fSCL, tLOW, tHIGH, tr, tf -- instance midpoint.
#   tHD;STA, tSU;STA, tSU;DAT, tHD;DAT, tSU;STO -- start anchor.
#   tVD;DAT, tVD;ACK -- start anchor, direct rise numbering.
#     For tVD;ACK that rise must be bit 8: per Figure 38 the
#     tVD;ACK anchor is the SCL falling edge that ENDS the 8th
#     data clock, so the preceding rise is that clock's rising
#     edge (bit 8); the ACK clock itself is bit 9 and follows
#     the anchor. Anything else is noted (direct_note below).
#   tBUF -- spans STOP -> next START, points at BOTH packets.
EDGE_ITEMS = ("fSCL", "tLOW", "tHIGH", "tr", "tf")
EVENT_ITEMS = ("tHD;STA", "tSU;STA", "tSU;DAT", "tHD;DAT",
               "tSU;STO")
TVD_ITEMS = ("tVD;DAT", "tVD;ACK")


class I2CTraceabilityPolicy:
    """Anchor-rule policy consumed by twowire_traceability."""

    span_label = "tBUF"

    def anchor_rule(self, item):
        if item == "tBUF":
            return "span"
        if item in TVD_ITEMS:
            return "direct"
        if item in EDGE_ITEMS:
            return "midpoint"
        return "start"  # EVENT_ITEMS and anything else

    def direct_note(self, item, bit):
        if item == "tVD;ACK" and bit != 8:
            return ("expected the 8th data clock (bit 8); "
                    "preceding rise is bit %s — check "
                    "classification" % bit)
        return None

    def span_note(self, before, after):
        return ("tBUF spans two packets: STOP ends packet %d "
                "(0x%02X), next START begins packet %d (0x%02X)"
                % (before["packet_id"],
                   before["address_7bit"]
                   if before["address_7bit"] is not None else -1,
                   after["packet_id"],
                   after["address_7bit"]
                   if after["address_7bit"] is not None else -1))


TRACEABILITY_POLICY = I2CTraceabilityPolicy()
