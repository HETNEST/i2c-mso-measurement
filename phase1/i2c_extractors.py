#!/usr/bin/env python3
"""I2C protocol pack: 13-item instance extraction (stage 1.6).

This module is the I2C protocol pack's extraction layer: one
extractor per Table 11 item, executing the pool policy each
item declares in the registry (i2c_profile_v2.json
pool_policy / na_policy). It consumes the platform context
explicitly -- registry dict, evaluated items, the two
ChannelEdges detectors, the two-wire structure layer output
(twowire_structure.classify_structure) and the evaluated
threshold volts per line -- and reads no module globals, no
registry file and no GUI/report code. The platform judgment
(platform_core.put_result) stays with the caller: an
extractor returns

    {"instances": [...],        # report pool, item unit
     "judge_min": ..., "judge_max": ...,
     "per_line": {...} | None,  # tr/tf only
     "audit": {...}}            # result-record fields merged
                                # after put_result, in order
                                # (full pool, exclusion
                                # counts/reasons, n/a code)

Frozen rules executed here (Maintainer rulings, do not relax):
worst-single-instance judgment (platform put_result), fSCL
max-only margin + suspected-stretch report-pool exclusion,
tVD;ACK ACK-only pool + handover worst valid point,
fragment bits excluded from both tVD pools, no START ->
tVD n/a with prompt, Figure 38 anchors (0.3/0.7*VDD per
item; event classification keeps mid), tf min formula
20*(VDD/5.5) via the registry limits evaluation.

Extraction order in measure() (EXTRACTION_ORDER) is the
historical put order, preserved so result/worst-case dict
insertion order is unchanged; shared sub-pools (tLOW pool
for the fSCL stretch heuristic, data-bit windows for
tHD;DAT/tVD) are computed once on the context and cached.
"""
import bisect

import numpy as np


def _to_unit(seconds, unit):
    return seconds * 1e9 if unit == "ns" else (
        seconds * 1e6 if unit == "us" else seconds)


def _last_before(tt, times):
    # times is sorted ascending; O(log n) via bisect. (The old
    # linear scan is O(n) per call and O(n^2) over a whole
    # capture -- harmless at 156k samples, unusable at 12.5M.)
    i = bisect.bisect_left(times, tt) - 1
    return times[i] if i >= 0 else None


def _first_after(tt, times):
    i = bisect.bisect_right(times, tt)
    return times[i] if i < len(times) else None


def _registry_entry(reg, item_id):
    for entry in reg["items"]:
        if entry["id"] == item_id:
            return entry
    raise ValueError("item %r not declared in registry"
                     % (item_id,))


class ExtractionContext:
    """Explicit platform context for one capture's extraction.

    Everything an extractor may read arrives here: `reg`
    (validated registry dict), `items` (limits evaluated for
    mode/VDD), `scl`/`sda` (platform ChannelEdges), `struct`
    (twowire_structure.classify_structure output) and the
    evaluated threshold volts per line (`scl_thresholds` /
    `sda_thresholds`, (lo, hi, mid)). `lo`/`hi` are the SCL
    thresholds, the historical anchor volts for SCL crossing
    lists. Shared derived state (crossing lists, idle marks,
    SDA mid index, data-bit windows, tLOW pool) is built
    lazily once and cached on the context -- never in module
    globals -- so extractors share one computation and one
    instance-object identity where the pre-1.6 inline code
    did."""

    def __init__(self, reg, items, scl, sda, struct,
                 scl_thresholds, sda_thresholds):
        self.reg = reg
        self.items = items
        self.scl = scl
        self.sda = sda
        self.struct = struct
        self.scl_thresholds = scl_thresholds
        self.sda_thresholds = sda_thresholds
        self.lo, self.hi = scl_thresholds[0], scl_thresholds[1]
        self._scl_crossings = {}
        self._idle_marks = None
        self._sda_mid = None
        self._tlow_pool = None
        self._data_windows = None
        self._footnote2_violations = None

    # -- structure-layer views -------------------------------------
    @property
    def starts(self):
        return self.struct["starts"]

    @property
    def stops(self):
        return self.struct["stops"]

    @property
    def sr_times(self):
        return self.struct["sr_times"]

    # anchor maps: mid time -> edge dict (Figure 38 anchor times)
    @property
    def sda_fall_by_mid(self):
        return self.struct["sda_fall_by_mid"]

    @property
    def sda_rise_by_mid(self):
        return self.struct["sda_rise_by_mid"]

    @property
    def scl_fall_by_mid(self):
        return self.struct["scl_fall_by_mid"]

    # -- SCL threshold crossing lists (Figure 38 anchors) ----------
    def scl_crossings(self, thr, direction):
        """Cached scl.crossings(thr, direction); thr is self.lo
        or self.hi (SCL anchor volts)."""
        key = (thr, direction)
        if key not in self._scl_crossings:
            self._scl_crossings[key] = self.scl.crossings(
                thr, direction)
        return self._scl_crossings[key]

    # -- SDA mid index (single build, shared) ----------------------
    def sda_mid_index(self):
        """(sda_mid, sda_mid_times, sda_by_mid), built once.

        Stage 1.6 convergence (1.4 minor): the pre-1.6 code
        built sda_by_mid inline in measure() on top of the
        structure layer's direction-split anchor maps; the
        pack now builds ONE all-directions mid index on the
        context and shares it between the data-bit windows
        and tSU;DAT. The structure maps stay direction-split
        for START/STOP anchor lookup."""
        if self._sda_mid is None:
            sda_mid = [(e["t_mid"], e["dir"])
                       for e in self.sda.edges
                       if e["t_mid"] is not None]
            sda_mid_times = [tm for tm, _ in sda_mid]
            sda_by_mid = {e["t_mid"]: e for e in self.sda.edges
                          if e["t_mid"] is not None}
            self._sda_mid = (sda_mid, sda_mid_times, sda_by_mid)
        return self._sda_mid

    # -- data-bit windows (tHD;DAT / tVD shared) -------------------
    def data_windows(self):
        """Per-bit SDA transition windows, computed once.

        One window per counted bit slot (structure layer) that
        has at least one SDA transition in (SCL fall, SCL
        rise) with a low-threshold crossing on the first
        transition: {r_prev, is_ack, is_fragment, bit_val,
        f_prev_lo (SCL falling @30%), trans (SDA edge dicts
        in time order)}. Classification (bit counting, decode
        sampling) keeps mid logic; timing anchors follow
        Figure 38 (Verifier §1.1). SDA mid transitions while SCL
        is low are data/ACK drives. Also tallies footnote
        [2] violations (see footnote2_violations)."""
        if self._data_windows is None:
            _sda_mid, sda_mid_times, sda_by_mid = \
                self.sda_mid_index()
            scl_mid_falls = self.struct["scl_mid_falls"]
            windows = []
            footnote2_violations = 0
            for slot in self.struct["bit_slots"]:
                r_prev = slot["r_prev"]
                # SDA transition after the fall that preceded
                # this rise: find the fall before r_prev
                i = bisect.bisect_left(scl_mid_falls, r_prev) - 1
                if i < 0:
                    continue
                f_prev = scl_mid_falls[i]
                f_edge = self.scl_fall_by_mid.get(f_prev)
                if f_edge is None or f_edge["t_lo"] is None:
                    continue
                f_prev_lo = f_edge["t_lo"]
                j = bisect.bisect_right(sda_mid_times, f_prev)
                trans = []
                while (j < len(sda_mid_times)
                       and sda_mid_times[j] < r_prev):
                    trans.append(sda_by_mid[sda_mid_times[j]])
                    j += 1
                if not trans:
                    continue
                te = trans[0]
                if te["t_lo"] is None:
                    continue
                windows.append({
                    "r_prev": r_prev,
                    "is_ack": slot["is_ack"],
                    "is_fragment": slot["is_fragment"],
                    "bit_val": slot["bit_val"],
                    "f_prev_lo": f_prev_lo,
                    "trans": trans})
                # footnote [2] precondition: SCL must already
                # be below 0.3*VDD at the moment SDA ENTERS
                # the indeterminate zone, i.e. SDA rising
                # @30% or SDA falling @70%.
                t_entry = (te["t_lo"] if te["dir"] > 0
                           else te["t_hi"])
                if (t_entry is not None
                        and self.scl.level_at(t_entry) != "low"):
                    footnote2_violations += 1
            self._data_windows = windows
            self._footnote2_violations = footnote2_violations
        return self._data_windows

    @property
    def footnote2_violations(self):
        self.data_windows()
        return self._footnote2_violations

    # -- idle marks (tHIGH) ----------------------------------------
    def idle_marks(self):
        """STOP / non-repeated START / Sr times, sorted: an
        interval containing one is not a clock HIGH period.
        Used for tHIGH ONLY (Verifier fscl-stop §5): fSCL takes its
        instances from the classified rise list instead of
        being patched with idle marks."""
        if self._idle_marks is None:
            txn_starts = [t for t in self.starts
                          if t not in self.sr_times]
            self._idle_marks = sorted(
                self.stops + txn_starts + self.sr_times)
        return self._idle_marks

    def spans_idle(self, t0, t1):
        marks = self.idle_marks()
        i = bisect.bisect_right(marks, t0)
        return i < len(marks) and marks[i] < t1

    # -- tLOW pool + stretch heuristic (shared with fSCL) ----------
    def tlow_pool(self):
        """(tlows, med_low_us, stretch_thr_us), computed once.

        Suspected clock stretching (PM §3.3; Verifier
        fscl-stretch §1.3): a SCL low clearly longer than the
        capture's typical low is flagged. The flag stays on
        tLOW instances (evidence only, never excluded there
        -- tLOW is min-only, so excluding would not change
        its value). For fSCL it EXCLUDES the interval from
        the REPORT pool only (Maintainer 2026-12-10 14:28,
        reporting decision, not a spec requirement). The
        factor is the registry-declared heuristic
        (fSCL pool_policy exclusion suspected_clock_stretch,
        low_gt_factor_of_tlow_median = 1.3: in Tek000 the
        normal lows cluster at ~2.56 us and the stretched
        ones at 3.39-4.07 us, so 1.3x separates the two
        populations with margin on both sides; it is this
        project's heuristic, not a UM10204 definition --
        Verifier §1.3, §5 R1)."""
        if self._tlow_pool is None:
            rise_lo = self.scl_crossings(self.lo, +1)
            fall_lo = self.scl_crossings(self.lo, -1)
            tlows = []
            for f in fall_lo:
                i = bisect.bisect_right(rise_lo, f)
                if i < len(rise_lo):
                    nxt = rise_lo[i]
                    tlows.append(
                        {"value": _to_unit(nxt - f, "us"),
                         "t0_us": f * 1e6, "t1_us": nxt * 1e6,
                         "line": "SCL"})
            med_low_us = (
                float(np.median([d["value"] for d in tlows]))
                if tlows else None)
            factor = None
            for excl in _registry_entry(
                    self.reg, "fSCL")["pool_policy"]["exclusions"]:
                if excl["id"] == "suspected_clock_stretch":
                    factor = excl["heuristic"][
                        "low_gt_factor_of_tlow_median"]
            if factor is None:
                raise ValueError(
                    "fSCL pool_policy must declare the "
                    "suspected_clock_stretch heuristic factor")
            stretch_thr_us = (factor * med_low_us
                              if med_low_us else None)
            for d in tlows:
                d["suspected_stretch"] = bool(
                    stretch_thr_us is not None
                    and d["value"] > stretch_thr_us)
            self._tlow_pool = (tlows, med_low_us, stretch_thr_us)
        return self._tlow_pool


def _extraction(ctx, item_id, instances, per_line=None,
                audit=None, judge_min="items", judge_max="items"):
    """Assemble one extractor result; judge limits default to
    the evaluated items table (fSCL overrides judge_min)."""
    return {
        "instances": instances,
        "judge_min": (ctx.items[item_id]["min"]
                      if judge_min == "items" else judge_min),
        "judge_max": (ctx.items[item_id]["max"]
                      if judge_max == "items" else judge_max),
        "per_line": per_line,
        "audit": audit or {},
    }


# ---------------------------------------------------------------- tLOW
def extract_tlow(ctx):
    """tLOW: all SCL LOW periods, falling @30% -> rising @30%
    (Figure 38). Pool policy i2c.tlow_all_lows: no exclusions;
    the suspected-stretch flag is evidence only."""
    tlows, _med, _thr = ctx.tlow_pool()
    return _extraction(ctx, "tLOW", tlows)


def extract_thigh(ctx):
    """tHIGH: SCL HIGH periods, rising @70% -> falling @70%
    (Figure 38), excluding intervals spanning an idle gap,
    STOP/START or Sr (pool policy i2c.thigh_no_idle_span)."""
    rise_hi = ctx.scl_crossings(ctx.hi, +1)
    fall_hi = ctx.scl_crossings(ctx.hi, -1)
    thigh = []
    for r in rise_hi:
        i = bisect.bisect_right(fall_hi, r)
        if i < len(fall_hi) and not ctx.spans_idle(r, fall_hi[i]):
            thigh.append({"value": _to_unit(fall_hi[i] - r, "us"),
                          "t0_us": r * 1e6, "t1_us": fall_hi[i] * 1e6,
                          "line": "SCL"})
    return _extraction(ctx, "tHIGH", thigh)


# ---------------------------------------------------------------- tr/tf
def _edge_times(ch):
    """(duration_ns, t_mid_us, t_lo_us, t_hi_us) per edge,
    split (rising, falling)."""
    trs, tfs = [], []
    for e in ch.edges:
        tmid = e["t_mid"] * 1e6 if e["t_mid"] else None
        tlo = e["t_lo"] * 1e6 if e["t_lo"] else None
        thi = e["t_hi"] * 1e6 if e["t_hi"] else None
        if e["dir"] > 0 and e["t_lo"] and e["t_hi"]:
            trs.append(((e["t_hi"] - e["t_lo"]) * 1e9, tmid, tlo, thi))
        if e["dir"] < 0 and e["t_lo"] and e["t_hi"]:
            tfs.append(((e["t_lo"] - e["t_hi"]) * 1e9, tmid, tlo, thi))
    return trs, tfs


def _edge_item(ctx, item_id, per_line_vals):
    """tr/tf pool: union of both lines' edge instances, worst
    SINGLE INSTANCE across lines (Maintainer 2026-12-10); per-line
    median/n kept for the nested GUI/HTML children. Instance
    t0=@low time, t1=@high time for both items (tf stored-time
    convention, registry pool_policy)."""
    insts, per_line = [], {}
    for line, vals in per_line_vals.items():
        durs = [v[0] for v in vals]
        per_line[line] = {
            "median": float(np.median(durs)) if durs else None,
            "n": len(vals)}
        for v in vals:
            insts.append({"value": v[0], "t0_us": v[2],
                          "t1_us": v[3], "line": line})
    return _extraction(ctx, item_id, insts, per_line=per_line)


def extract_tr(ctx):
    """tr: rising-edge @30% -> @70% per line (Figure 38),
    both-lines union pool (i2c.tr_both_lines_union)."""
    tr_scl, _tf_scl = _edge_times(ctx.scl)
    tr_sda, _tf_sda = _edge_times(ctx.sda)
    return _edge_item(ctx, "tr", {"SCL": tr_scl, "SDA": tr_sda})


def extract_tf(ctx):
    """tf: falling-edge @70% -> @30% per line (Figure 38),
    both-lines union pool (i2c.tf_both_lines_union). The tf
    min limit is the registry-evaluated formula
    20*(VDD/5.5), never a rounded constant."""
    _tr_scl, tf_scl = _edge_times(ctx.scl)
    _tr_sda, tf_sda = _edge_times(ctx.sda)
    return _edge_item(ctx, "tf", {"SCL": tf_scl, "SDA": tf_sda})


# ------------------------------------------------- START/STOP anchors
# Figure 38 anchors (0.3/0.7*VDD, per item; Verifier §1.1).
def extract_thd_sta(ctx):
    """tHD;STA: SDA falling @30% -> SCL falling @70%, one
    instance per START/Sr (i2c.thd_sta_all_starts)."""
    fall_hi = ctx.scl_crossings(ctx.hi, -1)
    thd_sta = []
    for tt in ctx.starts:
        e = ctx.sda_fall_by_mid.get(tt)
        if e is None or e["t_lo"] is None:
            continue
        s_lo = e["t_lo"]
        i = bisect.bisect_right(fall_hi, s_lo)
        if i < len(fall_hi):
            thd_sta.append({"value": _to_unit(fall_hi[i] - s_lo, "us"),
                            "t0_us": s_lo * 1e6, "t1_us": fall_hi[i] * 1e6,
                            "line": "SDA/SCL"})
    return _extraction(ctx, "tHD;STA", thd_sta)


def extract_tsu_sta(ctx):
    """tSU;STA: SCL rising @70% -> SDA falling @70% (Sr
    begins; Verifier tbuf-anchor A11: end was @30%, Figure 38 Sr
    dimension ends at the upper "+" tick @70%. _last_before
    uses the @70% time, same SCL rising edge, no ambiguity.)
    One instance per Sr (i2c.tsu_sta_sr_only)."""
    rise_hi = ctx.scl_crossings(ctx.hi, +1)
    tsu_sta = []
    for tt in ctx.sr_times:
        e = ctx.sda_fall_by_mid.get(tt)
        if e is None or e["t_hi"] is None:
            continue
        s_hi = e["t_hi"]
        r = _last_before(s_hi, rise_hi)
        if r is not None:
            tsu_sta.append({"value": _to_unit(s_hi - r, "us"),
                            "t0_us": r * 1e6, "t1_us": s_hi * 1e6,
                            "line": "SDA/SCL"})
    return _extraction(ctx, "tSU;STA", tsu_sta)


def extract_tsu_sto(ctx):
    """tSU;STO: SCL rising @70% -> SDA rising @30% (STOP),
    one instance per STOP (i2c.tsu_sto_all_stops)."""
    rise_hi = ctx.scl_crossings(ctx.hi, +1)
    tsu_sto = []
    for tt in ctx.stops:
        e = ctx.sda_rise_by_mid.get(tt)
        if e is None or e["t_lo"] is None:
            continue
        s_lo = e["t_lo"]
        r = _last_before(s_lo, rise_hi)
        if r is not None:
            tsu_sto.append({"value": _to_unit(s_lo - r, "us"),
                            "t0_us": r * 1e6, "t1_us": s_lo * 1e6,
                            "line": "SDA/SCL"})
    return _extraction(ctx, "tSU;STO", tsu_sto)


def extract_tbuf(ctx):
    """tBUF: SDA rising @70% (STOP complete) -> next SDA
    falling @70% (next START begins; Verifier tbuf-anchor A10: end
    was @30%, Figure 38 tBUF dimension ends at the upper "+"
    tick @70%). No STOP->next START in the capture -> empty
    pool -> n/a with the registry-declared prompt (Maintainer
    2026-12-10 14:26), never a forced value
    (i2c.tbuf_stop_to_next_start)."""
    tbuf = []
    for tt in ctx.stops:
        e = ctx.sda_rise_by_mid.get(tt)
        if e is None or e["t_hi"] is None:
            continue
        s_hi = e["t_hi"]
        i = bisect.bisect_right(ctx.starts, tt)
        if i < len(ctx.starts):
            e2 = ctx.sda_fall_by_mid.get(ctx.starts[i])
            if e2 is None or e2["t_hi"] is None:
                continue
            s_hi2 = e2["t_hi"]
            tbuf.append({"value": _to_unit(s_hi2 - s_hi, "us"),
                         "t0_us": s_hi * 1e6, "t1_us": s_hi2 * 1e6,
                         "line": "SDA"})
    return _extraction(ctx, "tBUF", tbuf)


# ------------------------------------------------------- data bits
def extract_thd_dat(ctx):
    """tHD;DAT: SCL falling @30% -> SDA transition @30%,
    FIRST transition only (hold time ends when SDA first
    leaves the previous bit's level; the release IS the start
    of invalidity. Verifier §4.6 -- the tVD handover worst-point
    rule does NOT apply). Fragment instances included
    (phase-independent; i2c.thd_dat_first_transition). Min 0
    is a real signed lower limit and IS judged."""
    thd_dat = []
    for win in ctx.data_windows():
        te = win["trans"][0]
        f_prev_lo = win["f_prev_lo"]
        thd_dat.append({"value": _to_unit(te["t_lo"] - f_prev_lo,
                                          "us"),
                        "t0_us": f_prev_lo * 1e6,
                        "t1_us": te["t_lo"] * 1e6,
                        "line": "SDA/SCL"})
    return _extraction(ctx, "tHD;DAT", thd_dat)


def extract_tsu_dat(ctx):
    """tSU;DAT: SDA transition @30% (either direction) ->
    SCL rising @30%, every SDA transition while SCL is LOW
    (i2c.tsu_dat_all_transitions; fragment instances
    included, phase-independent)."""
    sda_mid, _times, sda_by_mid = ctx.sda_mid_index()
    rise_lo = ctx.scl_crossings(ctx.lo, +1)
    tsu_dat = []
    for tm, _ in sda_mid:
        if ctx.scl.level_at(tm) == "low":
            te = sda_by_mid.get(tm)
            if te is None or te["t_lo"] is None:
                continue
            t_lo = te["t_lo"]
            r = _first_after(t_lo, rise_lo)
            if r is not None:
                tsu_dat.append({"value": _to_unit(r - t_lo, "ns"),
                                "t0_us": t_lo * 1e6, "t1_us": r * 1e6,
                                "line": "SDA/SCL"})
    return _extraction(ctx, "tSU;DAT", tsu_dat)


# ---------------------------------------------------------------- fSCL
def extract_fscl(ctx):
    """fSCL from the classified rise list (structure layer):
    periods between consecutive BIT-CLOCK rises within the
    same transaction. An Sr condition between two bit-clock
    rises interrupts the clock train, so that interval is not
    a clock period (Verifier fscl-sr §5: the Sr interval is
    tSU;STA + tHD;STA). Intervals ending at a STOP-setup
    rise are excluded by construction: a STOP-setup rise is
    not a bit clock (Verifier fscl-stop §5). spans_idle is NOT
    used for fSCL.

    REPORT pool (Maintainer 2026-12-10 14:28, Verifier fscl-stretch
    §1.2; registry i2c.fscl_bit_clock_report_pool): the
    bit-clock pool minus suspected-stretching intervals
    (registry-declared heuristic, see ctx.tlow_pool).
    Excluded instances stay in the JSON (instance_detail
    keeps the FULL pool with flags + ratios); only the
    report value/median/n come from the post-exclusion pool.
    Warning (Verifier §5 R1): excluded share > ~20% of the full
    pool, or fewer than 10 instances left after exclusion.

    Worst (Maintainer 2026-12-10 15:04): FASTEST frequency in the
    report pool -- generic margin rule (margin = max -
    value). C1 (Verifier fscl-fastest §1.3/§6): judge_min=None so
    judge() computes margin = max - value ONLY (registry
    judge_limits declares min null for every mode). Table 11
    min 0 is a degenerate bound (a frequency cannot be
    negative), not a real lower limit; passing min 0 into
    judge() would compute min(value - 0, 400 - value) and
    could select a slow cycle instead of the fastest if a
    future capture had an unexcluded slow cycle below
    ~192.7 kHz. The result-table Min column is unaffected:
    write_result_csv takes Min/Max from the items table, so
    it still shows Table 11 min 0. tHD;DAT keeps its min 0
    -- it is a signed time difference that can genuinely go
    negative, a real lower limit."""
    _tlows, med_low_us, stretch_thr_us = ctx.tlow_pool()
    fall_lo = ctx.scl_crossings(ctx.lo, -1)
    bit_rises = [r for r in ctx.struct["rise_class"]
                 if r["kind"] == "bit_clock"]
    freqs = []
    for r0, r1 in zip(bit_rises[:-1], bit_rises[1:]):
        if r0["txn"] != r1["txn"]:
            continue
        t0, t1 = r0["t_lo"], r1["t_lo"]
        if t1 <= t0:
            continue
        if any(t0 < s_ < t1 for s_ in ctx.sr_times):
            continue
        # the low inside this period: fall -> r1 (same
        # interval as the matching tLOW instance); flag the
        # period if that low is stretched
        i0 = bisect.bisect_right(fall_lo, t0)
        i1 = bisect.bisect_left(fall_lo, t1)
        falls_in = fall_lo[i0:i1]
        low_dur_us = (_to_unit(t1 - falls_in[0], "us")
                      if falls_in else None)
        is_stretch = bool(
            low_dur_us is not None
            and stretch_thr_us is not None
            and low_dur_us > stretch_thr_us)
        freqs.append({"value": 1.0 / (t1 - t0) / 1e3,
                      "t0_us": t0 * 1e6, "t1_us": t1 * 1e6,
                      "line": "SCL",
                      "txn": r0["txn"], "byte": r0["byte"],
                      "bit": r0["bit"],
                      "low_us": low_dur_us,
                      "low_median_ratio": (
                          (low_dur_us / med_low_us)
                          if low_dur_us is not None and med_low_us
                          else None),
                      "suspected_stretch": is_stretch,
                      "excluded_from_fscl_report": is_stretch})
    freqs_full = freqs
    excluded = [d for d in freqs_full if d["suspected_stretch"]]
    freqs_report = [d for d in freqs_full
                    if not d["suspected_stretch"]]
    full_vals = sorted(float(d["value"]) for d in freqs_full)
    # Slowest full-pool instance: stretching evidence only,
    # kept for the GUI detail panel; it is NOT the judgment
    # value any more.
    worst_full = (min(freqs_full, key=lambda d: d["value"])
                  if freqs_full else None)
    excl_share = ((len(excluded) / len(freqs_full))
                  if freqs_full else 0.0)
    audit = {
        "instance_detail": freqs_full,
        "instances_full_pool": full_vals,
        "median_full_pool": (float(np.median(full_vals))
                             if full_vals else None),
        "n_full_pool": len(freqs_full),
        "excluded_count": len(excluded),
        "excluded_instances": excluded,
        "worst_full_pool": (
            {"value": worst_full["value"],
             "t0_us": worst_full["t0_us"],
             "t1_us": worst_full["t1_us"]}
            if worst_full else None),
        "stretch_exclusion_warning": bool(
            excl_share > 0.20 or len(freqs_report) < 10),
    }
    if audit["stretch_exclusion_warning"]:
        audit["stretch_exclusion_warning_reason"] = (
            "疑似 clock stretching 排除佔比 %.1f%%（%d/%d），或排除後"
            "實例數 %d < 10：名目時脈可能不具代表性，請人工覆核"
            % (excl_share * 100, len(excluded), len(freqs_full),
               len(freqs_report)))
    return _extraction(ctx, "fSCL", freqs_report, audit=audit,
                       judge_min=None)


# ---------------------------------------------------------------- tVD
def _tvd_instances(ctx, want_ack):
    """Full tVD pool for data-bit (want_ack=False) or 9th-clock
    (want_ack=True) windows, before report-pool exclusions.

    SCL falling @30% -> SDA output valid: falling @30%,
    rising @70% (whichever is worse, footnotes [10][11]).
    F-1 (Verifier 2026-12-11): a handover window can hold TWO SDA
    transitions (e.g. transmitter release rising, then
    receiver ACK pull-down falling; or ACK release rising,
    then data drive falling). The first is a release
    transient, not the signal. Take the WORST valid point in
    the window (latest valid time), not the first.
    Instances record n_edges / dirs / first_value for audit;
    9th-clock instances carry ack ACK/NACK, fragment
    instances carry fragment=True (excluded from both tVD
    report pools by the extractors below)."""
    pool = []
    for win in ctx.data_windows():
        if win["is_ack"] != want_ack:
            continue
        trans = win["trans"]
        te = trans[0]
        f_prev_lo = win["f_prev_lo"]
        valid = []
        for tr_e in trans:
            vt = tr_e["t_lo"] if tr_e["dir"] < 0 else tr_e["t_hi"]
            if vt is not None:
                valid.append(vt)
        if not valid:
            continue
        out_t = max(valid)
        inst = {"value": _to_unit(out_t - f_prev_lo, "us"),
                "t0_us": f_prev_lo * 1e6, "t1_us": out_t * 1e6,
                "line": "SDA/SCL",
                "n_edges": len(trans),
                "dirs": "".join("+" if e["dir"] > 0 else "-"
                                for e in trans)}
        first_vt = (te["t_lo"] if te["dir"] < 0
                    else te["t_hi"])
        if first_vt is not None:
            inst["first_value"] = _to_unit(first_vt - f_prev_lo,
                                          "us")
        if win["is_ack"]:
            # ACK = SDA low (bit 0) on the 9th clock,
            # NACK = SDA high (bit 1). NACK instances are
            # excluded from the tVD;ACK report pool
            # (Maintainer 2026-12-11 11:23).
            inst["ack"] = "ACK" if win["bit_val"] == 0 else "NACK"
        if win["is_fragment"]:
            # Excluded from both tVD report pools (F-1
            # fragment policy, Maintainer 2026-12-11 17:34); kept
            # in instance_detail as evidence.
            inst["fragment"] = True
        pool.append(inst)
    return pool


def _na_prompt(ctx, item_id, na_code, **counts):
    """Render the registry-declared per-na_code prompt
    template (stage 1.6: the declared copy is live, rendered
    here; na_policy.prompt remains the generic fallback)."""
    entry = _registry_entry(ctx.reg, item_id)
    template = entry["na_policy"]["prompt_templates"][na_code]
    return template.format(**counts)


def extract_tvd_dat(ctx):
    """tVD;DAT REPORT pool: fragment instances excluded
    (F-1 policy -- unknown byte phase makes the DAT/ACK
    classification itself unreliable, same logic as Maintainer'
    tVD;ACK ruling; registry
    i2c.tvd_dat_handover_worst_fragment_excluded). No START
    at all -> tVD not computed, n/a + prompt for a wider
    horizontal scale (Maintainer 2026-12-14 10:42); same prompt
    family when the pool is empty after fragment exclusion.
    Never a forced value."""
    tvd_dat_full = _tvd_instances(ctx, want_ack=False)
    tvd_dat = [d for d in tvd_dat_full if not d.get("fragment")]
    tvd_dat_frag = [d for d in tvd_dat_full if d.get("fragment")]
    for d in tvd_dat_frag:
        d["excluded_from_tvddat_report"] = True
        d["exclusion_reason"] = (
            "fragment bit before first START — byte phase unknown")
    audit = {
        "instance_detail": tvd_dat_full,
        "instances_full_pool": sorted(
            float(d["value"]) for d in tvd_dat_full),
        "n_full_pool": len(tvd_dat_full),
        "excluded_count": len(tvd_dat_frag),
        "fragment_excluded_count": len(tvd_dat_frag),
        "excluded_instances": tvd_dat_frag,
        "exclusion_reason": (
            "Fragment instances (bits before the first START, byte "
            "phase unknown) excluded from the tVD;DAT report pool "
            "(F-1, Maintainer 2026-12-11 17:34 tVD;ACK ruling; tVD;DAT "
            "exclusion confirmed by Maintainer 2026-12-14 10:42)."),
    }
    if not tvd_dat:
        if not ctx.starts:
            na_code = "no_start"
            counts = {}
        elif tvd_dat_frag:
            na_code = "fragment_only"
            counts = {"count": len(tvd_dat_frag)}
        else:
            na_code = "no_instance"
            counts = {}
        audit["status_reason"] = _na_prompt(
            ctx, "tVD;DAT", na_code, **counts)
        audit["na_code"] = na_code
    return _extraction(ctx, "tVD;DAT", tvd_dat, audit=audit)


def extract_tvd_ack(ctx):
    """tVD;ACK REPORT pool (Maintainer 2026-12-11 11:23; registry
    i2c.tvd_ack_ack_only_handover_worst_fragment_excluded):
    ACK instances only; NACK instances are excluded -- a
    NACK slot has no acknowledgement signal to measure.
    Fragment instances are also excluded (Maintainer 2026-12-11
    17:34). Mirrors the fSCL stretching-exclusion precedent:
    excluded instances stay in the JSON with flags, and the
    exclusion counts are reported. No ACK instance -> n/a
    with the registry-declared per-na_code prompt, never a
    forced value."""
    tvd_ack_full = _tvd_instances(ctx, want_ack=True)
    tvd_ack = [d for d in tvd_ack_full
               if d.get("ack") == "ACK" and not d.get("fragment")]
    tvd_ack_nack = [d for d in tvd_ack_full
                    if d.get("ack") == "NACK"
                    and not d.get("fragment")]
    tvd_ack_frag = [d for d in tvd_ack_full if d.get("fragment")]
    for d in tvd_ack_nack:
        d["excluded_from_tvdack_report"] = True
        d["exclusion_reason"] = "NACK — no acknowledgement signal"
    for d in tvd_ack_frag:
        d["excluded_from_tvdack_report"] = True
        d["exclusion_reason"] = (
            "fragment bit before first START — byte phase unknown")
    audit = {
        "instance_detail": tvd_ack_full,
        "instances_full_pool": sorted(
            float(d["value"]) for d in tvd_ack_full),
        "n_full_pool": len(tvd_ack_full),
        "excluded_count": len(tvd_ack_nack) + len(tvd_ack_frag),
        "nack_excluded_count": len(tvd_ack_nack),
        "fragment_excluded_count": len(tvd_ack_frag),
        "excluded_instances": tvd_ack_nack + tvd_ack_frag,
        "exclusion_reason": (
            "NACK instances excluded from the tVD;ACK report pool "
            "(Maintainer 2026-12-11 11:23): tVD;ACK is the time for the "
            "acknowledgement signal from SCL LOW to SDA output; a NACK "
            "slot has no acknowledgement signal to measure. Fragment "
            "instances (bits before the first START, byte phase "
            "unknown) also excluded (Maintainer 2026-12-11 17:34)."),
    }
    if not tvd_ack:
        if not ctx.starts:
            na_code, counts = "no_start", {}
        elif tvd_ack_frag and not tvd_ack_nack:
            na_code = "fragment_only"
            counts = {"count": len(tvd_ack_frag)}
        elif tvd_ack_nack or tvd_ack_frag:
            na_code = "no_ack"
            counts = {"nack": len(tvd_ack_nack),
                      "frag": len(tvd_ack_frag)}
        else:
            na_code, counts = "no_instance", {}
        audit["status_reason"] = _na_prompt(
            ctx, "tVD;ACK", na_code, **counts)
        audit["na_code"] = na_code
    return _extraction(ctx, "tVD;ACK", tvd_ack, audit=audit)


EXTRACTORS = {
    "tLOW": extract_tlow,
    "tHIGH": extract_thigh,
    "tr": extract_tr,
    "tf": extract_tf,
    "tHD;STA": extract_thd_sta,
    "tSU;STA": extract_tsu_sta,
    "tSU;STO": extract_tsu_sto,
    "tBUF": extract_tbuf,
    "tHD;DAT": extract_thd_dat,
    "tSU;DAT": extract_tsu_dat,
    "fSCL": extract_fscl,
    "tVD;DAT": extract_tvd_dat,
    "tVD;ACK": extract_tvd_ack,
}

# Historical put order in measure() (result/worst-case dict
# insertion order preserved from the pre-1.6 inline code;
# NOT registry order and NOT the 1.6 migration order).
EXTRACTION_ORDER = [
    "fSCL", "tLOW", "tHIGH", "tr", "tf",
    "tHD;STA", "tSU;STA", "tSU;STO", "tBUF",
    "tHD;DAT", "tVD;DAT", "tVD;ACK", "tSU;DAT",
]


def extract_instances(item_id, ctx):
    """Protocol-pack interface: one item's extraction result
    (see module docstring for the return shape)."""
    return EXTRACTORS[item_id](ctx)
