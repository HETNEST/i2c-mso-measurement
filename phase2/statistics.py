#!/usr/bin/env python3
"""
Phase 2 cross-capture statistics (D-1, the project owner 2026-12-10 16:39).

D-1 decision: statistics ARE included in Phase 2. Scope, exactly as
decided: aggregate the SAME item across MULTIPLE captures — mean,
standard deviation, min, max, and the count of Pass/Fail/n/a per
item. The per-capture worst-case judgment is UNCHANGED (the project owner
2026-12-10 10:50): each capture's Measurement Value is still its own
worst single instance; statistics never replace, re-judge, or
override a capture's value, margin, or Pass/Fail. Statistics are a
separate reporting layer computed from the per-capture results.

Aggregation rules (written here, not improvised later):
  * One capture contributes at most one value per item (its worst
    instance value — the same number the result table shows).
  * n/a captures (e.g. tBUF with no STOP->START pair) are EXCLUDED
    from that item's mean/std/min/max and counted separately as
    n_na; they are never treated as 0.
  * min/max here are the min/max of the per-capture worst values —
    i.e. the best and worst captures — not spec limits.
  * std is the SAMPLE standard deviation (ddof=1, divisor n-1), as
    fixed by the verification plan (update §3.1) and confirmed by
    the reviewer 2026-12-10 (F1): the population standard deviation (ddof=0)
    used in Stage 1 was wrong (systematic -18.4% at n=3). With a
    single capture (n=1) std is None — it must NOT be displayed as
    0.0, which would be misread as "perfectly stable" (TC-STA-04).
  * cross_capture_worst (TC-STA-02, F3): per item, the single worst
    instance across ALL captures (smallest margin), with the capture
    it came from, its anchor time and line. It is a reporting field
    only — it is NEVER written back into any single capture's result
    table (that table keeps that capture's own worst).
  * fSCL statistics use the report-pool values (post-stretching
    exclusion, fastest frequency), consistent with the result table.
  * 16 ns captures (Tek001) carry the same sampling caveat as their
    single-capture results: tr/tf statistics from mixed-dt captures
    are flagged "mixed sampling intervals — tr/tf std is indicative
    only" and the report must not present them as precision data.
"""
import math


def aggregate(captures):
    """Aggregate per-capture results.

    captures: list of {"name": str, "dt_ns": float|None,
                       "results": {item: result-dict}} where each
    result-dict has keys value (number|None), pass (True/False/None).
    Returns {item: stats-dict} with keys:
      n, n_pass, n_fail, n_na, mean, std, min, max, unit_note,
      values: {capture_name: value} (worst value per capture).
    Items present in ANY capture appear in the output.
    """
    items = []
    for c in captures:
        for item in c["results"]:
            if item not in items:
                items.append(item)
    out = {}
    for item in items:
        values = {}
        n_pass = n_fail = n_na = 0
        for c in captures:
            r = c["results"].get(item)
            if r is None or r.get("pass") is None:
                n_na += 1
                continue
            if r.get("pass") is True:
                n_pass += 1
            else:
                n_fail += 1
            if r.get("value") is not None:
                values[c["name"]] = r["value"]
        n = len(values)
        if n:
            vals = list(values.values())
            mean = sum(vals) / n
            # Sample standard deviation (ddof=1). n=1 -> None (TC-STA-04:
            # a single value has no spread; 0.0 would be misread as
            # "perfectly stable").
            if n >= 2:
                var = sum((v - mean) ** 2 for v in vals) / (n - 1)
                std = math.sqrt(var)
            else:
                std = None
            stats = {"n": n, "n_pass": n_pass, "n_fail": n_fail,
                     "n_na": n_na, "mean": mean, "std": std,
                     "min": min(vals), "max": max(vals),
                     "values": values}
        else:
            stats = {"n": 0, "n_pass": n_pass, "n_fail": n_fail,
                     "n_na": n_na, "mean": None, "std": None,
                     "min": None, "max": None, "values": values}
        dts = sorted({round(c["dt_ns"], 1) for c in captures
                      if c.get("dt_ns")})
        if len(dts) > 1 and item in ("tr", "tf"):
            stats["unit_note"] = ("mixed sampling intervals %s ns — "
                                  "tr/tf statistics are indicative only"
                                  % dts)
        out[item] = stats
    return out


def cross_capture_worst(captures):
    """Cross-capture worst (TC-STA-02, F3): per item, the single worst
    instance across ALL captures — the one with the smallest margin —
    with the capture it came from, its anchor time and line.

    captures: same shape as aggregate() input; each result-dict must
    carry margin (number|None) and worst {instance_time_us, line}.
    Returns {item: worst-dict|None}. None means the item is n/a in
    every capture. The returned worst is a reporting field only; it
    must never be written back into a single capture's result table.
    """
    items = []
    for c in captures:
        for item in c["results"]:
            if item not in items:
                items.append(item)
    out = {}
    for item in items:
        best = None  # (margin, value, capture, worst)
        for c in captures:
            r = c["results"].get(item)
            if r is None or r.get("pass") is None:
                continue
            margin = r.get("margin")
            if margin is None or r.get("value") is None:
                continue
            worst = r.get("worst") or {}
            cand = (float(margin), float(r["value"]), c["name"], worst)
            if best is None or (cand[0], cand[1]) < (best[0], best[1]):
                best = cand
        if best is None:
            out[item] = None
        else:
            margin, value, capture, worst = best
            out[item] = {
                "capture": capture,
                "value": value,
                "margin": margin,
                "pass": next(c["results"][item]["pass"]
                             for c in captures if c["name"] == capture),
                "instance_time_us": worst.get("instance_time_us"),
                "line": worst.get("line"),
                "packet_id": worst.get("packet_id"),
                "byte_index": worst.get("byte_index"),
            }
    return out


def format_stats_table(stats, items_order, units):
    """Render the statistics as plain-text rows for the run report.
    Returns a list of strings (one per item)."""
    lines = []
    for item in items_order:
        s = stats.get(item)
        if s is None:
            continue
        unit = units.get(item, "")
        if s["n"] == 0:
            lines.append("%-8s n/a in all captures (n_na=%d)"
                         % (item, s["n_na"]))
        else:
            # n=1: std is None — display "—" (TC-STA-04), never 0.0.
            std_s = ("%.4g" % s["std"]) if s["std"] is not None else "—"
            lines.append(
                "%-8s n=%d pass=%d fail=%d na=%d  mean=%.4g std=%s "
                "min=%.4g max=%.4g %s%s"
                % (item, s["n"], s["n_pass"], s["n_fail"], s["n_na"],
                   s["mean"], std_s, s["min"], s["max"], unit,
                   ("  [%s]" % s["unit_note"])
                   if s.get("unit_note") else ""))
    return lines
