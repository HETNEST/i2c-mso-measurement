#!/usr/bin/env python3
"""
Phase 2 cursors + screenshot — Stage 3, step 12 (design §2.2 step 12).

After measure() has computed the worst instances, set the scope
cursors on the Figure 38 anchors of each worst instance and save a
screenshot (SAVe:IMAGe) + the setup (SAVe:SETUp) for the record.

Command set (4-5-6 manual, PM SCPI report §1.7):
  DISplay:WAVEView1:CURSor:CURSOR1:FUNCtion VBArs   (p.570)
  DISplay:WAVEView1:CURSor:CURSOR1:SPLITMODE SPLIT (p.575 — Figure 38
      anchors usually span channels, e.g. SDA -> SCL)
  DISplay:WAVEView1:CURSor:CURSOR1:VBArs:APOSition <NR3 s>  (time of
      anchor A; definition page NOT located — G5, see below)
  DISplay:WAVEView1:CURSor:CURSOR1:VBArs:BPOSition <NR3 s>  (p.576)
  DISplay:WAVEView1:CURSor:CURSOR1:HBArs:APOSition <NR3 V>  (p.570)
  DISplay:WAVEView1:CURSor:CURSOR1:HBArs:BPOSition <NR3 V>  (p.571)
  DISplay:WAVEView1:CURSor:CURSOR1:STATE ON                (p.576)
Readbacks for cross-checking the anchor levels:
  VBArs:DELTa? (p.577), WAVEform:AVPOSition? / BVPOSition? (p.579).

G5 caveat (PM SCPI report, gap G5): VBArs:APOSition's definition
page was never located in the extracted manual text (only the p.13
old/new cross-reference lists it; BPosition is on p.576). Live
result (Maintainer, MSO46B, 2026-12-11, dry-run G5-1): the APOSition
write itself is accepted (ESR 0, no error) and DELTa? reads the
set interval, but WAVEform:AVPOSition? / BVPOSition? return
9.91E+37 — the scope's no-value sentinel — so the position
readback verification path is unverifiable and DELTa? is the
criterion. The BPosition + DELTa? fallback is therefore the G5
supported path for step 12; the commands generated here carry
verification="G5-fallback" and the fallback command set is
generated alongside and recorded in the execution log — never
silently swapped.

The local matplotlib zoom PNGs (Phase 1 plot_worst_zoom) are the
OFFLINE equivalent of the scope screenshot: they show the same worst
instance with the same Figure 38 anchors, and are what the HTML
report embeds. They are labelled as local renders, never as scope
screenshots.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_GOAL_DIR = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_GOAL_DIR, "phase1"))
import i2c_phase1 as p1  # noqa: E402

G5_NOTE = ("G5-fallback: VBArs:APOSition write accepted live "
           "(MSO46B 2026-12-11, ESR 0, DELTa? correct), but the "
           "WAVEform:AV/BVPOSition? readbacks return the 9.91E+37 "
           "no-value sentinel, so that verification path is "
           "unverifiable; DELTa? is the criterion and the BPosition "
           "+ DELTa? fallback below is the supported path.")

# Scope no-value sentinel for WAVEform position readbacks
# (confirmed live 2026-12-11). A readback at this magnitude
# means "no value", not a position.
NO_VALUE_SENTINEL = 9.91e37


def readback_is_no_value(reply):
    """True when a WAVEform position readback is the no-value
    sentinel (9.91E+37) rather than a real position."""
    try:
        return abs(float(str(reply).strip())) >= 9.0e37
    except (ValueError, TypeError):
        return False


def cursor_commands_for_item(item, worst, vdd, model="MSO46B"):
    """SCPI commands placing the cursors on one item's worst
    instance. Returns {"commands": [...], "fallback": [...],
    "readbacks": [...], "verification": "G5-fallback", "note": str}
    or {"commands": [], "note": ...} when the item has no instance.
    Anchor times are Figure 38 times (seconds); anchor levels are
    0.7xVDD (A) and 0.3xVDD (B)."""
    if worst is None:
        return {"commands": [], "fallback": [], "readbacks": [],
                "verification": "G5-fallback",
                "note": "%s has no measurable instance (n/a): no "
                        "cursors set" % item}
    t0 = worst.get("instance_t_lo_us")
    t1 = worst.get("instance_t_hi_us")
    if t0 is None and t1 is None:
        return {"commands": [], "fallback": [], "readbacks": [],
                "verification": "G5-fallback",
                "note": "%s worst instance has no anchor times" % item}
    if t0 is None:
        t0 = t1
    if t1 is None:
        t1 = t0
    if model in ("MDO32", "MDO34", "MDO3"):
        # MDO3 flat cursor tree (manual pp.254-260): single
        # source (no A/B split -- degraded explicitly in the
        # note), VBArs/HBArs POSITION1/2, DELTa? readback.
        cmds = [
            "CURSor:FUNCtion WAVEform",
            "CURSor:SOUrce CH1",
            "CURSor:VBArs:POSITION1 %r" % (t0 * 1e-6),
            "CURSor:VBArs:POSITION2 %r" % (t1 * 1e-6),
            "CURSor:HBArs:POSITION1 %r" % (0.7 * vdd),
            "CURSor:HBArs:POSITION2 %r" % (0.3 * vdd),
        ]
        return {"commands": cmds, "fallback": cmds,
                "readbacks": ["CURSor:VBArs:DELTa?"],
                "verification": "MDO3-manual",
                "note": ("MDO3 cursor path (manual pp.254-260); "
                         "single cursor source CH1 -- no A/B "
                         "split source on this series")}
    base = "DISplay:WAVEView1:CURSor:CURSOR1"
    cmds = [
        "%s:FUNCtion VBArs" % base,
        "%s:SPLITMODE SPLIT" % base,
        "%s:ASOUrce CH1" % base,
        "%s:BSOUrce CH2" % base,
        "%s:VBArs:APOSition %r" % (base, t0 * 1e-6),
        "%s:VBArs:BPOSition %r" % (base, t1 * 1e-6),
        "%s:HBArs:APOSition %r" % (base, 0.7 * vdd),
        "%s:HBArs:BPOSition %r" % (base, 0.3 * vdd),
        "%s:STATE ON" % base,
    ]
    # Fallback (G5): only BPosition is definition-page confirmed
    # (p.576); the interval is then read back with DELTa?.
    fallback = [
        "%s:FUNCtion VBArs" % base,
        "%s:VBArs:BPOSition %r" % (base, t1 * 1e-6),
        "%s:HBArs:BPOSition %r" % (base, 0.3 * vdd),
        "%s:STATE ON" % base,
    ]
    readbacks = ["%s:VBArs:DELTa?" % base,
                 "%s:WAVEform:AVPOSition?" % base,
                 "%s:WAVEform:BVPOSition?" % base]
    return {"commands": cmds, "fallback": fallback,
            "readbacks": readbacks, "verification": "G5-fallback",
            "note": G5_NOTE}


def fetch_scope_image(session, scope_filename, local_path,
                      timeout_s=30.0):
    """Read a screenshot file back from the instrument to the PC
    (5 Series HardCopy example pattern: SAVe:IMAGe to instrument
    disk -> *OPC? -> FILESystem:READFile -> read_raw; the caller
    then deletes the instrument file with FILESystem:DELEte).

    Returns the number of bytes written. The READFile reply may be
    an IEEE 488.2 binary block ("#<n><len><payload>") or raw bytes;
    the block header is stripped when present (same handling as
    event_table.fetch_event_table, G6-1). Raises on transport
    failure; the caller records a degraded screenshot, never a
    measurement failure.
    """
    from live_session import parse_ieee488_block, timeout_for_bytes
    raw = session.query_binary(
        'FILESystem:READFile "%s"' % scope_filename,
        timeout_s=max(timeout_s, timeout_for_bytes(2 * 1024 * 1024)))
    if isinstance(raw, bytes) and raw[:1] == b"#":
        try:
            raw, _ = parse_ieee488_block(raw)
        except ValueError:
            pass
    with open(local_path, "wb") as f:
        f.write(raw)
    return len(raw)


def _channel_worst_case(results, item, line):
    """Worst-instance record for one tr/tf channel, same rule as the
    engine put() and html_report.per_channel_worst: smallest margin
    via p1.judge(value, min_lim, max_lim), tie-break smaller value.
    Returns a plot_worst_zoom wc dict, or None when the channel has
    no instance (never substitute the combined worst)."""
    r = results.get(item) or {}
    pool = [d for d in (r.get("instance_detail") or [])
            if d.get("line") == line and d.get("value") is not None]
    if not pool:
        return None
    scored = []
    for d in pool:
        _, m = p1.judge(d["value"], r.get("min_lim"), r.get("max_lim"))
        scored.append((m if m is not None else float("inf"),
                       d["value"], d))
    scored.sort(key=lambda s: (s[0], s[1]))
    margin, value, worst_d = scored[0]
    t0, t1 = worst_d.get("t0_us"), worst_d.get("t1_us")
    if t0 is not None and t1 is not None:
        tmid = (t0 + t1) / 2.0
    else:
        tmid = t0 if t0 is not None else t1
    if tmid is None:
        return None
    vals = sorted(float(d["value"]) for d in pool)
    n = len(vals)
    median = (vals[n // 2] if n % 2
              else (vals[n // 2 - 1] + vals[n // 2]) / 2.0)
    return {"line": line, "time_us": tmid, "value": float(value),
            "median": median,
            "margin": None if margin is None else float(margin),
            "t_lo_us": t0, "t_hi_us": t1}


def worst_zoom_pngs(t, scl, sda, vdd, results, detail, outdir, name,
                    order=None, registry=None):
    """Local matplotlib zoom PNGs (Phase 1 plot_worst_zoom) for every
    measured item — the offline equivalent of the scope screenshot
    for the HTML report. Returns {item: path}.

    tr/tf also get per-channel zooms (Maintainer 2026-12-14 HTML point 4):
    keys "tr(SCL)"/"tr(SDA)"/"tf(SCL)"/"tf(SDA)", each channel's OWN
    worst instance, files <name>_zoom_tr(SCL).png etc. A channel
    with no instance gets no file (HTML then shows n/a + reason,
    never the combined instance passed off as the channel's)."""
    os.makedirs(outdir, exist_ok=True)
    out = {}
    for item in (order if order is not None
                 else p1.TABLE11_ORDER):
        wc = detail.get("worst_cases", {}).get(item)
        if wc is None:
            continue
        path = os.path.join(outdir, "%s_zoom_%s.png" % (name, item))
        p1.plot_worst_zoom(t, scl, sda, vdd, item, wc, results[item],
                           path, "%s — worst-case %s zoom-in (%s)"
                           % (name, item, wc["line"]),
                           reg=registry)
        out[item] = path
    for item in ("tr", "tf"):
        for line in ("SCL", "SDA"):
            label = "%s(%s)" % (item, line)
            wc = _channel_worst_case(results, item, line)
            if wc is None:
                continue
            path = os.path.join(outdir, "%s_zoom_%s.png" % (name, label))
            p1.plot_worst_zoom(
                t, scl, sda, vdd, item, wc, results[item], path,
                "%s — worst-case %s zoom-in (%s)" % (name, label, line),
                reg=registry)
            out[label] = path
    return out
