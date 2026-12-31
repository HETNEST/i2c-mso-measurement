#!/usr/bin/env python3
"""Phase 2 packetizer -- composition wrapper (stage 1.8).

The grouping skeleton moved to the two-wire shared layer
(phase1/twowire_packetizer.py) and the address semantics
(10-bit discriminator, reserved-range frames) to the protocol
pack's annotate_packet hook. This module only wires the
shipped pack's hook into the skeleton so every existing
caller keeps `build_packets(detail)` with identical output.
New code should dispatch through the pack interface
(default_pack().build_packets).
"""
import os
import sys

_PHASE1 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "phase1")
if _PHASE1 not in sys.path:
    sys.path.insert(0, _PHASE1)

import i2c_annotation  # noqa: E402
import twowire_packetizer  # noqa: E402
from twowire_packetizer import (  # noqa: E402,F401
    packet_ack_summary, packet_data_summary)


def build_packets(detail, annotate=None):
    """Group one capture into packets (skeleton + pack hook).

    annotate=None (the product default) wires the pack's
    address annotation; pass an explicit hook to group with
    another pack's semantics, or annotate=False for the bare
    skeleton (address fields None, grouping only)."""
    if annotate is None:
        annotate = i2c_annotation.annotate_packet
    elif annotate is False:
        annotate = None
    return twowire_packetizer.build_packets(detail,
                                            annotate=annotate)
