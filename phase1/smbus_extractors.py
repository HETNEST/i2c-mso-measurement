#!/usr/bin/env python3
"""SMBus protocol pack: 14-item instance extraction (v37).

Limits/pool policies are declared in smbus_profile_v2.json
(SMBus Specification 3.3.1 Table 2 + Tables 3/4 fixed
thresholds). Shared two-wire timing items (tHIGH, tHD;STA,
tSU;STA, tSU;STO, tBUF, tHD;DAT, tSU;DAT) reuse the
anchor-identical extractors from i2c_extractors with the
SMBus absolute thresholds (VIL 0.8 V / VIH 1.35 V, legacy
2.1 V) supplied through the context -- the anchor *levels*
differ, the interval definitions do not. SMBus-specific
judgment lives here and is NOT inherited from I2C:

  * fSMB has a real 10 kHz lower limit for periodic clocking
    (Table 2 Note 1, section 5.3.3). Idle intervals are not
    clock periods. An isolated non-periodic extended cycle
    is exempt from fSMB,MIN and is judged instead by the
    stretch/timeout items; consecutive extended cycles are
    periodic slow clocking and fail below 10 kHz. The I2C
    suspected-stretch report exclusion is not used.
  * tLOW:TEXT (25 ms/message, target) and tLOW:CEXT
    (10 ms/byte, controller) are graded per spec in
    smbus_stretch (v37.15): separate windows, dual values
    (raw combined low total + extension estimate beyond
    tLOW,MIN, biased high), a per-byte tLOW,MIN critical
    band, and attribution grading -- combined over-limit
    without the user-declared premise (full-speed
    counterpart + sole target) is INDETERMINATE /
    unattributed, never a device Fail; with the premise
    declared it Fails the corresponding device. Nothing is
    excluded to make a stretched capture pass.
  * tTIMEOUT judges the longest single clock low inside a
    message against 25 ms (tTIMEOUT,MIN; 35 ms is the
    reset-ready deadline, not an allowed low): over 25 ms
    is a bus-level TIMEOUT_EVENT, not a device Fail.
  * An incomplete segment (message/byte cut by capture end,
    or a clock low still ongoing) that has not yet exceeded
    its limit is inconclusive: the item is NA with a
    long-window prompt, even when complete segments in the
    same capture pass -- a truncated capture must never read
    as an overall Pass. An incomplete segment already over
    the limit is proven over-limit and keeps its graded
    verdict (Fail only with the premise declared).
  * tr/tf are measured between (VIL,MAX-0.15 V) and
    (VIH,MIN+0.15 V) (Table 2 Note 7) on dedicated edge
    detectors, with no minimum.
  * No tVD;DAT / tVD;ACK items exist in SMBus.
"""
import bisect

import numpy as np

import i2c_extractors as _shared
import smbus_stretch as _stretch


class SMBusExtractionContext(_shared.ExtractionContext):
    """ExtractionContext plus SMBus edge detectors / bounds.

    `scl_edge`/`sda_edge` are ChannelEdges at the Table 2
    Note 7 measurement levels (lo-0.15, hi+0.15); `t_end`
    is the capture end in seconds (ongoing-low judgment).
    The inherited tlow_pool() is I2C-only (it requires the
    suspected-stretch heuristic declaration) and is never
    called by this pack."""

    def __init__(self, *args, scl_edge=None, sda_edge=None,
                 t_end=None, attribution_premise=False,
                 **kwargs):
        super().__init__(*args, **kwargs)
        self.scl_edge = scl_edge
        self.sda_edge = sda_edge
        self.t_end = t_end
        # v37.15 user declaration: full-speed counterpart +
        # sole target, so an over-limit combined extension
        # may be attributed to the corresponding device.
        # Default False = premise not established.
        self.attribution_premise = bool(attribution_premise)
        self._lows = None
        self._messages = None

    # -- all SCL low periods (complete + ongoing) -------------
    def lows(self):
        """[{fall, rise|None, dur_us, ongoing}] time-ordered.

        A low still ongoing at capture end has rise=None and
        dur_us measured to the capture end."""
        if self._lows is None:
            rise_lo = self.scl_crossings(self.lo, +1)
            fall_lo = self.scl_crossings(self.lo, -1)
            out = []
            for f in fall_lo:
                i = bisect.bisect_right(rise_lo, f)
                if i < len(rise_lo):
                    out.append({"fall": f, "rise": rise_lo[i],
                                "dur_us": (rise_lo[i] - f) * 1e6,
                                "ongoing": False})
                elif self.t_end is not None and self.t_end > f:
                    out.append({"fall": f, "rise": None,
                                "dur_us": (self.t_end - f) * 1e6,
                                "ongoing": True})
            self._lows = out
        return self._lows

    def messages(self):
        """[{start, stop|None, sr:[...]}] per message.

        A message runs from a non-repeated START to its STOP
        (Sr segments stay inside the same message, Table 2
        Note 5). stop=None: capture ended mid-message."""
        if self._messages is None:
            sr = set(self.sr_times)
            starts = [s for s in self.starts if s not in sr]
            out = []
            for i, s in enumerate(starts):
                nxt = starts[i + 1] if i + 1 < len(starts) else None
                j = bisect.bisect_right(self.stops, s)
                stop = (self.stops[j] if j < len(self.stops)
                        and (nxt is None or self.stops[j] < nxt)
                        else None)
                a = bisect.bisect_right(self.sr_times, s)
                b = (bisect.bisect_left(self.sr_times, stop)
                     if stop is not None else len(self.sr_times))
                out.append({"start": s, "stop": stop,
                            "sr": self.sr_times[a:b]})
            self._messages = out
        return self._messages

    def lows_in(self, t0, t1):
        """Low periods whose fall lies in (t0, t1); t1 None =
        capture end. Bisect on cached fall times (v37.17:
        per-byte full scans were O(bytes x lows))."""
        lows = self.lows()
        if getattr(self, "_low_falls", None) is None:
            self._low_falls = [d["fall"] for d in lows]
        a = bisect.bisect_right(self._low_falls, t0)
        b = (bisect.bisect_left(self._low_falls, t1)
             if t1 is not None else len(lows))
        return lows[a:b]


def _extraction(ctx, item_id, instances, per_line=None, audit=None):
    return {"instances": instances,
            "judge_min": ctx.items[item_id]["min"],
            "judge_max": ctx.items[item_id]["max"],
            "per_line": per_line, "audit": audit or {}}


def _tlow_min_us(ctx):
    return float(ctx.items["tLOW"]["min"])


# ---------------------------------------------------------------- tLOW
def extract_tlow(ctx):
    """All SCL LOW periods (complete ones; an ongoing low at
    capture end has no measured period yet and is judged by
    tTIMEOUT/stretch items if already over their limits)."""
    insts = [{"value": d["dur_us"], "t0_us": d["fall"] * 1e6,
              "t1_us": d["rise"] * 1e6, "line": "SCL"}
             for d in ctx.lows() if not d["ongoing"]]
    return _extraction(ctx, "tLOW", insts)


# ---------------------------------------------------------------- tr/tf
def _edge_item(ctx, item_id, rising):
    per_line_vals = {}
    for line, ch in (("SCL", ctx.scl_edge), ("SDA", ctx.sda_edge)):
        vals = []
        for e in ch.edges:
            if rising and e["dir"] > 0 and e["t_lo"] and e["t_hi"]:
                vals.append(((e["t_hi"] - e["t_lo"]) * 1e9,
                             e["t_lo"] * 1e6, e["t_hi"] * 1e6))
            if not rising and e["dir"] < 0 and e["t_lo"] and e["t_hi"]:
                vals.append(((e["t_lo"] - e["t_hi"]) * 1e9,
                             e["t_lo"] * 1e6, e["t_hi"] * 1e6))
        per_line_vals[line] = vals
    insts, per_line = [], {}
    for line, vals in per_line_vals.items():
        durs = [v[0] for v in vals]
        per_line[line] = {
            "median": float(np.median(durs)) if durs else None,
            "n": len(vals)}
        for v in vals:
            insts.append({"value": v[0], "t0_us": v[1],
                          "t1_us": v[2], "line": line})
    return _extraction(ctx, item_id, insts, per_line=per_line)


def extract_tr(ctx):
    return _edge_item(ctx, "tr", rising=True)


def extract_tf(ctx):
    return _edge_item(ctx, "tf", rising=False)


# ---------------------------------------------------------------- fSMB
def extract_fsmb(ctx):
    """Bit-clock periods within a message (idle/STOP-setup/
    Sr-crossing excluded structurally, as in the shared
    structure layer). Extended cycle = period > 100 us
    (1/fSMB,MIN). Isolated extended cycles are non-periodic
    extension (Table 2 Note 1): excluded from the fSMB pool,
    retained in JSON, judged by stretch/timeout items.
    Runs of >=2 consecutive extended cycles are periodic
    slow clocking and stay in the pool (fail < 10 kHz)."""
    bit_rises = [r for r in ctx.struct["rise_class"]
                 if r["kind"] == "bit_clock"]
    periods = []
    for r0, r1 in zip(bit_rises[:-1], bit_rises[1:]):
        if r0["txn"] != r1["txn"]:
            continue
        t0, t1 = r0["t_lo"], r1["t_lo"]
        if t1 <= t0:
            continue
        if any(t0 < s < t1 for s in ctx.sr_times):
            continue
        periods.append({
            "value": 1.0 / (t1 - t0) / 1e3,
            "period_us": (t1 - t0) * 1e6,
            "t0_us": t0 * 1e6, "t1_us": t1 * 1e6,
            "line": "SCL", "txn": r0["txn"],
            "byte": r0["byte"], "bit": r0["bit"]})
    # classify extended runs (consecutive in pool order and
    # same transaction)
    i = 0
    while i < len(periods):
        if periods[i]["period_us"] <= 100.0:
            periods[i]["extended"] = False
            i += 1
            continue
        j = i
        while (j < len(periods)
               and periods[j]["period_us"] > 100.0
               and periods[j]["txn"] == periods[i]["txn"]):
            j += 1
        run = periods[i:j]
        for d in run:
            d["extended"] = True
            d["periodic_extension"] = len(run) >= 2
            d["excluded_from_fsmb_report"] = len(run) < 2
            if len(run) < 2:
                d["exclusion_reason"] = (
                    "non-periodic clock extension (SMBus 3.3.1 "
                    "Table 2 Note 1): judged by tLOW:TEXT/"
                    "tLOW:CEXT/tTIMEOUT, not fSMB,MIN")
        i = j
    for d in periods:
        d.setdefault("periodic_extension", False)
        d.setdefault("excluded_from_fsmb_report", False)
    report = [d for d in periods
              if not d["excluded_from_fsmb_report"]]
    excluded = [d for d in periods
                if d["excluded_from_fsmb_report"]]
    full_vals = sorted(float(d["value"]) for d in periods)
    audit = {
        "instance_detail": periods,
        "instances_full_pool": full_vals,
        "median_full_pool": (float(np.median(full_vals))
                             if full_vals else None),
        "n_full_pool": len(periods),
        "excluded_count": len(excluded),
        "excluded_instances": excluded,
        "exclusion_reason": (
            "Isolated non-periodic extended cycles are exempt "
            "from fSMB,MIN (Table 2 Note 1) and judged by "
            "tLOW:TEXT/tLOW:CEXT/tTIMEOUT."),
    }
    if not report and excluded:
        audit["status_reason"] = (
            "本次擷取的時脈週期皆為單次延伸週期，無法判定 fSMB，"
            "請延長擷取時間後重新量測")
        audit["na_code"] = "non_periodic_only"
    return _extraction(ctx, "fSMB", report, audit=audit)


# ------------------------------------------------- stretch / timeout
def _extension_ms(ctx, lows):
    """(ext_est_ms, combined_ext_ms, band_ms) for one window.

    combined_ext_ms is the raw combined clock-low total;
    ext_est_ms deducts tLOW,MIN per cycle (clipped at zero),
    the extension estimate -- both biased high, see
    smbus_stretch.  band_ms is the critical band: the
    per-byte tLOW,MIN cumulative amount, n_cycles * tLOW,MIN
    (9 cycles per byte)."""
    tmin = _tlow_min_us(ctx)
    ext_us = sum(max(0.0, d["dur_us"] - tmin) for d in lows)
    total_us = sum(d["dur_us"] for d in lows)
    band_ms = len(lows) * tmin / 1e3
    return ext_us / 1e3, total_us / 1e3, band_ms


def _attribution(item_id, verdict, premise):
    if verdict == _stretch.FAIL and premise:
        return (_stretch.ATTR_CONTROLLER
                if item_id == "tLOW:CEXT"
                else _stretch.ATTR_TARGET)
    if verdict == _stretch.NA:
        return _stretch.ATTR_NA
    return _stretch.ATTR_UNATTRIBUTED


def _aggregate(ctx, item_id, segments, na_prompt):
    """Grade one stretch item over its windows (v37.15).

    segments: [{t0, t1|None, complete, lows, txn, byte?,
    window, sr_segments?}].  Each window is classified by
    smbus_stretch.classify_extension; the item verdict is
    the highest-priority window verdict
    (FAIL > INDETERMINATE > NA > PASS), so a truncated
    window downgrades a passing capture to NA, a proven
    over-limit window keeps FAIL/INDETERMINATE, and complete
    passing windows never mask either.  The report pool
    handed to put_result holds only the worst window when
    the item verdict is PASS/FAIL/INDETERMINATE (value =
    that window's ext_est_ms, margin = limit - estimate);
    an NA item keeps the empty pool (value None) with every
    window retained in the audit detail."""
    limit = ctx.items[item_id]["max"]
    premise = bool(getattr(ctx, "attribution_premise", False))
    excluded, detail = [], []
    for seg in segments:
        ext_ms, combined_ms, band_ms = _extension_ms(
            ctx, seg["lows"])
        verdict, reason = _stretch.classify_extension(
            ext_ms, limit, band_ms, premise,
            complete=bool(seg["complete"]))
        t1 = seg["t1"] if seg["t1"] is not None else ctx.t_end
        inst = {"value": ext_ms,
                "t0_us": seg["t0"] * 1e6,
                "t1_us": (t1 * 1e6 if t1 is not None else None),
                "line": "SCL", "txn": seg.get("txn"),
                "n_cycles": len(seg["lows"]),
                "total_low_ms": combined_ms,
                "combined_ext_ms": combined_ms,
                "ext_est_ms": ext_ms,
                "band_ms": band_ms,
                "window": seg.get("window"),
                "attribution": _attribution(
                    item_id, verdict, premise),
                "verdict": verdict,
                "verdict_reason": reason,
                "complete": bool(seg["complete"])}
        if seg.get("byte") is not None:
            inst["byte"] = seg["byte"]
        if seg.get("sr_segments") is not None:
            inst["sr_segments"] = seg["sr_segments"]
        detail.append(inst)
        if verdict == _stretch.NA:
            inst["excluded_from_report"] = True
            inst["exclusion_reason"] = (
                "incomplete segment at capture end; extension "
                "has not exceeded the limit, so no verdict yet")
            excluded.append(inst)
    verdict = _stretch.worst_verdict(
        [d["verdict"] for d in detail])
    # Worst window: highest verdict priority, then largest
    # estimate (smallest margin), tie-break earlier window.
    worst = None
    if detail:
        worst = sorted(
            detail,
            key=lambda d: (
                -_stretch._PRIORITY[d["verdict"]],
                -d["ext_est_ms"], d["t0_us"]))[0]
    audit = {"instance_detail": detail,
             "n_full_pool": len(detail),
             "n_windows": len(detail),
             "excluded_count": len(excluded),
             "excluded_instances": excluded,
             "verdict": verdict,
             "attribution_premise": premise}
    if worst is not None:
        audit.update({
            "combined_ext_ms": worst["combined_ext_ms"],
            "ext_est_ms": worst["ext_est_ms"],
            "band_ms": worst["band_ms"],
            "window": worst["window"],
            "attribution": worst["attribution"],
            "verdict_reason": worst["verdict_reason"],
            "n_cycles": worst["n_cycles"]})
        if worst.get("sr_segments") is not None:
            audit["sr_segments"] = worst["sr_segments"]
    if verdict == _stretch.NA:
        if excluded:
            audit["status_reason"] = na_prompt
            audit["na_code"] = "incomplete_segment"
        report = []
    else:
        report = [worst]
    return _extraction(ctx, item_id, report, audit=audit)


def extract_tlow_text(ctx):
    """Per-message window: initial START to STOP, repeated
    START does not reset it (Table 2 Note 5 inference, see
    smbus_stretch); per-Sr-segment values are reference
    only and never judged against 25 ms on their own."""
    segments = []
    for txn, msg in enumerate(ctx.messages()):
        sr_segments = []
        bounds = [msg["start"]] + list(msg["sr"])
        for i, b0 in enumerate(bounds):
            b1 = (bounds[i + 1] if i + 1 < len(bounds)
                  else msg["stop"])
            ext_ms, combined_ms, _band = _extension_ms(
                ctx, ctx.lows_in(b0, b1))
            sr_segments.append({
                "segment": i + 1,
                "combined_ext_ms": combined_ms,
                "ext_est_ms": ext_ms,
                "reference_only": True})
        segments.append({
            "t0": msg["start"], "t1": msg["stop"],
            "complete": msg["stop"] is not None,
            "lows": ctx.lows_in(msg["start"], msg["stop"]),
            "txn": txn,
            "window": "initial START-STOP (Sr not reset)",
            "sr_segments": sr_segments})
    return _aggregate(
        ctx, "tLOW:TEXT", segments,
        "本次擷取含未完成的訊息區間（擷取結束時尚未 STOP）"
        "且延伸時間尚未超限，無法判定 tLOW:TEXT，"
        "請使用長視窗（50 ms 以上）重新擷取")


def extract_tlow_cext(ctx):
    """Byte segments: START-to-ACK, ACK-to-ACK, ACK-to-STOP
    (Note 6); an Sr also closes a segment (aborted byte)."""
    ack_rises = [r for r in ctx.struct["rise_class"]
                 if r["kind"] == "bit_clock" and r["bit"] == 9
                 and r["t_mid"] is not None]
    segments = []
    for txn, msg in enumerate(ctx.messages()):
        # (time, kind) bounds; kind names the window edges.
        bounds = [(msg["start"], "START")]
        bounds += [(r["t_mid"], "ACK") for r in ack_rises
                   if msg["start"] < r["t_mid"]
                   and (msg["stop"] is None
                        or r["t_mid"] < msg["stop"])]
        bounds += [(x, "Sr") for x in msg["sr"]]
        bounds = sorted(set(bounds))
        for bi, (b0, kind0) in enumerate(bounds):
            if bi + 1 < len(bounds):
                b1, kind1 = bounds[bi + 1]
                complete = True
            else:
                b1 = msg["stop"]
                kind1 = "STOP" if b1 is not None else "capture end"
                complete = msg["stop"] is not None
            segments.append({
                "t0": b0, "t1": b1, "complete": complete,
                "lows": ctx.lows_in(b0, b1),
                "txn": txn, "byte": bi + 1,
                "window": "%s-%s" % (kind0, kind1)})
    return _aggregate(
        ctx, "tLOW:CEXT", segments,
        "本次擷取含未完成的位元組區間且延伸時間尚未超限，"
        "無法判定 tLOW:CEXT，"
        "請使用長視窗（50 ms 以上）重新擷取")


def extract_ttimeout(ctx):
    """Longest single clock low inside a message vs 25 ms.
    Over tTIMEOUT,MIN is a bus-level TIMEOUT_EVENT (over
    35 ms every device should already have reset), never a
    device Fail.  A low still ongoing at capture end and
    not yet over the limit is NA with a long-window prompt
    unless another low already proves a timeout event;
    complete passing lows must not mask it."""
    limit = ctx.items["tTIMEOUT"]["max"]
    excluded, detail = [], []
    for txn, msg in enumerate(ctx.messages()):
        for d in ctx.lows_in(msg["start"], msg["stop"]):
            value = d["dur_us"] / 1e3
            verdict, reason = _stretch.classify_timeout(
                value, limit, complete=not d["ongoing"])
            inst = {"value": value,
                    "t0_us": d["fall"] * 1e6,
                    "t1_us": ((d["rise"] if d["rise"] is not None
                               else ctx.t_end) * 1e6),
                    "line": "SCL", "txn": txn,
                    "ongoing": bool(d["ongoing"]),
                    "combined_ext_ms": value,
                    "ext_est_ms": value,
                    "window": "single clock low",
                    "attribution": (
                        _stretch.ATTR_BUS_TIMEOUT
                        if verdict == _stretch.TIMEOUT_EVENT
                        else _stretch.ATTR_BUS
                        if verdict == _stretch.PASS
                        else _stretch.ATTR_NA),
                    "verdict": verdict,
                    "verdict_reason": reason,
                    "reset_expected": bool(value > 35.0)}
            detail.append(inst)
            if verdict == _stretch.NA:
                inst["excluded_from_report"] = True
                inst["exclusion_reason"] = (
                    "clock low still ongoing at capture end; "
                    "not yet over tTIMEOUT,MIN")
                excluded.append(inst)
    verdict = _stretch.worst_verdict(
        [d["verdict"] for d in detail])
    worst = None
    if detail:
        worst = sorted(
            detail,
            key=lambda d: (
                -_stretch._PRIORITY[d["verdict"]],
                -d["value"], d["t0_us"]))[0]
    audit = {"instance_detail": detail,
             "n_full_pool": len(detail),
             "n_windows": len(detail),
             "excluded_count": len(excluded),
             "excluded_instances": excluded,
             "verdict": verdict,
             "attribution_premise": bool(
                 getattr(ctx, "attribution_premise", False))}
    if worst is not None:
        audit.update({
            "combined_ext_ms": worst["combined_ext_ms"],
            "ext_est_ms": worst["ext_est_ms"],
            "window": worst["window"],
            "attribution": worst["attribution"],
            "verdict_reason": worst["verdict_reason"],
            "reset_expected": worst["reset_expected"]})
    if verdict == _stretch.NA:
        if excluded:
            audit["status_reason"] = (
                "擷取結束時 SCL 仍為低電位且尚未超過 25 ms，無法判定 "
                "tTIMEOUT，請使用長視窗（50 ms 以上）重新擷取")
            audit["na_code"] = "ongoing_low"
        report = []
    else:
        report = [worst]
    return _extraction(ctx, "tTIMEOUT", report, audit=audit)


def extract_thd_dat(ctx):
    """tHD;DAT in ns (Table 2 unit). The shared extractor
    returns us; convert instances to ns for SMBus only --
    the I2C item keeps its us presentation."""
    out = _shared.extract_thd_dat(ctx)
    for inst in out["instances"]:
        inst["value"] = inst["value"] * 1000.0
    return out


EXTRACTORS = {
    "fSMB": extract_fsmb,
    "tHD;STA": _shared.extract_thd_sta,
    "tLOW": extract_tlow,
    "tHIGH": _shared.extract_thigh,
    "tSU;STA": _shared.extract_tsu_sta,
    "tHD;DAT": extract_thd_dat,
    "tSU;DAT": _shared.extract_tsu_dat,
    "tr": extract_tr,
    "tf": extract_tf,
    "tSU;STO": _shared.extract_tsu_sto,
    "tBUF": _shared.extract_tbuf,
    "tLOW:TEXT": extract_tlow_text,
    "tLOW:CEXT": extract_tlow_cext,
    "tTIMEOUT": extract_ttimeout,
}
EXTRACTION_ORDER = [
    "fSMB", "tHD;STA", "tLOW", "tHIGH", "tSU;STA", "tHD;DAT",
    "tSU;DAT", "tr", "tf", "tSU;STO", "tBUF",
    "tLOW:TEXT", "tLOW:CEXT", "tTIMEOUT",
]


def extract_instances(item_id, ctx):
    return EXTRACTORS[item_id](ctx)
