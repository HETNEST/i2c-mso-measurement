#!/usr/bin/env python3
"""Offline waveform level assessment + opt-in normalization (v37.2).

Root cause of the 2026-12-29 SMBus WFM report: the reference
waveforms Tek000_ref1.wfm (SMBDAT) / Tek000_ref2.wfm (SMBCLK)
store a clean 100 kHz two-wire signal whose levels are
-0.57 V / +0.57 V (WFM explicit-dimension scale
3.90625e-05 V/count, offset 0.0, no probe factor in tekmeta).
Neither channel ever crosses VIL(max)=0.8 V, let alone
VIH(min)=1.35/2.1 V, so edge detection sees a permanent low:
0 packets decoded, all 14 items n/a. The file's volts are
offset/scale-shifted relative to the real bus (saved reference
position, probe attenuation, or AC coupling at capture time);
the stored numbers themselves are parsed correctly.

Fix, in two explicit parts -- never silent:

1. assess_pair() detects each channel's low/high levels and
   whether they cross the judgement thresholds, so the GUI can
   say *why* a capture produced no packets instead of showing
   a bare "PASS (n/a 14)".
2. normalize_pair() is opt-in (GUI checkbox, default off):
   each channel's detected low/high levels are mapped to
   0 V / rail_v so timing and decode can be verified from an
   offset-shifted file. The mapping is recorded in the result
   meta and stated in the HTML report; absolute-voltage
   compliance (VOL/VIH margins, tr/tf between the spec's
   absolute levels) is NOT established by a normalized run.
"""
import numpy as np

# A channel must show two populated level clusters with at
# least this swing before normalization is offered/applied;
# below it there is no two-wire signal to recover.
MIN_SWING_V = 0.2
# Each level cluster must hold at least this fraction of the
# samples (a short burst on an idle-high bus still qualifies;
# a flat line does not).
MIN_CLUSTER_FRACTION = 0.005


def detect_levels(volts):
    """(low_v, high_v) level medians of a two-level signal, or
    None when no bimodal swing is present.

    Split at the midpoint of the robust (1st/99th percentile)
    range and take each cluster's median -- edge samples in
    between do not move the medians, and a mostly-idle bus
    (high cluster dominant) still resolves both levels."""
    v = np.asarray(volts, dtype=float)
    v = v[np.isfinite(v)]
    if v.size < 100:
        return None
    lo_r, hi_r = np.percentile(v, [1.0, 99.0])
    if hi_r - lo_r < MIN_SWING_V:
        return None
    mid = 0.5 * (lo_r + hi_r)
    low_cluster = v[v < mid]
    high_cluster = v[v >= mid]
    need = max(10, int(MIN_CLUSTER_FRACTION * v.size))
    if low_cluster.size < need or high_cluster.size < need:
        return None
    low_v = float(np.median(low_cluster))
    high_v = float(np.median(high_cluster))
    if high_v - low_v < MIN_SWING_V:
        return None
    return low_v, high_v


def assess_channel(volts, vil_v, vih_v):
    """Level assessment for one channel against the judgement
    thresholds: detected levels (or None) and whether the
    signal actually crosses both thresholds."""
    levels = detect_levels(volts)
    if levels is None:
        return {"low_v": None, "high_v": None, "crosses": False,
                "normalizable": False}
    low_v, high_v = levels
    return {"low_v": low_v, "high_v": high_v,
            "crosses": bool(low_v < vil_v and high_v > vih_v),
            "normalizable": True}


def assess_pair(scl_v, sda_v, vil_v, vih_v):
    """Assess both channels; `crosses` is True only when both
    channels cross both thresholds (a measurable capture)."""
    scl = assess_channel(scl_v, vil_v, vih_v)
    sda = assess_channel(sda_v, vil_v, vih_v)
    return {"scl": scl, "sda": sda,
            "vil_v": float(vil_v), "vih_v": float(vih_v),
            "crosses": bool(scl["crosses"] and sda["crosses"]),
            "normalizable": bool(scl["normalizable"]
                                 and sda["normalizable"])}


def normalize_channel(volts, low_v, high_v, rail_v):
    """Map detected low/high levels to 0 V / rail_v (linear).
    Values outside the levels (overshoot) scale along."""
    v = np.asarray(volts, dtype=float)
    return (v - low_v) * (float(rail_v) / (high_v - low_v))


def normalize_pair(scl_v, sda_v, assessment, rail_v):
    """Normalize both channels per an assess_pair() result.
    Returns (scl_v, sda_v, record) where record is the
    meta-ready description of what was done. Raises
    ValueError when the pair is not normalizable."""
    if not assessment.get("normalizable"):
        raise ValueError(
            "waveform levels are not bimodal; cannot normalize")
    out = []
    record = {"rail_v": float(rail_v), "channels": {}}
    for name, volts in (("scl", scl_v), ("sda", sda_v)):
        a = assessment[name]
        out.append(normalize_channel(volts, a["low_v"],
                                     a["high_v"], rail_v))
        record["channels"][name] = {
            "detected_low_v": a["low_v"],
            "detected_high_v": a["high_v"]}
    record["vil_v"] = assessment["vil_v"]
    record["vih_v"] = assessment["vih_v"]
    return out[0], out[1], record
