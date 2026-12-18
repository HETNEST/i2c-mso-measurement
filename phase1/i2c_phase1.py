#!/usr/bin/env python3
"""
I2C Phase 1 offline prototype — the developer (development).

Frozen profile: phase1-profile-draft.yaml beside this file (shipped
  copy; canonical original in the goal workspace files/ — the two are
  kept byte-identical by a regression test, run-report §25).
  status: frozen_table11_2026-12-10 (the reviewer verification 2026-12-10)
  Scope: UM10204 Rev. 7.0 Table 11 only, Cb excluded, 13 items, Sm/Fm/Fm+.
  VnL/VnH REMOVED 2026-12-10 (the project owner): their derivation needs Cb
  consideration, removed to avoid controversy. They are not computed,
  reported or plotted anywhere in this prototype.
  Thresholds 0.3*VDD / 0.7*VDD. VDD is a parameter (default 5.0 V), never hard-coded.
  Blank limit in Table 11 = no limit on that side ("—", ignored, no Pass/Fail effect).
  Margin: only-min -> value-min; only-max -> max-value; both -> min(value-min, max-value).
  margin >= 0 is Pass, margin < 0 is Fail (value exactly on a limit passes).
  tf min is the FORMULA 20*(VDD/5.5) (= 18.1818... ns at 5 V), never the rounded 18.18/18.2.
  Dual-line aggregation (B3 — revised by the project owner 2026-12-10, superseded by
  the worst-single-instance rule 2026-12-10 10:50): tr/tf report the
  WORST SINGLE INSTANCE (smallest margin) across both lines' edge
  instances; tLOW/tHIGH/fSCL are SCL only. This worst case is WITHIN
  this single capture and is separate from the deferred cross-capture
  statistics below. The worst-case instance is marked with a zoom-in
  view in the waveform screenshot. Tie-break: if two instances have
  exactly equal margin, the smaller measured value is reported.
  (For fSCL, margin = max - value, so equal margin means equal
  frequency and the tie-break is moot.)
  Timing anchors follow Figure 38 (the reviewer verification 2026-12-10,
  phase1-profile-verification-2026-12-10-anchors-worstcase.md §1.1):
  edges are timed at 0.3*VDD / 0.7*VDD crossings, never at mid 0.5*VDD,
  and the two ends of each item take different levels per item
  (e.g. tHD;STA is SDA falling @30% -> SCL falling @70%).
  fSCL instances (the reviewer fscl-stop §5, 2026-12-10): periods between
  consecutive BIT-CLOCK SCL rising edges within the same transaction
  (see classify_scl_rises, the protocol structure layer). A STOP-setup
  rise (the first rise after a transaction's last 9th clock) is not a
  bit clock; an interval containing an Sr condition is not a clock
  period (the Sr interrupts the clock train). Do not patch fSCL with
  spans_idle marks; spans_idle is kept for tHIGH only.
  fSCL REPORT pool (the project owner 2026-12-10 14:28, the reviewer fscl-stretch §1.2):
  the bit-clock pool above FURTHER excludes suspected clock-stretching
  intervals (SCL LOW inside the interval > 1.3x that capture's tLOW
  median). This is a REPORTING decision, not a spec requirement
  (UM10204 §3.1.9/§6.1: stretching is allowed; the excluded periods
  ARE real clock periods). Excluded instances stay in the detailed
  JSON (suspected_stretch: true, excluded_from_fscl_report: true,
  low_median_ratio) and the exclusion count is reported; fSCL is the
  sole exception to the worst-single-instance rule — its value/margin/
  Pass-Fail come from the post-exclusion pool, and its displayed
  median is the post-exclusion median (full-pool median kept in JSON
  as median_full_pool). fSCL worst selection (the project owner 2026-12-10 15:04,
  profile revision_2026-12-10_fscl_fastest): the FASTEST frequency in
  the post-exclusion pool — the generic margin rule, margin =
  max - value, smallest margin = largest frequency. Table 11 fSCL
  has only a max limit; min 0 is a degenerate lower bound ("no lower
  limit"), not a real bound. This replaces the earlier
  slowest-frequency selection (worst="min_value", removed 2026-12-10).
  tBUF (the project owner 2026-12-10 14:26): needs a STOP followed by the next
  START inside the same capture. With 0 instances the result is n/a
  and a status_reason prompt is recorded in the JSON — never a forced
  value.
  tVD;ACK REPORT pool (the project owner 2026-12-11 11:23): only ACK instances
  (9th-clock slots where SDA is driven LOW) enter the report pool.
  NACK instances are excluded: tVD;ACK is the time for the
  acknowledgement signal from SCL LOW to SDA output, and a NACK slot
  has no acknowledgement signal to measure. This mirrors the fSCL
  stretching-exclusion precedent: excluded NACK instances stay in the
  detailed JSON (ack: "NACK", excluded_from_tvdack_report: true)
  and the exclusion count is reported; value/margin/Pass-Fail come
  from the ACK-only pool. If a capture has no ACK instance the result
  is n/a with a status_reason — never a forced value.
  Handover rule (F-1, the reviewer 2026-12-11; footnotes [10][11] "whichever
  is worse"): a window (SCL LOW) can hold TWO SDA transitions
  (transmitter release rising, then receiver ACK pull-down falling;
  same for tVD;DAT: ACK release rising, then data drive falling).
  The value is the WORST valid point in the window (latest valid
  time), never the first transition (the release transient). tVD
  instances record n_edges / dirs / first_value for audit. tHD;DAT
  is unaffected: hold time takes the FIRST transition (the reviewer §4.6).

  Item, Parameter, Mode, Min, Max, Measurement value, Margin, Unit, Pass/Fail, Screenshot.
  Limits come from the profile YAML three-mode tables, not from the template's Fm values.

Phase 1 scope decision (the project owner 2026-12-10 09:48, judgment revised
2026-12-10 10:50): SINGLE-CAPTURE analysis only. The reported value
for each item is the WORST SINGLE INSTANCE in THIS capture (smallest
margin, across SDA and SCL); the median of the instances is kept in
the detailed JSON as reference only and does not take part in the
judgment. NO statistics columns in the result table. Statistics
(repeated min/max/mean, worst-case) are a future stage. (The earlier
median rule and the B3 worst-line-median rule are void.)

Main input (the project owner 2026-12-10 09:45/09:48): the REAL dual-channel capture
  files/example_waveforms/i2c_ALL.csv  (TIME,CH1,CH2; CH1=SCL, CH2=SDA;
  156,250 points, 3.2 ns/pt, -250 us .. +250 us, MSO46B export).
  Verified: CH1 == scl.csv and CH2 == sda.csv exactly, time axes identical.
  (The earlier sda.csv duplicate problem is fixed — sda.csv is now TIME,CH2.)
  Synthetic waveforms are used ONLY as an engine self-test (known parameters
  must be recovered); they are not the Phase 1 deliverable waveform.

No MCP, no live VISA, no real instrument connection in this prototype.
Standard library + numpy + matplotlib only.

Usage:
  python3 i2c_phase1.py [--vdd 5.0] [--mode Fm] [--out phase1/output]
      [--csv files/example_waveforms/i2c_ALL.csv] [--name real]
  --csv/--name select the real capture and the output prefix, so a new
  capture (e.g. Tek000_ALL.csv) can be verified into output/tek000/
  without overwriting the earlier output/real_* files.
"""

import argparse
import bisect
import csv
import hashlib
import json
import math
import os
import re
import sys

import numpy as np

# ---------------------------------------------------------------- paths
# Layout-independent data-file resolution (v14, run-report §25).
# The v13 live run crashed on the project owner's PC: PROFILE_PATH was built from
# a hard-coded dev-VM home path (the project directory) that does not
# exist in the shipped package layout (phase1/ + phase2/ siblings
# under C:\i2c-project\I2C\i2c-project\). Data files are now searched
# relative to THIS file, in order:
#   1. <phase1 dir>/<name>          — shipped package layout
#   2. <phase1 dir>/../files/<name> — VM goal-workspace layout
# Canonical originals live in files/; the phase1/ copies are the
# shipped ones and a regression test keeps them byte-identical.
_HERE = os.path.dirname(os.path.abspath(__file__))
GOAL_DIR = os.path.dirname(_HERE)
FILES_DIR = os.path.join(GOAL_DIR, "files")


def data_file_candidates(name):
    """Candidate paths for a profile/template data file, in order."""
    return [
        os.path.join(_HERE, name),
        os.path.normpath(os.path.join(_HERE, "..", "files", name)),
    ]


def find_data_file(name):
    """First existing candidate for `name`; if none exists, the
    first candidate (so the caller's error can list them all)."""
    candidates = data_file_candidates(name)
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


PROFILE_PATH = find_data_file("phase1-profile-draft.yaml")
TEMPLATE_PATH = find_data_file("phase1-result-table-template.csv")
# Dev-VM self-test capture only (not shipped); phase1 main() tells
# the user to pass --csv when it is absent.
REAL_CSV = os.path.join(FILES_DIR, "example_waveforms", "i2c_ALL.csv")

# Table 11 order (authoritative: the result-table template CSV).
# 13 items: VnL/VnH removed 2026-12-10 (the project owner).
TABLE11_ORDER = ["fSCL", "tHD;STA", "tLOW", "tHIGH", "tSU;STA", "tHD;DAT",
                 "tSU;DAT", "tr", "tf", "tSU;STO", "tBUF", "tVD;DAT",
                 "tVD;ACK"]

RESULT_COLUMNS = ["Item", "Parameter", "Mode", "Min", "Max",
                  "Measurement value", "Margin", "Unit", "Pass/Fail",
                  "Screenshot"]


# ---------------------------------------------------------------- profile
def eval_limit(raw, vdd):
    """Evaluate one limit cell from the profile YAML.

    Returns None for a blank/missing limit, else a float in the item's unit.
    Formula strings such as "20*(VDD/5.5)" or "0.1*VDD" are evaluated with
    VDD substituted — never replaced by a rounded literal (B2).
    """
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if s in ("", "-", "—", "n/a"):
        return None
    expr = s.replace("VDD", repr(float(vdd)))
    if not re.fullmatch(r"[0-9\.\+\-\*/\(\) ]+", expr):
        raise ValueError("unsupported limit expression: %r" % raw)
    return float(eval(expr, {"__builtins__": {}}, {}))


def load_profile(path, vdd, mode):
    """Parse the frozen profile YAML (PyYAML if available, else a tiny parser).

    Returns (items, meta) where items is a dict item -> {
        unit, parameter, min, max } with min/max evaluated for `mode`/`vdd`.
    Limits are taken from the YAML three-mode tables (M3), never from the
    template's Fm values.
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(
            "profile YAML not found: %s\nsearched:\n  %s"
            % (path, "\n  ".join(
                data_file_candidates(os.path.basename(path)))))
    try:
        import yaml
        with open(path, encoding="utf-8") as f:
            doc = yaml.safe_load(f)
        raw_items = doc["Table11_waveform_items"]
    except ImportError:
        raw_items = _parse_profile_fallback(path)
    # Parameter text + order come from the template CSV (Table 11 order).
    template = find_data_file("phase1-result-table-template.csv")
    if not os.path.isfile(template):
        raise FileNotFoundError(
            "result-table template CSV not found\nsearched:\n  %s"
            % "\n  ".join(data_file_candidates(
                "phase1-result-table-template.csv")))
    params = {}
    with open(template, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            params[row["Item"]] = row["Parameter"]
    items = {}
    for entry in raw_items:
        name = entry["item"]
        lim = entry.get(mode) or {}
        items[name] = {
            "unit": entry["unit"],
            "parameter": params.get(name, ""),
            "min": eval_limit(lim.get("min"), vdd),
            "max": eval_limit(lim.get("max"), vdd),
        }
    return items


def _parse_profile_fallback(path):
    """Minimal fallback parser for the profile YAML (only used if PyYAML
    is missing). Handles the exact shape of this file."""
    items, cur = [], None
    mode_re = re.compile(r"^(Sm|Fm|Fm\+):\s*\{\s*(.*)\}\s*$")
    for line in open(path, encoding="utf-8"):
        m = re.match(r"\s+- item:\s*(\S+)", line)
        if m:
            cur = {"item": m.group(1)}
            items.append(cur)
            continue
        m = re.match(r"\s+unit:\s*(\S+)", line)
        if m and cur is not None:
            cur["unit"] = m.group(1)
            continue
        m = mode_re.match(line.strip())
        if m and cur is not None:
            d = {}
            for part in m.group(2).split(","):
                k, _, val = part.partition(":")
                k = k.strip()
                val = val.strip().strip('"').strip("'")
                d[k] = val if val else None
                try:
                    d[k] = float(val)
                except (TypeError, ValueError):
                    pass
            cur[m.group(1)] = d
    return items


def fmt_limit(value, unit):
    """Format a limit for the result table: '—' for blank, else a short number.
    tf min is shown with full precision note — the value itself is computed
    from the formula, the display is rounded for readability only (B2).
    """
    if value is None:
        return "—"
    if unit == "ns":
        return "%.2f" % value
    if unit == "us":
        return "%.3f" % value
    if unit == "kHz":
        return "%g" % value
    return "%.3f" % value


def fmt_value(value, unit):
    """Measurement value / margin display: 'n/a' when there is no
    measurable instance (the project owner 2026-12-14, the reviewer HTML suggestion —
    HTML report and result CSV in sync). Blank LIMITS still show
    '—' via fmt_limit; the two must not be confused."""
    if value is None:
        return "n/a"
    if unit == "ns":
        return "%.1f" % value
    if unit == "us":
        return "%.3f" % value
    if unit == "kHz":
        return "%.1f" % value
    return "%.3f" % value


def judge(value, lo, hi):
    """Pass/Fail + margin per the frozen rules. Returns (pass, margin).
    margin >= 0 is Pass; margin < 0 is Fail. Blank side contributes nothing.
    value None (no instance in this capture) -> (None, None)."""
    if value is None:
        return None, None
    terms = []
    if lo is not None:
        terms.append(value - lo)
    if hi is not None:
        terms.append(hi - value)
    margin = min(terms) if terms else None
    return (margin is None or margin >= 0), margin


# ---------------------------------------------------------------- Tek CSV
def load_tek_merged(path):
    """Load a Tektronix multi-channel CSV export (TIME,CH1,CH2,...).

    Returns (t_seconds, {channel_index: volts}). Skips the instrument header
    and the column header row; parses only numeric rows.
    Large files (>100 MB, e.g. Tek001_ALL.csv: 12.5M rows, 581 MB) are
    read with the pandas C parser instead of the line reader: same
    values, no downsampling, no truncation — the line reader builds
    Python float lists first and would need several GB for 12.5M rows.
    Small files keep the original line reader (identical behaviour)."""
    if os.path.getsize(path) > 100 * 1024 * 1024:
        import pandas as pd
        hdr = None
        with open(path, encoding="utf-8") as f:
            for i, line in enumerate(f):
                if line.startswith("TIME,"):
                    hdr = i
                    break
        if hdr is None:
            raise ValueError("no TIME, header row in %s" % path)
        df = pd.read_csv(path, skiprows=hdr, header=0, engine="c")
        t = df.iloc[:, 0].to_numpy(dtype=float)
        cols = {c + 1: df.iloc[:, c + 1].to_numpy(dtype=float)
                for c in range(df.shape[1] - 1)}
        return t, cols
    t, cols = [], {}
    with open(path, newline="", encoding="utf-8") as f:
        lines = f.readlines()
    hdr = next(i for i, l in enumerate(lines) if l.startswith("TIME,"))
    nch = len(lines[hdr].strip().split(",")) - 1
    for l in lines[hdr + 1:]:
        p = l.strip().split(",")
        if len(p) < 1 + nch:
            continue
        try:
            vals = [float(x) for x in p[:1 + nch]]
        except ValueError:
            continue
        t.append(vals[0])
        for c in range(nch):
            cols.setdefault(c + 1, []).append(vals[1 + c])
    return np.array(t), {c: np.array(v) for c, v in cols.items()}


def load_tek_single(path):
    t, v = [], []
    with open(path, newline="", encoding="utf-8") as f:
        lines = f.readlines()
    idx = next(i for i, l in enumerate(lines) if l.startswith("Labels,"))
    for l in lines[idx + 1:]:
        p = l.strip().split(",")
        if len(p) < 2:
            continue
        try:
            t.append(float(p[0]))
            v.append(float(p[1]))
        except ValueError:
            continue
    return np.array(t), np.array(v)


def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- edges
class ChannelEdges:
    """Hysteresis (Schmitt) edge detection for one analog channel.

    Raw threshold crossings chatter on the slow rising edge (noise ~20-50 mV
    against a ~9 mV/ns slope re-crosses a single threshold several times),
    so edges are detected by a state machine: the channel is HIGH only after
    crossing 0.7*VDD and LOW only after crossing 0.3*VDD. Threshold-crossing
    times are then found by searching backward from each state change for
    the nearest crossing in that direction (see _cross).
    """

    def __init__(self, t, v, vdd):
        self.t, self.v, self.vdd = t, v, vdd
        self.lo = 0.3 * vdd
        self.hi = 0.7 * vdd
        self.mid = 0.5 * vdd
        self.edges = []  # dicts: idx, dir (+1 rise / -1 fall), t_lo, t_hi, t_mid
        self._detect()

    def _cross(self, i, thr, direction, stop_idx=0):
        """Crossing of thr in `direction` nearest to sample index i
        (the detected state change), searching backward no farther
        than `stop_idx`. Returns an interpolated time, or None.

        `stop_idx` is the previous detected edge's sample index (0 for
        the first edge). Detected edges strictly alternate, and the
        previous edge has already crossed the opposite hysteresis
        threshold, so this edge's threshold crossings must lie after
        it. Using that structural bound avoids a fixed-sample window:
        the former 300-sample window spanned only 192 ns at the live
        capture's 0.64 ns sampling interval, shorter than this DUT's
        210-284 ns rise times, so every rising edge lost its @30%
        crossing. A fixed sample count (or an arbitrary time window)
        remains sampling-rate dependent; the previous edge does not.

        Searching backward and taking the nearest crossing also avoids
        matching an earlier noise dip. In Tek001 one SCL rise dipped
        5 mV below VIH for a single sample mid-rise; a first-crossing
        rule turned it into a spurious 11 ns tHIGH and a spurious
        2194 ns tf. The edge's own crossings are adjacent to the state
        change (the state machine itself ignores such dips — it only
        flips state on a full hi/lo crossing). Crossings after i
        cannot belong to this edge because the state change already
        happened at i.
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
        v, hi, lo = self.v, self.hi, self.lo
        state = 1 if v[0] > hi else (-1 if v[0] < lo else 0)
        prev_idx = 0
        for i in range(1, len(v)):
            if state <= 0 and v[i] > hi:
                state = 1
                d = 1
            elif state >= 0 and v[i] < lo:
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
        """All threshold-crossing times in one direction (from edges)."""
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
    """Median low/high plateau levels (samples below VIL / above VIH)."""
    low = v[v < lo]
    high = v[v > hi]
    return (float(np.median(low)) if len(low) else None,
            float(np.median(high)) if len(high) else None)


# ---------------------------------------------------------------- protocol
def classify_scl_rises(scl_edges, starts, sr_times, stops):
    """Protocol structure layer: classify every SCL rising edge
    (the reviewer phase1-profile-verification-2026-12-10-fscl-stop.md §5, §7).

    Returns a list of dicts, one per SCL rise (time order), each:
      t_lo / t_hi / t_mid (seconds), kind, txn, byte, bit, sr_preamble.
    kind:
      "bit_clock"  - a controller clock pulse: the next SCL transition
                     after it is a fall, and no STOP event lies between
                     the rise and that fall. This INCLUDES the rise
                     whose HIGH phase hosts a repeated START (Sr): that
                     pulse is a genuine clock pulse (the period ending
                     at it is a real SCL period, the reviewer §4.3), but no bit
                     is transferred on it, so its byte/bit are None and
                     sr_preamble is True.
      "stop_setup" - the first SCL rise after a transaction's last
                     byte's 9th clock; SCL then stays HIGH while SDA
                     rises to form STOP (tSU;STO's start anchor). NOT a
                     bit clock (UM10204 §3.1.4/§3.1.6: after NACK the
                     controller generates STOP, not another clock pulse).
      "idle"       - defensive: a rise while no transaction is open
                     (e.g. the capture started mid-transaction). Not
                     expected in Phase 1 captures; such rises are not
                     used for fSCL.
    txn/byte/bit (1-based) come from bit counting from START/Sr
    (the reviewer §5 method (i)): 9 clocks per byte; an Sr resets the bit count
    without consuming a byte number; stop_setup and Sr-preamble rises
    are not counted as bits.
    """
    def edge_t(e):
        return e["t_lo"] if e["t_lo"] is not None else e["t_mid"]

    # pass 1: kind by the next-edge test + STOP guard (the reviewer §5 method (ii))
    recs = []
    for idx, e in enumerate(scl_edges):
        if e["dir"] <= 0 or e["t_lo"] is None:
            continue
        t_lo = e["t_lo"]
        # next SCL fall after this rise (edges strictly alternate)
        nxt_fall = None
        for f in scl_edges[idx + 1:]:
            if f["dir"] < 0:
                nxt_fall = f
                break
        nxt_t = edge_t(nxt_fall) if nxt_fall is not None else None
        if nxt_t is None:
            # capture ends while SCL is HIGH: a STOP after the rise
            # means it set STOP up; otherwise it is an (incomplete)
            # bit clock whose low phase runs past the capture end
            # (stops/sr_times are sorted; bisect keeps this O(log n))
            _i = bisect.bisect_right(stops, t_lo)
            kind = ("stop_setup" if _i < len(stops) else "bit_clock")
            _i = bisect.bisect_right(sr_times, t_lo)
            sr_between = _i < len(sr_times)
        else:
            _i = bisect.bisect_right(stops, t_lo)
            stop_between = _i < len(stops) and stops[_i] < nxt_t
            kind = "stop_setup" if stop_between else "bit_clock"
            _i = bisect.bisect_right(sr_times, t_lo)
            sr_between = _i < len(sr_times) and sr_times[_i] < nxt_t
        recs.append({"t_lo": t_lo, "t_hi": e["t_hi"], "t_mid": e["t_mid"],
                     "kind": kind, "txn": None, "byte": None,
                     "bit": None, "sr_preamble": bool(sr_between)})
    # pass 2: byte/bit numbering by bit counting (the reviewer §5 method (i))
    txn_starts = [s for s in starts if s not in sr_times]
    events = ([("start", t, None) for t in txn_starts]
              + [("sr", t, None) for t in sr_times]
              + [("stop", t, None) for t in stops]
              + [("rise", (r["t_mid"] if r["t_mid"] is not None
                           else r["t_lo"]), r) for r in recs])
    events.sort(key=lambda ev: ev[1])
    txn, byte, bit, in_txn = -1, 0, 0, False
    for kind_ev, _tt, rec in events:
        if kind_ev == "start":
            txn += 1
            byte, bit, in_txn = 1, 0, True
        elif kind_ev == "sr":
            bit = 0  # new byte starts, but the aborted byte keeps its number
            if not in_txn:
                txn += 1
                byte, in_txn = 1, True
        elif kind_ev == "stop":
            in_txn = False
        else:  # rise
            if rec["kind"] == "stop_setup":
                rec["txn"] = txn if in_txn else None
                continue
            if not in_txn:
                # no open transaction: cannot attribute; keep it out of
                # fSCL by relabelling it (defensive, not seen in Phase 1)
                rec["kind"] = "idle"
                continue
            if rec["sr_preamble"]:
                # hosts the Sr condition: a clock pulse, but no bit is
                # transferred on it; the Sr event below resets the bit
                # count, so the next byte keeps its correct number
                rec["txn"] = txn
                continue
            bit += 1
            if bit > 9:
                byte += 1
                bit = 1
            rec["txn"], rec["byte"], rec["bit"] = txn, byte, bit
    return recs


# ---------------------------------------------------------------- engine
def measure(t, scl_v, sda_v, vdd, items):
    """Measure all 13 Table 11 items from one capture (t seconds, volts).

    Returns (results, detail) where results[item] = {
        value (worst single instance in this capture, in the item's unit),
        margin, pass (True/False/None), n (instance count),
        median (reference only), per_line (for tr/tf),
        instances (all instance values, sorted),
        instance_detail (all instances with anchor times and line),
        worst (worst instance: line, time, value, anchor times),
        status_reason (prompt/reason when n == 0, else None) }.
    fSCL exception: value/median/n come from the post-stretch-exclusion
    report pool; the full bit-clock pool is kept in instance_detail with
    exclusion flags, plus median_full_pool / n_full_pool /
    excluded_count / excluded_instances / stretch_exclusion_warning.
    fSCL worst instance is the FASTEST frequency in the report pool
    (the project owner 2026-12-10 15:04): generic margin rule, margin = max - value.
    The full-pool slowest instance is kept in worst_full_pool as
    stretching evidence only and does not take part in the judgment.
    tVD;ACK exception (the project owner 2026-12-11 11:23): value/median/n come
    from the ACK-only report pool; NACK instances are excluded (a NACK
    slot has no acknowledgement signal to measure). The full 9th-clock
    pool is kept in instance_detail with ack labels and exclusion
    flags, plus n_full_pool / excluded_count / excluded_instances /
    exclusion_reason. If no ACK instance exists the result is n/a with
    a status_reason — never a forced value.
    Handover rule, tVD;DAT and tVD;ACK (F-1, the reviewer 2026-12-11;
    footnotes [10][11] "whichever is worse"): the value of an
    instance is the WORST valid point among ALL SDA transitions in
    its window (falling @30% / rising @70%, latest wins), not the
    first transition — a handover window holds the release transient
    first and the real signal second. Instances record n_edges /
    dirs / first_value for audit. tHD;DAT still takes the first
    transition (hold time ends at the first deviation).
    Bit phase / fragment policy (F-1, the reviewer Stage 2 2026-12-11;
    the project owner 2026-12-11 17:34): bit_count resets at START (incl. Sr)
    AND STOP — resetting only at Sr let a mid-transaction capture
    start carry a wrong ACK phase across STOP->START into the next
    transaction (172756: is_ack flags off by 2 bits, decode garbled,
    DAT/ACK pools swapped one instance). Bits before the first
    START are FRAGMENT bits: their byte phase is unknown, so their
    tVD instances are excluded from BOTH tVD;DAT and tVD;ACK report
    pools (the project owner ruled tVD;ACK 2026-12-11; tVD;DAT exclusion
    CONFIRMED by the project owner 2026-12-14 10:42 — a fragment "data" slot
    may really be an ACK slot, so the DAT/ACK classification
    itself is unreliable there). Excluded fragment instances stay
    in instance_detail with flags + counts, mirroring the
    NACK/stretching precedents. Phase-independent items
    (tHD;DAT, tSU;DAT, tr/tf, ...) keep fragment instances.
    decode_bytes skips fragment bits. No START at all in the
    capture (the project owner 2026-12-14 10:42): tVD;DAT and tVD;ACK are
    not computed (n/a, never a forced value) and status_reason
    carries the user prompt to increase the horizontal scale /
    capture window for a more complete waveform, mirroring the
    tBUF n/a pattern. Same prompt when a START exists but the
    tVD pool is empty after fragment exclusion (e.g. START at
    the very end of the capture).
    Final judgment (the project owner 2026-12-10 10:50): the value is the worst
    single instance (smallest margin, across SDA and SCL) in THIS
    capture; no median judgment, no cross-capture statistics.
    Anchors follow Figure 38 (0.3/0.7*VDD, per item); event
    classification (START/STOP/Sr, bit counting, decode) keeps mid.
    """
    scl = ChannelEdges(t, scl_v, vdd)
    sda = ChannelEdges(t, sda_v, vdd)
    lo, hi = 0.3 * vdd, 0.7 * vdd
    res = {}
    worst_cases = {}

    def put(name, instances, unit, lo_lim=None, hi_lim=None, per_line=None):
        """instances: list of dicts {value, t0_us, t1_us, line} in the
        item's unit. Final value/margin/Pass-Fail come from the SINGLE
        WORST instance: smallest margin (judge()), tie-break smaller
        value. For fSCL, margin = max - value (min 0 is no lower
        limit), so smallest margin = FASTEST frequency in the pool
        (the project owner 2026-12-10 15:04, replacing the removed slowest /
        worst="min_value" selection). Margin equal implies equal
        frequency for fSCL, so the tie-break is moot there.
        Median and the full instance list stay in the record as
        reference only and do not take part in the judgment."""
        arr = [d for d in instances
               if d is not None and d.get("value") is not None]
        if not arr:
            # No measurable instance in this capture: n/a, never a
            # forced value. tBUF (the project owner 2026-12-10 14:26) gets an
            # explicit user prompt; other items get a generic reason.
            if name == "tBUF":
                reason = ("本次擷取未包含 STOP → 下一個 START，無法量測 "
                          "tBUF，請延長擷取時間或擷取含兩次交易的波形後"
                          "重新量測")
            else:
                reason = ("本次擷取無可量測實例，未提供量測值")
            res[name] = {"value": None, "margin": None, "pass": None,
                         "n": 0, "median": None, "instances": [],
                         "instance_detail": arr, "per_line": per_line,
                         "min_lim": lo_lim, "max_lim": hi_lim,
                         "worst": None, "status_reason": reason}
            return res[name]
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
        p = bool(m_worst is None or m_worst >= 0)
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
        res[name] = {"value": val, "margin": m_worst, "pass": p,
                     "n": len(arr), "median": med, "instances": vals,
                     "instance_detail": arr, "per_line": per_line,
                     "min_lim": lo_lim, "max_lim": hi_lim,
                     "worst": worst_rec, "status_reason": None}
        if tmid is not None:
            worst_cases[name] = {"line": worst_d.get("line"),
                                 "time_us": tmid, "value": val,
                                 "median": med, "margin": m_worst,
                                 "t_lo_us": t0, "t_hi_us": t1}
        return res[name]

    def to_unit(seconds, unit):
        return seconds * 1e9 if unit == "ns" else (
            seconds * 1e6 if unit == "us" else seconds)

    def last_before(tt, times):
        # times is sorted ascending; O(log n) via bisect. (The old
        # linear scan is O(n) per call and O(n^2) over a whole
        # capture — harmless at 156k samples, unusable at 12.5M.)
        i = bisect.bisect_left(times, tt) - 1
        return times[i] if i >= 0 else None

    def first_after(tt, times):
        i = bisect.bisect_right(times, tt)
        return times[i] if i < len(times) else None

    # ---- I2C event walk (mid crossings) for START/Sr/STOP/data ----
    # Event classification only; timing anchors below use 0.3/0.7*VDD.
    # merged mid-edge events: (time, channel, dir)
    events = []
    for e in scl.edges:
        if e["t_mid"] is not None:
            events.append((e["t_mid"], "SCL", e["dir"]))
    for e in sda.edges:
        if e["t_mid"] is not None:
            events.append((e["t_mid"], "SDA", e["dir"]))
    events.sort()
    scl_mid_falls = [e["t_mid"] for e in scl.edges
                     if e["dir"] < 0 and e["t_mid"] is not None]
    scl_mid_rises = [e["t_mid"] for e in scl.edges
                     if e["dir"] > 0 and e["t_mid"] is not None]

    def prev_rise(tt, rises):
        i = bisect.bisect_left(rises, tt) - 1
        return rises[i] if i >= 0 else None

    starts, stops = [], []  # (time,) SDA fall/rise while SCL high
    for tt, ch, d in events:
        if ch != "SDA":
            continue
        if scl.level_at(tt) != "high":
            continue
        if d < 0:
            starts.append(tt)
        else:
            stops.append(tt)
    # repeated START = a START that occurs while a transaction is open:
    # the second and later STARTs before any STOP.
    sr_times, txn_open = [], False
    for tt, ch, d in events:
        if ch != "SDA" or scl.level_at(tt) != "high":
            continue
        if d < 0:
            if txn_open:
                sr_times.append(tt)
            txn_open = True
        else:
            txn_open = False

    # Protocol structure layer (the reviewer fscl-stop §5, §7): classified SCL
    # rising edges. fSCL below uses this list; other items still use
    # the existing logic and will migrate to it later.
    rise_class = classify_scl_rises(scl.edges, starts, sr_times, stops)

    # anchor maps: mid time -> edge dict (for Figure 38 anchor times)
    sda_fall_by_mid = {e["t_mid"]: e for e in sda.edges
                       if e["dir"] < 0 and e["t_mid"] is not None}
    sda_rise_by_mid = {e["t_mid"]: e for e in sda.edges
                       if e["dir"] > 0 and e["t_mid"] is not None}
    scl_fall_by_mid = {e["t_mid"]: e for e in scl.edges
                       if e["dir"] < 0 and e["t_mid"] is not None}

    # ---- SCL-only: fSCL, tLOW, tHIGH (Figure 38 anchors) ----
    rise_hi = scl.crossings(hi, +1)
    fall_hi = scl.crossings(hi, -1)
    rise_lo = scl.crossings(lo, +1)
    fall_lo = scl.crossings(lo, -1)
    # idle gaps: intervals containing a STOP, a (non-repeated) START,
    # or a repeated START (Sr) are not clock periods / high times.
    # spans_idle is now used for tHIGH ONLY (the reviewer fscl-stop §5): fSCL
    # takes its instances from the classified rise list (rise_class)
    # instead of being patched with idle marks.
    txn_starts = [s for s in starts if s not in sr_times]
    idle_marks = sorted(stops + txn_starts + sr_times)

    def spans_idle(t0, t1):
        return any(t0 < m < t1 for m in idle_marks)

    # Suspected clock stretching (the PM §3.3; the reviewer fscl-stretch §1.3):
    # a SCL low clearly longer than the capture's typical low is
    # flagged. The flag stays on tLOW instances (evidence only, never
    # excluded there — tLOW is min-only, so excluding would not change
    # its value). For fSCL it EXCLUDES the interval from the REPORT
    # pool only (the project owner 2026-12-10 14:28, reporting decision, not a
    # spec requirement). Threshold 1.3x the median low: in Tek000 the
    # normal lows cluster at ~2.56 us and the stretched ones at
    # 3.39-4.07 us, so 1.3x separates the two populations with margin
    # on both sides; 1.3x is this project's heuristic, not a UM10204
    # definition (the reviewer §1.3, §5 R1).
    tlows = []
    for f in fall_lo:
        i = bisect.bisect_right(rise_lo, f)
        if i < len(rise_lo):
            nxt = rise_lo[i]
            tlows.append({"value": to_unit(nxt - f, "us"),
                          "t0_us": f * 1e6, "t1_us": nxt * 1e6,
                          "line": "SCL"})
    med_low_us = (float(np.median([d["value"] for d in tlows]))
                  if tlows else None)
    stretch_thr_us = 1.3 * med_low_us if med_low_us else None
    for d in tlows:
        d["suspected_stretch"] = bool(
            stretch_thr_us is not None and d["value"] > stretch_thr_us)
    # fSCL from the classified rise list (protocol structure layer):
    # periods between consecutive BIT-CLOCK rises within the same
    # transaction. An Sr condition between two bit-clock rises
    # interrupts the clock train, so that interval is not a clock
    # period (the reviewer fscl-sr §5: the Sr interval is tSU;STA + tHD;STA).
    # Intervals ending at a STOP-setup rise are excluded by
    # construction: a STOP-setup rise is not a bit clock (the reviewer
    # fscl-stop §5). spans_idle is NOT used for fSCL any more.
    bit_rises = [r for r in rise_class if r["kind"] == "bit_clock"]
    freqs = []
    for r0, r1 in zip(bit_rises[:-1], bit_rises[1:]):
        if r0["txn"] != r1["txn"]:
            continue
        t0, t1 = r0["t_lo"], r1["t_lo"]
        if t1 <= t0:
            continue
        if any(t0 < s < t1 for s in sr_times):
            continue
        # the low inside this period: fall -> r1 (same interval as the
        # matching tLOW instance); flag the period if that low is stretched
        i0 = bisect.bisect_right(fall_lo, t0)
        i1 = bisect.bisect_left(fall_lo, t1)
        falls_in = fall_lo[i0:i1]
        low_dur_us = (to_unit(t1 - falls_in[0], "us") if falls_in else None)
        is_stretch = bool(
            low_dur_us is not None
            and stretch_thr_us is not None
            and low_dur_us > stretch_thr_us)
        freqs.append({"value": 1.0 / (t1 - t0) / 1e3,
                      "t0_us": t0 * 1e6, "t1_us": t1 * 1e6, "line": "SCL",
                      "txn": r0["txn"], "byte": r0["byte"],
                      "bit": r0["bit"],
                      "low_us": low_dur_us,
                      "low_median_ratio": (
                          (low_dur_us / med_low_us)
                          if low_dur_us is not None and med_low_us
                          else None),
                      "suspected_stretch": is_stretch,
                      "excluded_from_fscl_report": is_stretch})
    # fSCL REPORT pool (the project owner 2026-12-10 14:28, the reviewer fscl-stretch §1.2):
    # the bit-clock pool above, minus suspected-stretching intervals.
    # Excluded instances stay in the JSON (instance_detail keeps the
    # FULL pool with flags + ratios); only the report value/median/n
    # come from the post-exclusion pool. tLOW/tHIGH/other items are
    # untouched. Warning (the reviewer §5 R1): excluded share > ~20% of the
    # full pool, or fewer than 10 instances left after exclusion.
    freqs_full = freqs
    excluded = [d for d in freqs_full if d["suspected_stretch"]]
    freqs_report = [d for d in freqs_full if not d["suspected_stretch"]]
    # fSCL worst (the project owner 2026-12-10 15:04): FASTEST frequency in the
    # report pool — generic margin rule (margin = max - value).
    # The old slowest selection (worst="min_value") is removed.
    # C1 (the reviewer fscl-fastest §1.3/§6): pass lo_lim=None so judge()
    # computes margin = max - value ONLY. Table 11 min 0 is a
    # degenerate bound (a frequency cannot be negative), not a real
    # lower limit; passing min 0 into judge() would compute
    # min(value - 0, 400 - value) and could select a slow cycle
    # instead of the fastest if a future capture had an
    # unexcluded slow cycle below ~192.7 kHz. The result-table
    # Min column is unaffected: write_result_csv takes Min/Max
    # from the profile items, so it still shows Table 11 min 0.
    # tHD;DAT keeps its min 0 — it is a signed time difference
    # that can genuinely go negative, a real lower limit.
    put("fSCL", freqs_report, "kHz", None,
        items["fSCL"]["max"])
    _r = res["fSCL"]
    _full_vals = sorted(float(d["value"]) for d in freqs_full)
    _r["instance_detail"] = freqs_full
    _r["instances_full_pool"] = _full_vals
    _r["median_full_pool"] = (float(np.median(_full_vals))
                              if _full_vals else None)
    _r["n_full_pool"] = len(freqs_full)
    _r["excluded_count"] = len(excluded)
    _r["excluded_instances"] = excluded
    # Slowest full-pool instance: stretching evidence only, kept for
    # the GUI detail panel; it is NOT the judgment value any more.
    _worst_full = (min(freqs_full, key=lambda d: d["value"])
                   if freqs_full else None)
    _r["worst_full_pool"] = (
        {"value": _worst_full["value"],
         "t0_us": _worst_full["t0_us"],
         "t1_us": _worst_full["t1_us"]}
        if _worst_full else None)
    _excl_share = (len(excluded) / len(freqs_full)) if freqs_full else 0.0
    _r["stretch_exclusion_warning"] = bool(
        _excl_share > 0.20 or len(freqs_report) < 10)
    if _r["stretch_exclusion_warning"]:
        _r["stretch_exclusion_warning_reason"] = (
            "疑似 clock stretching 排除佔比 %.1f%%（%d/%d），或排除後"
            "實例數 %d < 10：名目時脈可能不具代表性，請人工覆核"
            % (_excl_share * 100, len(excluded), len(freqs_full),
               len(freqs_report)))
    put("tLOW", tlows, "us", items["tLOW"]["min"], items["tLOW"]["max"])
    thigh = []
    for r in rise_hi:
        i = bisect.bisect_right(fall_hi, r)
        if i < len(fall_hi) and not spans_idle(r, fall_hi[i]):
            thigh.append({"value": to_unit(fall_hi[i] - r, "us"),
                          "t0_us": r * 1e6, "t1_us": fall_hi[i] * 1e6,
                          "line": "SCL"})
    put("tHIGH", thigh, "us", items["tHIGH"]["min"], items["tHIGH"]["max"])

    # ---- tr / tf per line, then worst SINGLE INSTANCE (the project owner 2026-12-10):
    # the instance pool is the union of both lines' edge instances;
    # the final value is the instance with the smallest margin.
    def edge_times(ch):
        """(duration_ns, t_mid_us, t_lo_us, t_hi_us) per edge."""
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

    tr_scl, tf_scl = edge_times(scl)
    tr_sda, tf_sda = edge_times(sda)
    for name, per_line_vals, lo_lim, hi_lim in (
            ("tr", {"SCL": tr_scl, "SDA": tr_sda},
             items["tr"]["min"], items["tr"]["max"]),
            ("tf", {"SCL": tf_scl, "SDA": tf_sda},
             items["tf"]["min"], items["tf"]["max"])):
        insts, per_line = [], {}
        for line, vals in per_line_vals.items():
            durs = [v[0] for v in vals]
            per_line[line] = {
                "median": float(np.median(durs)) if durs else None,
                "n": len(vals)}
            for v in vals:
                insts.append({"value": v[0], "t0_us": v[2],
                              "t1_us": v[3], "line": line})
        put(name, insts, "ns", lo_lim, hi_lim, per_line=per_line)

    # ---- Figure 38 anchors (0.3/0.7*VDD, per item; the reviewer §1.1) ----
    # tHD;STA: SDA falling @30% -> SCL falling @70%
    thd_sta = []
    for tt in starts:
        e = sda_fall_by_mid.get(tt)
        if e is None or e["t_lo"] is None:
            continue
        s_lo = e["t_lo"]
        i = bisect.bisect_right(fall_hi, s_lo)
        if i < len(fall_hi):
            thd_sta.append({"value": to_unit(fall_hi[i] - s_lo, "us"),
                            "t0_us": s_lo * 1e6, "t1_us": fall_hi[i] * 1e6,
                            "line": "SDA/SCL"})
    put("tHD;STA", thd_sta, "us", items["tHD;STA"]["min"],
        items["tHD;STA"]["max"])
    # tSU;STA: SCL rising @70% -> SDA falling @70% (Sr begins;
    # the reviewer tbuf-anchor A11: end was @30%, Figure 38 Sr dimension ends
    # at the upper "+" tick @70%. last_before uses the @70% time,
    # same SCL rising edge, no ambiguity.)
    tsu_sta = []
    for tt in sr_times:
        e = sda_fall_by_mid.get(tt)
        if e is None or e["t_hi"] is None:
            continue
        s_hi = e["t_hi"]
        r = last_before(s_hi, rise_hi)
        if r is not None:
            tsu_sta.append({"value": to_unit(s_hi - r, "us"),
                            "t0_us": r * 1e6, "t1_us": s_hi * 1e6,
                            "line": "SDA/SCL"})
    put("tSU;STA", tsu_sta, "us", items["tSU;STA"]["min"],
        items["tSU;STA"]["max"])
    # tSU;STO: SCL rising @70% -> SDA rising @30% (STOP)
    tsu_sto = []
    for tt in stops:
        e = sda_rise_by_mid.get(tt)
        if e is None or e["t_lo"] is None:
            continue
        s_lo = e["t_lo"]
        r = last_before(s_lo, rise_hi)
        if r is not None:
            tsu_sto.append({"value": to_unit(s_lo - r, "us"),
                            "t0_us": r * 1e6, "t1_us": s_lo * 1e6,
                            "line": "SDA/SCL"})
    put("tSU;STO", tsu_sto, "us", items["tSU;STO"]["min"],
        items["tSU;STO"]["max"])
    # tBUF: SDA rising @70% (STOP complete) -> next SDA falling @70%
    # (next START begins; the reviewer tbuf-anchor A10: end was @30%, Figure 38
    # tBUF dimension ends at the upper "+" tick @70%)
    tbuf = []
    for tt in stops:
        e = sda_rise_by_mid.get(tt)
        if e is None or e["t_hi"] is None:
            continue
        s_hi = e["t_hi"]
        i = bisect.bisect_right(starts, tt)
        if i < len(starts):
            e2 = sda_fall_by_mid.get(starts[i])
            if e2 is None or e2["t_hi"] is None:
                continue
            s_hi2 = e2["t_hi"]
            tbuf.append({"value": to_unit(s_hi2 - s_hi, "us"),
                         "t0_us": s_hi * 1e6, "t1_us": s_hi2 * 1e6,
                         "line": "SDA"})
    put("tBUF", tbuf, "us", items["tBUF"]["min"], items["tBUF"]["max"])

    # ---- data bits: walk SCL falls, classify DAT vs ACK ----
    # Classification (bit counting, decode sampling) keeps mid logic;
    # timing anchors follow Figure 38 (the reviewer §1.1).
    # SDA mid transitions while SCL is low are data/ACK drives.
    sda_mid = [(e["t_mid"], e["dir"]) for e in sda.edges
               if e["t_mid"] is not None]
    sda_mid_times = [tm for tm, _ in sda_mid]  # sorted; bisect target
    sda_by_mid = {e["t_mid"]: e for e in sda.edges
                  if e["t_mid"] is not None}
    tvd_dat_full, tvd_ack_full, thd_dat, tsu_dat = [], [], [], []
    decoded_bits = []  # (time of SCL rise, bit value, is_ack)
    footnote2_violations = 0
    # Fragment bits: bits before the first START (capture began
    # mid-transaction). Their byte phase is unknown (F-1 policy
    # above). No START at all -> every bit is fragment.
    first_start = starts[0] if starts else float("inf")
    fragment_bits = 0
    bit_count = 0  # rises since last START/Sr (1..9; 9 = ACK)
    for fi, f in enumerate(scl_mid_falls):
        # preceding SCL rise
        r_prev = prev_rise(f, scl_mid_rises)
        if r_prev is None:
            continue
        # START (incl. Sr) or STOP in (r_prev, f)? then this fall is
        # a preamble fall, not a bit, and the byte phase restarts
        # from zero. F-1 (the reviewer Stage 2 2026-12-11): resetting only
        # at Sr carried a mid-transaction capture start's wrong
        # phase across STOP->START into the triggered transaction.
        _i = bisect.bisect_right(starts, r_prev)
        if _i < len(starts) and starts[_i] < f:
            bit_count = 0
            continue
        _i = bisect.bisect_right(stops, r_prev)
        if _i < len(stops) and stops[_i] < f:
            bit_count = 0
            continue
        bit_count += 1
        is_ack = (bit_count == 9)
        is_fragment = r_prev < first_start
        if is_fragment:
            fragment_bits += 1
        # SDA level sampled at this rise = the bit value
        bit_val = 0 if sda.level_at(r_prev + 0.1e-6) == "low" else 1
        decoded_bits.append((r_prev, bit_val, is_ack))
        if bit_count == 9:
            bit_count = 0
        # SDA transition after the fall that preceded this rise:
        # find the fall before r_prev
        _i = bisect.bisect_left(scl_mid_falls, r_prev) - 1
        if _i < 0:
            continue
        f_prev = scl_mid_falls[_i]
        f_edge = scl_fall_by_mid.get(f_prev)
        if f_edge is None or f_edge["t_lo"] is None:
            continue
        f_prev_lo = f_edge["t_lo"]
        _j = bisect.bisect_right(sda_mid_times, f_prev)
        trans = []
        while _j < len(sda_mid_times) and sda_mid_times[_j] < r_prev:
            trans.append(sda_by_mid[sda_mid_times[_j]])
            _j += 1
        if trans:
            te = trans[0]
            if te["t_lo"] is None:
                continue
            # tHD;DAT: SCL falling @30% -> SDA transition @30%
            # (FIRST transition only: hold time ends when SDA first
            # leaves the previous bit's level; the release IS the
            # start of invalidity. the reviewer §4.6 — F-1 does not apply.)
            thd_dat.append({"value": to_unit(te["t_lo"] - f_prev_lo, "us"),
                            "t0_us": f_prev_lo * 1e6,
                            "t1_us": te["t_lo"] * 1e6,
                            "line": "SDA/SCL"})
            # tVD;DAT / tVD;ACK: computed independently of tHD;DAT.
            # SCL falling @30% -> SDA output valid: falling @30%,
            # rising @70% (whichever is worse, footnotes [10][11]).
            # F-1 (the reviewer 2026-12-11): a handover window can hold TWO
            # SDA transitions (e.g. transmitter release rising, then
            # receiver ACK pull-down falling; or ACK release rising,
            # then data drive falling). The first is a release
            # transient, not the signal. Take the WORST valid point
            # in the window (latest valid time), not the first.
            valid = []
            for tr_e in trans:
                vt = tr_e["t_lo"] if tr_e["dir"] < 0 else tr_e["t_hi"]
                if vt is not None:
                    valid.append(vt)
            if valid:
                out_t = max(valid)
                inst = {"value": to_unit(out_t - f_prev_lo, "us"),
                        "t0_us": f_prev_lo * 1e6, "t1_us": out_t * 1e6,
                        "line": "SDA/SCL",
                        "n_edges": len(trans),
                        "dirs": "".join("+" if e["dir"] > 0 else "-"
                                        for e in trans)}
                first_vt = (te["t_lo"] if te["dir"] < 0
                            else te["t_hi"])
                if first_vt is not None:
                    inst["first_value"] = to_unit(first_vt - f_prev_lo,
                                                 "us")
                if is_ack:
                    # ACK = SDA low (bit 0) on the 9th clock,
                    # NACK = SDA high (bit 1). NACK instances are
                    # excluded from the tVD;ACK report pool below
                    # (the project owner 2026-12-11 11:23).
                    inst["ack"] = "ACK" if bit_val == 0 else "NACK"
                if is_fragment:
                    # Excluded from both tVD report pools below
                    # (F-1 fragment policy, the project owner 2026-12-11
                    # 17:34); kept in instance_detail as evidence.
                    inst["fragment"] = True
                (tvd_ack_full if is_ack else tvd_dat_full).append(inst)
            # footnote [2] precondition: SCL must already be below
            # 0.3*VDD at the moment SDA ENTERS the indeterminate zone,
            # i.e. SDA rising @30% or SDA falling @70%.
            t_entry = te["t_lo"] if te["dir"] > 0 else te["t_hi"]
            if t_entry is not None and scl.level_at(t_entry) != "low":
                footnote2_violations += 1
    put("tHD;DAT", thd_dat, "us", items["tHD;DAT"]["min"],
        items["tHD;DAT"]["max"])
    # tVD;DAT REPORT pool: fragment instances excluded (F-1 policy
    # above — unknown byte phase makes the DAT/ACK classification
    # itself unreliable, same logic as the project owner's tVD;ACK ruling).
    tvd_dat = [d for d in tvd_dat_full if not d.get("fragment")]
    tvd_dat_frag = [d for d in tvd_dat_full if d.get("fragment")]
    for d in tvd_dat_frag:
        d["excluded_from_tvddat_report"] = True
        d["exclusion_reason"] = (
            "fragment bit before first START — byte phase unknown")
    put("tVD;DAT", tvd_dat, "us", items["tVD;DAT"]["min"],
        items["tVD;DAT"]["max"])
    _r = res["tVD;DAT"]
    _r["instance_detail"] = tvd_dat_full
    _r["instances_full_pool"] = sorted(float(d["value"])
                                       for d in tvd_dat_full)
    _r["n_full_pool"] = len(tvd_dat_full)
    _r["excluded_count"] = len(tvd_dat_frag)
    _r["fragment_excluded_count"] = len(tvd_dat_frag)
    _r["excluded_instances"] = tvd_dat_frag
    _r["exclusion_reason"] = (
        "Fragment instances (bits before the first START, byte "
        "phase unknown) excluded from the tVD;DAT report pool "
        "(F-1, the project owner 2026-12-11 17:34 tVD;ACK ruling; tVD;DAT "
        "exclusion confirmed by the project owner 2026-12-14 10:42).")
    if not tvd_dat:
        if not starts:
            # the project owner 2026-12-14 10:42: no START at all -> tVD not
            # computed; prompt for a wider horizontal scale.
            _r["status_reason"] = (
                "本次擷取未包含 START，無法量測 tVD，請增加水平"
                "刻度（延長擷取時間）以擷取更完整的波形後重新量測")
            _r["na_code"] = "no_start"
        elif tvd_dat_frag:
            _r["status_reason"] = (
                "本次擷取 START 後無可量測 tVD;DAT 實例（第一個 "
                "START 之前的片段位元 %d 個實例已排除），請增加"
                "水平刻度（延長擷取時間）以擷取更完整的波形後"
                "重新量測" % len(tvd_dat_frag))
            _r["na_code"] = "fragment_only"
        else:
            _r["status_reason"] = (
                "本次擷取無可量測 tVD;DAT 實例，請增加水平刻度"
                "（延長擷取時間）以擷取更完整的波形後重新量測")
            _r["na_code"] = "no_instance"
    # tVD;ACK REPORT pool (the project owner 2026-12-11 11:23): ACK instances only;
    # NACK instances are excluded — a NACK slot has no acknowledgement
    # signal to measure. Fragment instances are also excluded (the project owner
    # 2026-12-11 17:34). Mirrors the fSCL stretching-exclusion
    # precedent: excluded instances stay in the JSON with flags, and
    # the exclusion counts are reported.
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
    put("tVD;ACK", tvd_ack, "us", items["tVD;ACK"]["min"],
        items["tVD;ACK"]["max"])
    _r = res["tVD;ACK"]
    _r["instance_detail"] = tvd_ack_full
    _r["instances_full_pool"] = sorted(float(d["value"])
                                       for d in tvd_ack_full)
    _r["n_full_pool"] = len(tvd_ack_full)
    _r["excluded_count"] = len(tvd_ack_nack) + len(tvd_ack_frag)
    _r["nack_excluded_count"] = len(tvd_ack_nack)
    _r["fragment_excluded_count"] = len(tvd_ack_frag)
    _r["excluded_instances"] = tvd_ack_nack + tvd_ack_frag
    _r["exclusion_reason"] = (
        "NACK instances excluded from the tVD;ACK report pool "
        "(the project owner 2026-12-11 11:23): tVD;ACK is the time for the "
        "acknowledgement signal from SCL LOW to SDA output; a NACK "
        "slot has no acknowledgement signal to measure. Fragment "
        "instances (bits before the first START, byte phase "
        "unknown) also excluded (the project owner 2026-12-11 17:34).")
    if not tvd_ack:
        if not starts:
            # the project owner 2026-12-14 10:42: no START at all -> tVD not
            # computed; prompt for a wider horizontal scale.
            _r["status_reason"] = (
                "本次擷取未包含 START，無法量測 tVD，請增加水平"
                "刻度（延長擷取時間）以擷取更完整的波形後重新量測")
            _r["na_code"] = "no_start"
        elif tvd_ack_frag and not tvd_ack_nack:
            _r["status_reason"] = (
                "本次擷取 START 後無可量測 tVD;ACK 實例（第一個 "
                "START 之前的片段位元 %d 個實例已排除），請增加"
                "水平刻度（延長擷取時間）以擷取更完整的波形後"
                "重新量測" % len(tvd_ack_frag))
            _r["na_code"] = "fragment_only"
        elif tvd_ack_nack or tvd_ack_frag:
            _r["status_reason"] = (
                "本次擷取無 ACK 實例（%d 個 NACK 實例、%d 個片段實例"
                "已排除），無法量測 tVD;ACK"
                % (len(tvd_ack_nack), len(tvd_ack_frag)))
            _r["na_code"] = "no_ack"
        else:
            _r["status_reason"] = (
                "本次擷取無可量測 tVD;ACK 實例，請增加水平刻度"
                "（延長擷取時間）以擷取更完整的波形後重新量測")
            _r["na_code"] = "no_instance"
    # tSU;DAT: SDA transition @30% (either direction) -> SCL rising @30%
    for tm, _ in sda_mid:
        if scl.level_at(tm) == "low":
            te = sda_by_mid.get(tm)
            if te is None or te["t_lo"] is None:
                continue
            t_lo = te["t_lo"]
            r = first_after(t_lo, rise_lo)
            if r is not None:
                tsu_dat.append({"value": to_unit(r - t_lo, "ns"),
                                "t0_us": t_lo * 1e6, "t1_us": r * 1e6,
                                "line": "SDA/SCL"})
    put("tSU;DAT", tsu_dat, "ns", items["tSU;DAT"]["min"],
        items["tSU;DAT"]["max"])

    # ---- VnL / VnH: REMOVED 2026-12-10 (the project owner). No level-derived
    # items in Phase 1 (13 items). Do not compute, report or plot them.

    detail = {
        "starts_us": [x * 1e6 for x in starts],
        "stops_us": [x * 1e6 for x in stops],
        "sr_us": [x * 1e6 for x in sr_times],
        # protocol structure layer: classified SCL rising edges
        # (the reviewer fscl-stop §5, §7); other items will migrate to it later
        "scl_rise_classification": [
            {"t_lo_us": r["t_lo"] * 1e6,
             "t_mid_us": (r["t_mid"] * 1e6 if r["t_mid"] is not None
                          else None),
             "kind": r["kind"], "txn": r["txn"], "byte": r["byte"],
             "bit": r["bit"], "sr_preamble": r["sr_preamble"]}
            for r in rise_class],
        "scl_rise_counts": {k: sum(1 for r in rise_class
                                   if r["kind"] == k)
                            for k in ("bit_clock", "stop_setup", "idle")},
        "decoded_bits": [(float(tt) * 1e6, int(b), bool(a))
                         for tt, b, a in decoded_bits],
        # bits before the first START (unknown byte phase, F-1);
        # excluded from tVD pools and decode_bytes
        "fragment_bits": fragment_bits,
        "footnote2_violations": footnote2_violations,
        "scl_edges": len(scl.edges),
        "sda_edges": len(sda.edges),
        "worst_cases": worst_cases,
    }
    return res, detail


# ---------------------------------------------------------------- results
def write_result_csv(path, results, items, mode, name):
    """Screenshot column: the worst instance's zoom-in view
    (<name>_zoom_<item>.png) for items with an instance, else the full
    waveform view (<name>_waveform.png) for n/a items."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(RESULT_COLUMNS)
        for item in TABLE11_ORDER:
            r = results[item]
            it = items[item]
            shot = ("%s_zoom_%s.png" % (name, item)
                    if r.get("worst") is not None
                    else "%s_waveform.png" % name)
            val = r["value"]
            if val is None:
                w.writerow([item, it["parameter"], mode,
                            fmt_limit(it["min"], it["unit"]),
                            fmt_limit(it["max"], it["unit"]),
                            fmt_value(val, it["unit"]),
                            fmt_value(r["margin"], it["unit"]),
                            it["unit"], "n/a", shot])
            else:
                w.writerow([item, it["parameter"], mode,
                            fmt_limit(it["min"], it["unit"]),
                            fmt_limit(it["max"], it["unit"]),
                            fmt_value(val, it["unit"]),
                            fmt_value(r["margin"], it["unit"]),
                            it["unit"],
                            "Pass" if r["pass"] else "Fail",
                            shot])


def decode_bytes(detail):
    """Group decoded bits (MSB first, 8 data + ACK) into bytes.

    Fragment bits (before the first START; unknown byte phase,
    F-1) are skipped — grouping them garbles every following byte
    (172756 pre-fix output was nonsense). Bits after the first
    START are phase-aligned because bit_count resets at START/STOP.
    """
    starts = detail.get("starts_us") or []
    first_start_us = starts[0] if starts else float("inf")
    out, cur = [], []
    for t_us, bit, is_ack in detail["decoded_bits"]:
        if t_us < first_start_us:
            continue
        if is_ack:
            if len(cur) == 8:
                byte = 0
                for b in cur:
                    byte = (byte << 1) | b
                out.append((byte, bit))  # (byte value, ack bit: 0 = ACK)
            cur = []
        else:
            cur.append(bit)
    return out


# ---------------------------------------------------------------- synthetic
def synth_waveform(params, vdd=5.0, dt=2e-9):
    """Generate a synthetic SDA/SCL transaction with KNOWN parameters.

    params: tLOW, tHIGH, tr, tf (threshold-crossing ns), tHD_STA, tSU_STA,
    tHD_DAT, tSU_STO, tBUF (ns), Vlow, Vhigh, bytes (list, Sr after 2nd).
    params may also carry "acks": list of 0/1 per transmitted byte
    (default all 0 = ACK); 1 = NACK slot (SDA stays HIGH). Test-only
    knob for the tVD;ACK NACK-exclusion rule (the project owner 2026-12-11 11:23):
    all-NACK synthesises a capture with no ACK instance (tVD;ACK n/a).
    Returns (t, scl, sda, nominal) with t in seconds.
    Edge centres are mid-level (0.5*VDD) crossing times; ramp duration is
    scaled so the 0.3->0.7 threshold interval equals tr/tf:
    ramp_full = tr * (Vhigh-Vlow) / (0.4*VDD).
    """
    Vlow, Vhigh = params["Vlow"], params["Vhigh"]
    tr, tf = params["tr"], params["tf"]
    ramp_r = tr * (Vhigh - Vlow) / (0.4 * vdd) * 1e-9
    ramp_f = tf * (Vhigh - Vlow) / (0.4 * vdd) * 1e-9
    ns = 1e-9
    # edge lists: (centre_time_s, new_level) per channel
    scl_e, sda_e = [], []

    def add(lst, t_center, level):
        lst.append((t_center, level))

    t = 2000 * ns  # idle before START
    # START: SDA falls, then SCL falls tHD_STA later
    add(sda_e, t, Vlow)
    scl_fall = t + params["tHD_STA"] * ns
    cur_sda = Vlow
    # helper to run one byte (8 bits + ACK) starting with SCL low at fall_t.
    # Adds the SCL fall for each bit, the SDA set tHD_DAT after each fall,
    # and the SCL rise tLOW after each fall. Returns the time of the NEXT
    # SCL fall (after the ACK high period); SCL is HIGH at that point and
    # that fall has NOT been added yet. ack=1 synthesises a NACK slot.
    acks = params.get("acks") or [0] * 5  # one per transmitted byte

    def run_byte(fall_t, byte, ack=0):
        nonlocal cur_sda
        bits = [(byte >> (7 - i)) & 1 for i in range(8)] + [ack]
        for bit in bits:
            add(scl_e, fall_t, Vlow)
            lvl = Vhigh if bit else Vlow
            if lvl != cur_sda:
                add(sda_e, fall_t + params["tHD_DAT"] * ns, lvl)
                cur_sda = lvl
            rise_t = fall_t + params["tLOW"] * ns
            add(scl_e, rise_t, Vhigh)
            fall_t = rise_t + params["tHIGH"] * ns
        return fall_t

    # byte 0 (0x50) and byte 1 (0x17)
    fall_t = run_byte(scl_fall, params["bytes"][0], acks[0])
    fall_t = run_byte(fall_t, params["bytes"][1], acks[1])
    # repeated START: SCL falls (end of ACK high), target releases SDA
    # during the low period, SCL rises, SDA falls for Sr tSU_STA after
    # that rise, SCL falls tHD_STA after the SDA fall.
    add(scl_e, fall_t, Vlow)
    if cur_sda != Vhigh:
        add(sda_e, fall_t + params["tHD_DAT"] * ns, Vhigh)
        cur_sda = Vhigh
    rise_t = fall_t + params["tLOW"] * ns
    add(scl_e, rise_t, Vhigh)
    sr_fall = rise_t + params["tSU_STA"] * ns
    add(sda_e, sr_fall, Vlow)
    cur_sda = Vlow
    fall_t = sr_fall + params["tHD_STA"] * ns
    fall_t = run_byte(fall_t, params["bytes"][2], acks[2])
    fall_t = run_byte(fall_t, params["bytes"][3], acks[3])
    # STOP: SCL falls (end of ACK high), SDA stays low, SCL rises,
    # SDA rises tSU_STO after that rise (STOP condition, SCL high).
    add(scl_e, fall_t, Vlow)
    rise_t = fall_t + params["tLOW"] * ns
    add(scl_e, rise_t, Vhigh)
    stop_t = rise_t + params["tSU_STO"] * ns
    add(sda_e, stop_t, Vhigh)
    cur_sda = Vhigh
    # bus free, then a second START + one byte + STOP (gives a tBUF instance)
    start2 = stop_t + params["tBUF"] * ns
    add(sda_e, start2, Vlow)
    cur_sda = Vlow
    fall_t = start2 + params["tHD_STA"] * ns
    fall_t = run_byte(fall_t, params["bytes"][0], acks[4])
    add(scl_e, fall_t, Vlow)
    rise_t = fall_t + params["tLOW"] * ns
    add(scl_e, rise_t, Vhigh)
    stop2 = rise_t + params["tSU_STO"] * ns
    add(sda_e, stop2, Vhigh)
    end_t = stop2 + 3000 * ns

    # NOTE: ramp duration depends on the direction of THIS edge
    # (rise -> ramp_r, fall -> ramp_f), so edges are built with build2.
    def build2(edge_list, start_level):
        pts = [(0.0, start_level)]
        cur = start_level
        for tc, lvl in sorted(edge_list):
            ramp = ramp_r if lvl > cur else ramp_f
            pts.append((tc - ramp / 2, cur))
            pts.append((tc + ramp / 2, lvl))
            cur = lvl
        pts.append((end_t, cur))
        xs = np.array([p[0] for p in pts])
        ys = np.array([p[1] for p in pts])
        tt = np.arange(0, end_t, dt)
        return tt, np.interp(tt, xs, ys)

    tt_scl, scl = build2(scl_e, Vhigh)
    _, sda = build2(sda_e, Vhigh)
    nominal = {
        "fSCL_kHz": 1.0 / ((params["tLOW"] + params["tHIGH"]) * 1e-9) / 1e3,
        "tLOW_us": params["tLOW"] / 1e3,
        "tHIGH_us": params["tHIGH"] / 1e3,
        "tr_ns": params["tr"], "tf_ns": params["tf"],
        "tHD;STA_us": params["tHD_STA"] / 1e3,
        "tSU;STA_us": params["tSU_STA"] / 1e3,
        "tHD;DAT_us": params["tHD_DAT"] / 1e3,
        "tSU;STO_us": params["tSU_STO"] / 1e3,
        "tBUF_us": params["tBUF"] / 1e3,
    }
    return tt_scl, scl, sda, nominal


# ---------------------------------------------------------------- plotting
def _fig38_axes(plt, title):
    """Two stacked lanes in UM10204 Figure 38 order (the project owner
    2026-12-15): SDA on top, SCL below, shared time axis. Returns
    (fig, ax_sda, ax_scl). Used by every waveform PNG (overview,
    zoom, worst-instance zoom) so GUI preview, HTML report figures
    and exported PNGs all align with the spec figure."""
    fig, (ax_sda, ax_scl) = plt.subplots(
        2, 1, sharex=True, figsize=(13, 6.5))
    ax_sda.set_title(title)
    ax_sda.set_ylabel("SDA (V)")
    ax_scl.set_ylabel("SCL (V)")
    ax_scl.set_xlabel("Time (us)")
    for ax in (ax_sda, ax_scl):
        ax.set_ylim(-0.5, 5.6)
        ax.grid(True, alpha=0.25)
    return fig, ax_sda, ax_scl


def _fig38_traces(ax_sda, ax_scl, tus, scl, sda, lo, hi, lw):
    ax_sda.plot(tus, sda, color="#0097a7", lw=lw, label="CH2 SDA")
    ax_scl.plot(tus, scl, color="#c8a400", lw=lw, label="CH1 SCL")
    for ax in (ax_sda, ax_scl):
        ax.axhline(hi, color="gray", ls="--", lw=0.8)
        ax.axhline(lo, color="gray", ls="--", lw=0.8)
        ax.legend(loc="upper right", fontsize=9)


def plot_waveform(t, scl, sda, vdd, results, detail, out_path, title,
                  t_range=None, annotate=True):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch

    lo, hi = 0.3 * vdd, 0.7 * vdd
    tus = t * 1e6
    # Display only: for very long captures (Tek001: 12.5M samples) the
    # overview is decimated for rendering — the MEASUREMENT always uses
    # the full-resolution data. The decimation is noted in the title
    # and in the run-report; it is never silent.
    plot_t, plot_scl, plot_sda = tus, scl, sda
    decim_note = ""
    if len(t) > 1_000_000:
        stride = int(math.ceil(len(t) / 200_000))
        plot_t = tus[::stride]
        plot_scl = scl[::stride]
        plot_sda = sda[::stride]
        decim_note = (" (overview display-decimated 1:%d; measurement "
                      "uses full data)" % stride)
    fig, ax_sda, ax_scl = _fig38_axes(plt, title + decim_note)
    ax = ax_sda  # annotations span both lanes via the loop below
    _fig38_traces(ax_sda, ax_scl, plot_t, plot_scl, plot_sda,
                  lo, hi, lw=1.0)
    for lane_ax in (ax_sda, ax_scl):
        lane_ax.text(plot_t[-1], hi + 0.08,
                     "VIH = 0.7×VDD = %.2f V" % hi,
                     ha="right", va="bottom", fontsize=8, color="gray")
        lane_ax.text(plot_t[-1], lo + 0.08,
                     "VIL = 0.3×VDD = %.2f V" % lo,
                     ha="right", va="bottom", fontsize=8, color="gray")
    if t_range:
        ax_sda.set_xlim(*t_range)
    if annotate:
        # vertical cursors: START / Sr / STOP (Figure 38 S / Sr / P)
        for x, lab in ((detail["starts_us"], "S / Sr"),
                       (detail["stops_us"], "P")):
            for xx in x:
                if t_range and not (t_range[0] <= xx <= t_range[1]):
                    continue
                for lane_ax in (ax_sda, ax_scl):
                    lane_ax.axvline(
                        xx, color="red" if lab == "P" else "green",
                        ls=":", lw=1.0, alpha=0.7)
        # worst-case instances (worst single instance rule): magenta
        # markers + label box, dual-line items only (per-item zooms
        # cover the other items)
        wc_lines = []
        for name, wc in detail.get("worst_cases", {}).items():
            if name not in ("tr", "tf"):
                continue
            tx = wc.get("time_us")
            if tx is None:
                continue
            if t_range and not (t_range[0] <= tx <= t_range[1]):
                continue
            for lane_ax in (ax_sda, ax_scl):
                lane_ax.axvline(tx, color="magenta", ls="--",
                                lw=1.2, alpha=0.9)
            unit = "ns" if name in ("tr", "tf") else "V"
            wc_lines.append(
                "%s worst %s: %.1f %s (margin %+.1f %s; median %.1f %s) "
                "@ %.3f us"
                % (name, wc["line"], wc["value"], unit, wc["margin"], unit,
                   wc["median"], unit, tx))
        if wc_lines:
            ax.text(0.01, 0.97,
                    "Worst case (single instance):\n" + "\n".join(wc_lines),
                    transform=ax.transAxes, ha="left", va="top", fontsize=8,
                    color="magenta",
                    bbox=dict(boxstyle="round,pad=0.3", fc="white",
                              ec="magenta", alpha=0.85))
        # first tLOW / tHIGH span on SCL (annotate the first full cycle)
        ax.annotate("", xy=(0, 0), xytext=(0, 0))  # no-op, keeps import used
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_zoom(t, scl, sda, vdd, detail, out_path, title):
    """Zoom on the first START + first byte, with Figure 38 style labels."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    lo, hi = 0.3 * vdd, 0.7 * vdd
    tus = t * 1e6
    starts = detail["starts_us"]
    if not starts:
        return
    x0 = max(tus[0], starts[0] - 3)
    x1 = starts[0] + 30
    # Slice to the display window first: exact data, no downsampling,
    # and it keeps 12.5M-sample captures plottable.
    i0 = max(0, int(np.searchsorted(tus, x0)) - 2)
    i1 = min(len(tus), int(np.searchsorted(tus, x1)) + 2)
    tus, scl, sda = tus[i0:i1], scl[i0:i1], sda[i0:i1]
    fig, ax_sda, ax_scl = _fig38_axes(plt, title)
    ax = ax_sda
    _fig38_traces(ax_sda, ax_scl, tus, scl, sda, lo, hi, lw=1.2)
    ax_sda.set_xlim(x0, x1)
    for xx in starts:
        if x0 <= xx <= x1:
            for lane_ax in (ax_sda, ax_scl):
                lane_ax.axvline(xx, color="green", ls=":", lw=1.2)
            ax.text(xx, 5.25, "S", color="green", fontsize=11,
                    ha="center", fontweight="bold")
    for xx in detail["stops_us"]:
        if x0 <= xx <= x1:
            for lane_ax in (ax_sda, ax_scl):
                lane_ax.axvline(xx, color="red", ls=":", lw=1.2)
            ax.text(xx, 5.25, "P", color="red", fontsize=11,
                    ha="center", fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_worst_zoom(t, scl, sda, vdd, item, wc, res_item, out_path, title):
    """Zoom-in on one item's worst single instance (Figure 38 style).

    Vertical dotted cursors at the two Figure 38 anchor times, a
    double-headed dimension arrow between them labelled with the
    worst instance value, and a text box with worst value, median
    (reference only), margin and limits. tr/tf: window +-0.6 us around
    the worst edge. Other items: window covering the instance interval
    plus padding.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    lo, hi = 0.3 * vdd, 0.7 * vdd
    tus = t * 1e6
    tx = wc["time_us"]
    if tx is None:
        return
    t0, t1 = wc.get("t_lo_us"), wc.get("t_hi_us")
    if item in ("tr", "tf"):
        half = 0.6
    else:
        span = (abs(t1 - t0) if t0 is not None and t1 is not None else 0.0)
        half = min(max(0.3 * span, 1.0), 50.0) + span / 2.0
    x0, x1 = max(tus[0], tx - half), min(tus[-1], tx + half)
    # Slice to the display window first: exact data, no downsampling,
    # and it keeps 12.5M-sample captures plottable.
    i0 = max(0, int(np.searchsorted(tus, x0)) - 2)
    i1 = min(len(tus), int(np.searchsorted(tus, x1)) + 2)
    tus, scl, sda = tus[i0:i1], scl[i0:i1], sda[i0:i1]
    unit = {"fSCL": "kHz", "tr": "ns", "tf": "ns"}.get(item, "us")
    fig, ax_sda, ax_scl = _fig38_axes(plt, title)
    ax = ax_sda
    _fig38_traces(ax_sda, ax_scl, tus, scl, sda, lo, hi, lw=1.2)
    ax_sda.set_xlim(x0, x1)
    # worst-case instance cursor (magenta) + its Figure 38 anchors
    for lane_ax in (ax_sda, ax_scl):
        lane_ax.axvline(tx, color="magenta", ls="--", lw=1.5)
    ax.text(tx, 5.35, "worst %s (%s)" % (item, wc["line"]), color="magenta",
            fontsize=10, ha="center", fontweight="bold")
    anchors = [a for a in (t0, t1)
               if a is not None and x0 <= a <= x1]
    for a in anchors:
        for lane_ax in (ax_sda, ax_scl):
            lane_ax.axvline(a, color="magenta", ls=":", lw=1.2)
    if len(anchors) == 2 and anchors[1] > anchors[0]:
        # Figure 38 style dimension arrow between the two anchors
        y_arrow = 5.15
        ax.annotate("", xy=(anchors[1], y_arrow),
                    xytext=(anchors[0], y_arrow),
                    arrowprops=dict(arrowstyle="<->", color="magenta",
                                    lw=1.5))
        ax.text((anchors[0] + anchors[1]) / 2.0, y_arrow - 0.30,
                "%s = %s %s" % (item, fmt_value(wc["value"], unit), unit),
                color="magenta", fontsize=10, ha="center",
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.2", fc="white",
                          ec="none", alpha=0.85))
    lo_lim = res_item["min_lim"]
    hi_lim = res_item["max_lim"]
    lim_txt = "limits: %s .. %s %s" % (
        fmt_limit(lo_lim, unit) if lo_lim is not None else "-",
        fmt_limit(hi_lim, unit) if hi_lim is not None else "-",
        unit)
    med = wc.get("median")
    ax.text(0.01, 0.03,
            "%s worst instance: %s %s (line %s) @ %.3f us\n"
            "median (reference only): %s %s; margin %s %s\n%s"
            % (item, fmt_value(wc["value"], unit), unit, wc["line"], tx,
               fmt_value(med, unit) if med is not None else "-",
               unit, fmt_value(wc["margin"], unit), unit, lim_txt),
            transform=ax.transAxes, ha="left", va="bottom", fontsize=9,
            color="magenta",
            bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="magenta",
                      alpha=0.9))
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_item_zooms(t, scl, sda, vdd, name, res, det, outdir, label):
    """Per-item worst-instance zoom-in views for every measured item."""
    for item in TABLE11_ORDER:
        wc = det.get("worst_cases", {}).get(item)
        if wc is None:
            continue
        plot_worst_zoom(t, scl, sda, vdd, item, wc, res[item],
                        os.path.join(outdir, "%s_zoom_%s.png" % (name, item)),
                        "%s — worst-case %s zoom-in (%s)"
                        % (label, item, wc["line"]))


# ---------------------------------------------------------------- main
def run_case(name, t, scl, sda, vdd, mode, outdir, items):
    results, detail = measure(t, scl, sda, vdd, items)
    write_result_csv(os.path.join(outdir, "%s_result.csv" % name),
                     results, items, mode, name)
    with open(os.path.join(outdir, "%s_measurements.json" % name), "w", encoding="utf-8") as f:
        json.dump({"results": {k: {kk: (vv if not isinstance(vv, list) else vv)
                                   for kk, vv in v.items()}
                               for k, v in results.items()},
                   "detail": detail}, f, indent=1, default=float)
    return results, detail


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--vdd", type=float, default=5.0)
    ap.add_argument("--mode", default="Fm", choices=["Sm", "Fm", "Fm+"])
    ap.add_argument("--out", default=None)
    ap.add_argument("--csv", default=REAL_CSV,
                    help="real capture CSV (default: i2c_ALL.csv)")
    ap.add_argument("--name", default="real",
                    help="output prefix for the real case "
                         "(default: real; e.g. tek000)")
    args = ap.parse_args()
    vdd, mode = args.vdd, args.mode
    real_csv = args.csv
    name = args.name
    if not os.path.isfile(real_csv):
        print("capture CSV not found: %s\n"
              "The default is the dev-VM self-test capture (not "
              "shipped in the package); pass --csv <capture.csv>."
              % real_csv, file=sys.stderr)
        return 2
    outdir = args.out or os.path.join(_HERE, "output")
    os.makedirs(outdir, exist_ok=True)
    items = load_profile(PROFILE_PATH, vdd, mode)
    print("profile: %s, VDD=%.3g V, mode=%s, items=%d"
          % (PROFILE_PATH, vdd, mode, len(items)))
    print("tf min (formula 20*(VDD/5.5)) = %.6f ns"
          % (20.0 * (vdd / 5.5)))

    # ---- synthetic self-test (engine validation only) ----
    base = {"tLOW": 2500, "tHIGH": 2500, "tr": 100, "tf": 100,
            "tHD_STA": 1000, "tSU_STA": 1000, "tHD_DAT": 500,
            "tSU_STO": 1000, "tBUF": 2000, "Vlow": 0.2, "Vhigh": 4.9,
            # wire bytes of the real capture (7-bit address 0x50:
            # write 0xA0, data 0x17, read 0xA1, data 0x3E)
            "bytes": [0xA0, 0x17, 0xA1, 0x3E]}
    synth_results = {}
    for case, over in (("synth_pass", {}),
                       ("synth_fail", {"tr": 10, "tf": 400, "tLOW": 1000})):
        p = dict(base)
        p.update(over)
        t, scl, sda, nominal = synth_waveform(p, vdd=vdd)
        res, det = run_case(case, t, scl, sda, vdd, mode, outdir, items)
        synth_results[case] = {"results": res, "detail": det,
                               "nominal": nominal}
        npass = sum(1 for r in res.values() if r["pass"] is True)
        nfail = sum(1 for r in res.values() if r["pass"] is False)
        print("%s: %d Pass, %d Fail, %d n/a (of 13)"
              % (case, npass, nfail,
                 sum(1 for r in res.values() if r["pass"] is None)))
        plot_waveform(t, scl, sda, vdd, res, det,
                      os.path.join(outdir, "%s_waveform.png" % case),
                      "%s — synthetic (known parameters, VDD=%.1f V)"
                      % (case, vdd))
        plot_item_zooms(t, scl, sda, vdd, case, res, det, outdir,
                        "Synthetic %s" % case)

    # ---- real capture (main deliverable) ----
    t, ch = load_tek_merged(real_csv)
    scl, sda = ch[1], ch[2]
    print("real capture: %s, n=%d, dt=%.1f ns, range %.1f..%.1f us, "
          "md5=%s" % (real_csv, len(t), np.median(np.diff(t)) * 1e9,
                      t[0] * 1e6, t[-1] * 1e6, md5_of(real_csv)))
    res, det = run_case(name, t, scl, sda, vdd, mode, outdir, items)
    npass = sum(1 for r in res.values() if r["pass"] is True)
    nfail = sum(1 for r in res.values() if r["pass"] is False)
    nna = sum(1 for r in res.values() if r["pass"] is None)
    print("%s: %d Pass, %d Fail, %d n/a (of 13)" % (name, npass, nfail, nna))
    print("decoded bytes:", [(hex(b), "ACK" if a == 0 else "NACK")
                             for b, a in decode_bytes(det)])
    for item in ("tr", "tf"):
        r = res[item]
        w = r.get("worst") or {}
        print("worst %s: line=%s value=%s margin=%s @ %.3f us"
              % (item, w.get("line"),
                 fmt_value(r["value"], items[item]["unit"]),
                 fmt_value(r["margin"], items[item]["unit"]),
                 w.get("instance_time_us")
                 if w.get("instance_time_us") is not None else float("nan")))
    csv_base = os.path.basename(real_csv)
    plot_waveform(t, scl, sda, vdd, res, det,
                  os.path.join(outdir, "%s_waveform.png" % name),
                  "Real capture %s — CH1 SCL, CH2 SDA (VDD=%.1f V, %s)"
                  % (csv_base, vdd, mode))
    plot_zoom(t, scl, sda, vdd, det,
              os.path.join(outdir, "%s_waveform_zoom.png" % name),
              "Real capture %s — zoom: START + first byte (Figure 38 style)"
              % csv_base)
    # worst-case zoom-in views, one per measured item
    # (worst single instance rule, the project owner 2026-12-10)
    plot_item_zooms(t, scl, sda, vdd, name, res, det, outdir,
                    "Real capture %s" % csv_base)

    with open(os.path.join(outdir, "synth_validation.json"), "w", encoding="utf-8") as f:
        json.dump({k: {"nominal": v["nominal"],
                       "measured": {ik: iv["value"]
                                    for ik, iv in v["results"].items()},
                       "pass_fail": {ik: iv["pass"]
                                     for ik, iv in v["results"].items()}}
                   for k, v in synth_results.items()},
                  f, indent=1, default=str)
    print("outputs in %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
