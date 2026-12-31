#!/usr/bin/env python3
"""Platform measurement core (stage 1.4).

Protocol-agnostic infrastructure extracted from the first
protocol pack's engine: hysteresis edge detection with
caller-supplied thresholds, plateau levels, and the
worst-single-instance judgment (judge / put_result). This
module knows nothing about any specific protocol: thresholds
arrive as evaluated volts (see registry_loader.
evaluate_thresholds), item ids and n/a copy arrive from the
caller, and instance pools arrive already extracted and
already filtered by the pack's declared pool policy.

Float-path discipline: extraction moved code without changing
arithmetic. Threshold evaluation keeps the registry-declared
operation order, edge crossing interpolation and margin
arithmetic are verbatim, and the golden harness locks the
results value-for-value.

Public API:
  ChannelEdges(t, v, thresholds)  thresholds = (lo, hi, mid)
      volts; .edges / .crossings(thr, dir) / .level_at(t0)
  plateau(v, lo, hi) -> (low_median, high_median)
  judge(value, lo, hi) -> (pass, margin)
  put_result(results, worst_cases, name, instances, lo_lim,
             hi_lim, per_line, na_reason) -> result record
"""
import numpy as np


# ---------------------------------------------------------------- edges
class ChannelEdges:
    """Hysteresis (Schmitt) edge detection for one analog channel.

    Raw threshold crossings chatter on a slow rising edge (noise
    against a shallow slope re-crosses a single threshold several
    times), so edges are detected by a state machine: the channel
    is HIGH only after crossing the high threshold and LOW only
    after crossing the low threshold. Threshold-crossing times
    are then found by searching backward from each state change
    for the nearest crossing in that direction (see _cross).

    `thresholds` is (lo, hi, mid) in volts, evaluated by the
    caller from the registry declaration (ratio or absolute
    mode, per-signal overrides applied there). This class never
    derives thresholds from a supply voltage itself.
    """

    def __init__(self, t, v, thresholds):
        self.t, self.v = t, v
        self.lo, self.hi, self.mid = thresholds
        self.edges = []  # dicts: idx, dir (+1 rise / -1 fall), t_lo, t_hi, t_mid
        self._detect()

    def _cross(self, i, thr, direction, stop_idx=0):
        """Crossing of thr in `direction` nearest to sample index i
        (the detected state change), searching backward no farther
        than `stop_idx`. Returns an interpolated time, or None.

        `stop_idx` is the previous detected edge's sample index (0
        for the first edge). Detected edges strictly alternate, and
        the previous edge has already crossed the opposite
        hysteresis threshold, so this edge's threshold crossings
        must lie after it. Using that structural bound avoids a
        fixed-sample window: a fixed sample count (or an arbitrary
        time window) is sampling-rate dependent and can be shorter
        than a slow edge's rise time, losing its low-threshold
        crossing; the previous edge does not have that failure.

        Searching backward and taking the nearest crossing also
        avoids matching an earlier noise dip: a single-sample dip
        below the high threshold mid-rise must not become the
        edge's own crossing (the state machine itself ignores such
        dips — it only flips state on a full hi/lo crossing).
        Crossings after i cannot belong to this edge because the
        state change already happened at i.
        """
        v, t = self.v, self.t
        j = min(i, len(v) - 1)
        stop = max(0, stop_idx)
        while j > stop:
            a, b = v[j - 1], v[j]
            if direction > 0 and a < thr <= b:
                frac = (thr - a) / (b - a)
                return t[j - 1] + frac * (t[j] - t[j - 1])
            if direction < 0 and a > thr >= b:
                frac = (thr - a) / (b - a)
                return t[j - 1] + frac * (t[j] - t[j - 1])
            j -= 1
        return None

    def _detect(self):
        # v37.6 vectorized (Maintainer 2026-12-30 speed batch): the
        # state machine can only flip at the first sample of a
        # run above hi / below lo, so numpy finds those run
        # starts and Python walks only edge candidates instead
        # of every sample. Semantics identical to the former
        # per-sample loop (golden values locked by tests).
        v = np.asarray(self.v)
        hi, lo = self.hi, self.lo
        if len(v) == 0:
            return
        state = 1 if v[0] > hi else (-1 if v[0] < lo else 0)
        above = v > hi
        below = v < lo
        starts = np.flatnonzero(
            (above & ~np.concatenate(([False], above[:-1])))
            | (below & ~np.concatenate(([False], below[:-1]))))
        prev_idx = 0
        for i in starts:
            i = int(i)
            if i == 0:
                continue
            if state <= 0 and above[i]:
                state = 1
                d = 1
            elif state >= 0 and below[i]:
                state = -1
                d = -1
            else:
                continue
            self.edges.append({
                "idx": i, "dir": d,
                "t_lo": self._cross(i, lo, d, prev_idx),
                "t_hi": self._cross(i, hi, d, prev_idx),
                "t_mid": self._cross(i, self.mid, d, prev_idx),
            })
            prev_idx = i

    def crossings(self, thr, direction):
        """All threshold-crossing times in one direction (from edges).

        `thr` must be this channel's lo, hi or mid threshold value
        (identity of the stored crossing series is selected by
        equality with those three values)."""
        key = "t_lo" if thr == self.lo else ("t_hi" if thr == self.hi
                                             else "t_mid")
        return [e[key] for e in self.edges
                if e["dir"] == direction and e[key] is not None]

    def level_at(self, t0):
        """Channel level ('high'/'low'/'mid') at time t0 (nearest sample)."""
        i = int(np.searchsorted(self.t, t0))
        i = min(max(i, 0), len(self.v) - 1)
        v = self.v[i]
        if v > self.hi:
            return "high"
        if v < self.lo:
            return "low"
        return "mid"


def plateau(v, lo, hi):
    """Median low/high plateau levels (samples below lo / above hi)."""
    low = v[v < lo]
    high = v[v > hi]
    return (float(np.median(low)) if len(low) else None,
            float(np.median(high)) if len(high) else None)


# ---------------------------------------------------------------- judgment
# Boundary float tolerance (v37.9, Maintainer 2026-12-30): a value
# computed as e.g. 0.5999999999999874 against a 0.6 limit is
# float round-off, not a violation. Relative to the limit
# magnitude so it is unit-independent (us/ns/kHz/ms); the
# floor covers zero limits (tHD;DAT min 0).
BOUNDARY_REL_TOL = 1e-9


def margin_pass(margin, lo=None, hi=None):
    """Pass test for a margin, with boundary float tolerance.
    margin None (no limit / no instance) passes by convention
    of the callers. All verdict paths must use this, never a
    bare ``margin >= 0``."""
    if margin is None:
        return True
    scale = max(abs(lo) if lo is not None else 0.0,
                abs(hi) if hi is not None else 0.0, 1e-3)
    return margin >= -BOUNDARY_REL_TOL * scale


def judge(value, lo, hi):
    """Pass/Fail + margin per the frozen rules. Returns (pass, margin).
    margin >= 0 is Pass; margin < 0 is Fail, except a margin
    within the relative boundary tolerance of zero (float
    round-off at the limit) also passes. Blank side
    contributes nothing.
    value None (no instance in this capture) -> (None, None)."""
    if value is None:
        return None, None
    terms = []
    if lo is not None:
        terms.append(value - lo)
    if hi is not None:
        terms.append(hi - value)
    margin = min(terms) if terms else None
    return margin_pass(margin, lo, hi), margin


def put_result(results, worst_cases, name, instances,
               lo_lim=None, hi_lim=None, per_line=None,
               na_reason=None):
    """Record one item's result from its instance pool.

    instances: list of dicts {value, t0_us, t1_us, line} in the
    item's unit, already filtered by the caller's pool policy.
    Final value/margin/Pass-Fail come from the SINGLE WORST
    instance: smallest margin (judge()), tie-break smaller
    value. Median and the full instance list stay in the record
    as reference only and do not take part in the judgment.

    An empty pool is n/a, never a forced value: the record
    carries `na_reason` (caller-supplied prompt text, declared
    in the registry) as its status_reason. `results` and
    `worst_cases` are the caller's dicts, updated in place; the
    record is also returned so the caller can attach pool
    audit fields (exclusion counts and the like).
    """
    arr = [d for d in instances
           if d is not None and d.get("value") is not None]
    if not arr:
        results[name] = {"value": None, "margin": None, "pass": None,
                         "n": 0, "median": None, "instances": [],
                         "instance_detail": arr, "per_line": per_line,
                         "min_lim": lo_lim, "max_lim": hi_lim,
                         "worst": None, "status_reason": na_reason}
        return results[name]
    scored = []
    for d in arr:
        _, m = judge(d["value"], lo_lim, hi_lim)
        scored.append((m if m is not None else float("inf"),
                       d["value"], d))
    scored.sort(key=lambda s: (s[0], s[1]))
    m_worst, val, worst_d = scored[0]
    # coerce to plain Python types: judge() on numpy floats returns
    # numpy.bool_, which breaks `is True` counts and JSON output
    val = float(val)
    m_worst = None if m_worst is None else float(m_worst)
    vals = sorted(float(d["value"]) for d in arr)
    med = float(np.median(vals))
    p = bool(margin_pass(m_worst, lo_lim, hi_lim))
    t0, t1 = worst_d.get("t0_us"), worst_d.get("t1_us")
    if t0 is not None and t1 is not None:
        tmid = (t0 + t1) / 2.0
    else:
        tmid = t0 if t0 is not None else t1
    worst_rec = {"line": worst_d.get("line"),
                 "instance_time_us": tmid,
                 "instance_value": val,
                 "instance_t_lo_us": t0,
                 "instance_t_hi_us": t1}
    if worst_d.get("ack") is not None:
        worst_rec["ack"] = worst_d["ack"]
    for _k in ("txn", "byte", "bit"):
        if worst_d.get(_k) is not None:
            worst_rec[_k] = worst_d[_k]
    results[name] = {"value": val, "margin": m_worst, "pass": p,
                     "n": len(arr), "median": med, "instances": vals,
                     "instance_detail": arr, "per_line": per_line,
                     "min_lim": lo_lim, "max_lim": hi_lim,
                     "worst": worst_rec, "status_reason": None}
    if tmid is not None:
        worst_cases[name] = {"line": worst_d.get("line"),
                             "time_us": tmid, "value": val,
                             "median": med, "margin": m_worst,
                             "t_lo_us": t0, "t_hi_us": t1}
    return results[name]
