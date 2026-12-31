#!/usr/bin/env python3
"""Phase 2 traceability -- composition wrapper (stage 1.8).

The worst-instance-to-packet skeleton moved to the two-wire
shared layer (phase1/twowire_traceability.py: midpoint /
start / direct / span anchor rules) and the item-family
policy (which item uses which rule, the direct-rule sanity
note, the span two-packet note) to the protocol pack
(TRACEABILITY_POLICY). This module only wires the shipped
pack's policy into the skeleton so every existing caller
keeps `build_traceability(results, detail, packets)` with
identical output. New code should dispatch through the pack
interface (default_pack().build_traceability).
"""
import os
import sys

_PHASE1 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "phase1")
if _PHASE1 not in sys.path:
    sys.path.insert(0, _PHASE1)

import i2c_annotation  # noqa: E402
import twowire_traceability  # noqa: E402
from i2c_annotation import (  # noqa: E402,F401
    EDGE_ITEMS, EVENT_ITEMS, TVD_ITEMS)


def build_traceability(results, detail, packets, policy=None):
    """Per-item worst-instance traceability (skeleton + policy).

    policy=None (the product default) wires the pack's
    anchor-rule policy; pass an explicit policy object for
    another pack's item families."""
    if policy is None:
        policy = i2c_annotation.TRACEABILITY_POLICY
    return twowire_traceability.build_traceability(
        results, detail, packets, policy)
