#!/usr/bin/env python3
"""Optional signal-quality observations (v37.12, Maintainer
2026-12-30): Overshoot / Undershoot / Spike Width, per line
(SCL/SDA; SMBCLK/SMBDAT in SMBus presentation).

These are waveform observations in the spirit of protocol-
analyser presentation (e.g. PGY-style electrical lists). They
are NOT judgement items of UM10204 (I2C) or the SMBus
Specification: no spec limit exists here, no Pass/Fail is
produced, and the values never enter the worst-instance pool,
the overall verdict, or the banner counts. This module is
deliberately separate from the measurement core -- it only
reads the captured arrays.

Definitions (stated wherever the values are shown):
  * Steady high / low level = median of the samples at/above
    VIH / at/below VIL (robust against the ringing itself).
  * Overshoot  = highest sample - steady high level (>= 0 V).
  * Undershoot = steady low level - lowest sample (>= 0 V).
    The peak sample's time is kept for waveform navigation.
  * Spike Width = widest bounded pulse (both mid-threshold
    crossings inside the capture) narrower than
    SPIKE_MAX_WIDTH_NS, measured between the interpolated
    crossings of the mid threshold (VIL+VIH)/2. 50 ns is an
    observation threshold, not a spec limit: it sits below
    every spec minimum pulse width (Hs tHIGH min 60 ns is the
    smallest), so a normal clock/data pulse is never counted
    as a spike. Partial excursions that never cross the mid
    threshold are not counted (stated limitation). When the
    sample interval exceeds SPIKE_MAX_DT_NS the width cannot
    be resolved and the value is n/a instead of a guess.
    No spike found (with sufficient resolution) reports
    value=None, na_reason="none_detected", n=0 -- displayed
    as n/a, never a fake measured 0.0 ns (v37.17).
"""
import numpy as np

SPIKE_MAX_WIDTH_NS = 50.0
SPIKE_MAX_DT_NS = 25.0

# Export-selection pseudo item ids (never registry items).
ITEMS = ("overshoot_scl", "overshoot_sda",
         "undershoot_scl", "undershoot_sda",
         "spike_width_scl", "spike_width_sda")

_LABELS = {
    "overshoot": "Overshoot",
    "undershoot": "Undershoot",
    "spike_width": "Spike Width",
}


def _line_rows(kind, line, t, v, vil_v, vih_v, dt_ns):
    item = "%s_%s" % (kind, line.lower())
    label = "%s (%s)" % (_LABELS[kind], line)
    row = {"item": item, "kind": kind, "line": line,
           "label": label, "value": None,
           "unit": "ns" if kind == "spike_width" else "V",
           "n": 0, "t_us": None, "peak_v": None,
           "steady_v": None, "na_reason": None}
    if v is None or len(v) == 0:
        row["na_reason"] = "no_samples"
        return row
    if kind in ("overshoot", "undershoot"):
        if kind == "overshoot":
            steady_samples = v[v >= vih_v]
            peak_idx = int(np.argmax(v))
        else:
            steady_samples = v[v <= vil_v]
            peak_idx = int(np.argmin(v))
        if len(steady_samples) == 0:
            row["na_reason"] = "no_steady_level"
            return row
        steady = float(np.median(steady_samples))
        peak = float(v[peak_idx])
        row["steady_v"] = steady
        row["peak_v"] = peak
        row["value"] = (max(peak - steady, 0.0)
                        if kind == "overshoot"
                        else max(steady - peak, 0.0))
        row["n"] = 1
        row["t_us"] = float(t[peak_idx]) * 1e6
        return row
    # spike_width
    if dt_ns is None or dt_ns > SPIKE_MAX_DT_NS:
        row["na_reason"] = "dt_too_coarse"
        return row
    mid = (vil_v + vih_v) / 2.0
    above = v >= mid
    # Interpolated mid-threshold crossing times (seconds).
    cross = []
    idx = np.flatnonzero(above[1:] != above[:-1])
    for i in idx:
        v0, v1 = float(v[i]), float(v[i + 1])
        frac = ((mid - v0) / (v1 - v0)) if v1 != v0 else 0.5
        cross.append(float(t[i]) + frac * float(t[i + 1] - t[i]))
    spikes = []
    for a, b in zip(cross, cross[1:]):
        width_ns = (b - a) * 1e9
        if 0 < width_ns < SPIKE_MAX_WIDTH_NS:
            spikes.append((width_ns, (a + b) / 2.0))
    row["n"] = len(spikes)
    if spikes:
        width_ns, t_mid = max(spikes)
        row["value"] = float(width_ns)
        row["t_us"] = float(t_mid) * 1e6
    else:
        row["value"] = None
        row["na_reason"] = "none_detected"
    return row


def analyze(t, scl, sda, vil_v, vih_v):
    """Six observation rows (ITEMS order) from captured arrays.
    t in seconds. Never raises on odd input: unmeasurable rows
    carry value=None + na_reason."""
    t = np.asarray(t, dtype=float)
    dt_ns = None
    if len(t) > 1:
        dt = float(np.median(np.diff(t)))
        if dt > 0:
            dt_ns = dt * 1e9
    lines = {"SCL": np.asarray(scl, dtype=float),
             "SDA": np.asarray(sda, dtype=float)}
    rows = []
    for kind in ("overshoot", "undershoot", "spike_width"):
        for line in ("SCL", "SDA"):
            rows.append(_line_rows(kind, line, t, lines[line],
                                   vil_v, vih_v, dt_ns))
    for row in rows:
        row["dt_ns"] = dt_ns
        row["vil_v"] = vil_v
        row["vih_v"] = vih_v
    return rows


def format_value(row):
    """Display text for one row's value (unit separate)."""
    if row.get("value") is None:
        return "n/a"
    if row["unit"] == "V":
        return "%.3f" % row["value"]
    return "%.1f" % row["value"]


def detail_text(row):
    """Concrete observation detail (English, for CSV; GUI/HTML
    localize via i18n): peak/steady/position for over/undershoot,
    count + widest position for spikes, explicit none-detected."""
    if row["kind"] in ("overshoot", "undershoot"):
        if row.get("value") is None:
            return "n/a (%s)" % (row.get("na_reason") or "no data")
        return ("peak %.3f V, steady %.3f V, at %.3f us"
                % (row["peak_v"], row["steady_v"], row["t_us"]))
    if row.get("na_reason") == "dt_too_coarse":
        return "n/a (sample interval %.1f ns > 25 ns)" % (
            row.get("dt_ns") or 0.0)
    if row.get("n"):
        return "%d spike(s), widest at %.3f us" % (
            row["n"], row["t_us"])
    return "none detected (n=0)"
