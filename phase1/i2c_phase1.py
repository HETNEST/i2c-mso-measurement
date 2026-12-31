#!/usr/bin/env python3
"""
I2C Phase 1 offline prototype — Developer (development).

Frozen profile: since platform stage 1.1 (2026-12-18) the product
  loads i2c_profile_v2.json (schema v2 registry) beside this file
  via registry_loader.py (validated on every load). At stage 1.2
  the former profile YAML + result-table template CSV retired
  (files deleted, legacy loader removed): the registry is the
  single source for limits, parameter text, item order, modes,
  anchors and GUI grouping. Loader-vs-legacy field-for-field
  equivalence (Sm/Fm/Fm+ x VDD 5.0/3.3/1.8) was verified before
  retirement and is recorded with the retired files' hashes in
  files/platform-stage1-2-registry-convergence-2026-12-18.md.
  At stage 1.4 the platform infrastructure moved out of this
  file: ChannelEdges/judge/put_result live in platform_core.py
  (thresholds caller-supplied as evaluated volts) and registry
  loading/caching/threshold evaluation in registry_loader.py;
  this file is the protocol pack (13-item extraction, synth,
  plotting) plus thin re-exports. At stage 1.5 the two-wire
  structure layer (event walk, classify_scl_rises, bit
  counting + fragment marking) moved to twowire_structure.py,
  shared by the SCL/SDA bus family; measure() consumes its
  classify_structure() output. At stage 1.6 the 13-item
  extraction + pool-policy execution moved to
  i2c_extractors.py (the I2C protocol pack); measure() is
  wiring only -- thresholds/structure/context in, pack
  extractors in historical put order, platform put_result
  judgment, detail assembly. At stage 1.7 the synthetic
  waveform generator moved to the pack module i2c_synth.py
  (re-exported here), the FakeSession scripted content moved
  to the pack module i2c_fake_content.py, and the plotting
  below became registry-driven (lane order/labels/channels,
  threshold volts/labels, item units and per-line item set
  read from the registry; Figure 38 order unchanged).
  Plotting/CLI remain here.
  status: frozen_table11_2026-12-10 (Verifier verification 2026-12-10)
  Scope: UM10204 Rev. 7.0 Table 11 only, Cb excluded, 13 items, Sm/Fm/Fm+.
  VnL/VnH REMOVED 2026-12-10 (Maintainer): their derivation needs Cb
  consideration, removed to avoid controversy. They are not computed,
  reported or plotted anywhere in this prototype.
  Thresholds 0.3*VDD / 0.7*VDD. VDD is a parameter (default 5.0 V), never hard-coded.
  Blank limit in Table 11 = no limit on that side ("—", ignored, no Pass/Fail effect).
  Margin: only-min -> value-min; only-max -> max-value; both -> min(value-min, max-value).
  margin >= 0 is Pass, margin < 0 is Fail (value exactly on a limit passes).
  tf min is the FORMULA 20*(VDD/5.5) (= 18.1818... ns at 5 V), never the rounded 18.18/18.2.
  Dual-line aggregation (B3 — revised by Maintainer 2026-12-10, superseded by
  the worst-single-instance rule 2026-12-10 10:50): tr/tf report the
  WORST SINGLE INSTANCE (smallest margin) across both lines' edge
  instances; tLOW/tHIGH/fSCL are SCL only. This worst case is WITHIN
  this single capture and is separate from the deferred cross-capture
  statistics below. The worst-case instance is marked with a zoom-in
  view in the waveform screenshot. Tie-break: if two instances have
  exactly equal margin, the smaller measured value is reported.
  (For fSCL, margin = max - value, so equal margin means equal
  frequency and the tie-break is moot.)
  Timing anchors follow Figure 38 (Verifier verification 2026-12-10,
  phase1-profile-verification-2026-12-10-anchors-worstcase.md §1.1):
  edges are timed at 0.3*VDD / 0.7*VDD crossings, never at mid 0.5*VDD,
  and the two ends of each item take different levels per item
  (e.g. tHD;STA is SDA falling @30% -> SCL falling @70%).
  fSCL instances (Verifier fscl-stop §5, 2026-12-10): periods between
  consecutive BIT-CLOCK SCL rising edges within the same transaction
  (see classify_scl_rises, the protocol structure layer). A STOP-setup
  rise (the first rise after a transaction's last 9th clock) is not a
  bit clock; an interval containing an Sr condition is not a clock
  period (the Sr interrupts the clock train). Do not patch fSCL with
  spans_idle marks; spans_idle is kept for tHIGH only.
  fSCL REPORT pool (Maintainer 2026-12-10 14:28, Verifier fscl-stretch §1.2):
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
  as median_full_pool). fSCL worst selection (Maintainer 2026-12-10 15:04,
  profile revision_2026-12-10_fscl_fastest): the FASTEST frequency in
  the post-exclusion pool — the generic margin rule, margin =
  max - value, smallest margin = largest frequency. Table 11 fSCL
  has only a max limit; min 0 is a degenerate lower bound ("no lower
  limit"), not a real bound. This replaces the earlier
  slowest-frequency selection (worst="min_value", removed 2026-12-10).
  tBUF (Maintainer 2026-12-10 14:26): needs a STOP followed by the next
  START inside the same capture. With 0 instances the result is n/a
  and a status_reason prompt is recorded in the JSON — never a forced
  value.
  tVD;ACK REPORT pool (Maintainer 2026-12-11 11:23): only ACK instances
  (9th-clock slots where SDA is driven LOW) enter the report pool.
  NACK instances are excluded: tVD;ACK is the time for the
  acknowledgement signal from SCL LOW to SDA output, and a NACK slot
  has no acknowledgement signal to measure. This mirrors the fSCL
  stretching-exclusion precedent: excluded NACK instances stay in the
  detailed JSON (ack: "NACK", excluded_from_tvdack_report: true)
  and the exclusion count is reported; value/margin/Pass-Fail come
  from the ACK-only pool. If a capture has no ACK instance the result
  is n/a with a status_reason — never a forced value.
  Handover rule (F-1, Verifier 2026-12-11; footnotes [10][11] "whichever
  is worse"): a window (SCL LOW) can hold TWO SDA transitions
  (transmitter release rising, then receiver ACK pull-down falling;
  same for tVD;DAT: ACK release rising, then data drive falling).
  The value is the WORST valid point in the window (latest valid
  time), never the first transition (the release transient). tVD
  instances record n_edges / dirs / first_value for audit. tHD;DAT
  is unaffected: hold time takes the FIRST transition (Verifier §4.6).

  Item, Parameter, Mode, Min, Max, Measurement value, Margin, Unit, Pass/Fail, Screenshot.
  Limits come from the registry runnable-mode tables.

Phase 1 scope decision (Maintainer 2026-12-10 09:48, judgment revised
2026-12-10 10:50): SINGLE-CAPTURE analysis only. The reported value
for each item is the WORST SINGLE INSTANCE in THIS capture (smallest
margin, across SDA and SCL); the median of the instances is kept in
the detailed JSON as reference only and does not take part in the
judgment. NO statistics columns in the result table. Statistics
(repeated min/max/mean, worst-case) are a future stage. (The earlier
median rule and the B3 worst-line-median rule are void.)

Main input (Maintainer 2026-12-10 09:45/09:48): the REAL dual-channel capture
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
import csv
import hashlib
import json
import math
import os
import sys

import numpy as np

# ---------------------------------------------------------------- paths
# Layout-independent data-file resolution (v14, run-report §25).
# The v13 live run crashed on Maintainer' PC: the profile path was built from
# a hard-coded dev-VM home path (~/workspace/goals/...) that does not
# exist in the shipped package layout (phase1/ + phase2/ siblings
# under C:\path\to\i2c-project\). Data files are searched
# relative to THIS file, in order:
#   1. <phase1 dir>/<name>          — shipped package layout
#   2. <phase1 dir>/../files/<name> — VM goal-workspace layout
#   3. legacy dev-VM home path      — last-resort fallback only
# The resolution mechanism moved to the platform module
# registry_loader at stage 1.4 (candidate_paths/find_data_file);
# this pack supplies only its own legacy fallback path.
_HERE = os.path.dirname(os.path.abspath(__file__))
GOAL_DIR = os.path.dirname(_HERE)
FILES_DIR = os.path.join(GOAL_DIR, "files")

# Platform/shared modules shipped beside this file:
# registry_loader (registry load/validate/threshold evaluation)
# and platform_core (ChannelEdges/judge/put_result) since
# stage 1.4, twowire_structure (two-wire structure layer)
# since stage 1.5. Importing them never reads the registry
# file (lazy, see below).
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import i2c_extractors  # noqa: E402
import i2c_synth  # noqa: E402
import platform_core  # noqa: E402
import registry_loader  # noqa: E402
import twowire_structure  # noqa: E402

# Platform-core names re-exported for existing consumers; the
# implementations live in platform_core (stage 1.4).
ChannelEdges = platform_core.ChannelEdges
plateau = platform_core.plateau
judge = platform_core.judge
margin_pass = platform_core.margin_pass
# Structure-layer name re-exported likewise (stage 1.5); the
# implementation lives in twowire_structure.
classify_scl_rises = twowire_structure.classify_scl_rises
# Synthetic generator re-exported likewise (stage 1.7); the
# implementation lives in the pack module i2c_synth.
synth_waveform = i2c_synth.synth_waveform


def data_file_candidates(name):
    """Candidate paths for a shipped data file, in order."""
    return registry_loader.candidate_paths(_HERE, name, extra=[
        os.path.expanduser(
            "~/workspace/goals/i2c-automated-measurement-on-"
            "tektronix-mso46b/files/" + name)])


def find_data_file(name):
    """First existing candidate for `name`; if none exists, the
    first candidate (so the caller's error can list them all)."""
    return registry_loader.find_data_file(
        data_file_candidates(name))


REGISTRY_PATH = find_data_file("i2c_profile_v2.json")
# Dev-VM self-test capture only (not shipped); phase1 main() tells
# the user to pass --csv when it is absent.
REAL_CSV = os.path.join(FILES_DIR, "example_waveforms", "i2c_ALL.csv")

# ------------------------------------------------------- registry access
# Item order / modes / anchors / grouping are registry knowledge
# (stage 1.2), derived lazily and cached on first use. Lazy is
# load-bearing: importing this module (or html_report/gui_model)
# must NOT require the registry file, so a broken install still
# reaches finish_live_run's waveform-first save and only then
# fails with the searched-paths error (v14 rule, run-report §25).
# The lazy cache itself moved to registry_loader.RegistryHandle
# at stage 1.4; load_profile() below always re-reads +
# re-validates the file, exactly as before.
_REGISTRY_HANDLE = registry_loader.RegistryHandle(
    REGISTRY_PATH,
    searched=data_file_candidates(
        os.path.basename(REGISTRY_PATH)))


def registry():
    """Validated product registry dict (cached after first load)."""
    return _REGISTRY_HANDLE.registry()


def item_order():
    """Item ids in registry order (the Table 11 result order)."""
    return registry_loader.item_order(registry())


def declared_modes():
    """Declared mode ids incl. shown-but-not-runnable (Hs)."""
    return registry_loader.declared_modes(registry())


def runnable_modes():
    """Runnable mode ids (Sm/Fm/Fm+)."""
    return registry_loader.runnable_modes(registry())


def registry_item(item_id):
    """Registry entry for one item id, or None."""
    return registry_loader.registry_item(registry(), item_id)


def decode_declaration():
    """Registry decode column/filter declaration (stage 1.3),
    handed to the platform decode engine by its callers."""
    return registry_loader.decode_declaration(registry())


def __getattr__(name):
    # TABLE11_ORDER kept as a public name for existing consumers,
    # but derived from the registry on first access (PEP 562),
    # never a second hand-maintained copy of the order.
    if name == "TABLE11_ORDER":
        value = item_order()
        globals()[name] = value
        return value
    raise AttributeError("module %r has no attribute %r"
                         % (__name__, name))


RESULT_COLUMNS = ["Item", "Parameter", "Mode", "Min", "Max",
                  "Measurement value", "Margin", "Unit", "Pass/Fail",
                  "Screenshot"]


# ---------------------------------------------------------------- profile
def load_profile(path, vdd, mode):
    """Load measurement items for `mode`/`vdd` from the registry.

    Returns items, a dict item -> {unit, parameter, min, max} in
    registry (Table 11) order, min/max evaluated for `mode`/`vdd`.

    `path` must be a schema v2 registry JSON (REGISTRY_PATH),
    loaded and validated by registry_loader on every call. The
    legacy profile YAML + template CSV path retired at stage
    1.2; a non-JSON path is an error, never a silent fallback.
    (Implementation: registry_loader.load_items_from_path,
    stage 1.4; this wrapper supplies the searched paths.)
    """
    return registry_loader.load_items_from_path(
        path, vdd, mode,
        searched=data_file_candidates(os.path.basename(path)))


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
    measurable instance (Maintainer 2026-12-14, Verifier HTML suggestion —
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
# ChannelEdges / plateau / judge moved to platform_core at
# stage 1.4 (thresholds caller-supplied as evaluated volts;
# see registry_loader.evaluate_thresholds). The names are
# re-exported at the top of this module for existing
# consumers; measure() below is the pack-side wiring.

# ---------------------------------------------------------------- protocol
# classify_scl_rises / event walk / bit counting + fragment
# marking moved to twowire_structure at stage 1.5 (two-wire
# structure layer, shared by the SCL/SDA bus family). The name
# is re-exported at the top of this module for existing
# consumers; measure() below consumes classify_structure().

# ---------------------------------------------------------------- engine
# measure() wiring; 13-item extraction lives in the protocol
# pack module i2c_extractors (stage 1.6).
def measure(t, scl_v, sda_v, vdd, items, reg=None):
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
    (Maintainer 2026-12-10 15:04): generic margin rule, margin = max - value.
    The full-pool slowest instance is kept in worst_full_pool as
    stretching evidence only and does not take part in the judgment.
    tVD;ACK exception (Maintainer 2026-12-11 11:23): value/median/n come
    from the ACK-only report pool; NACK instances are excluded (a NACK
    slot has no acknowledgement signal to measure). The full 9th-clock
    pool is kept in instance_detail with ack labels and exclusion
    flags, plus n_full_pool / excluded_count / excluded_instances /
    exclusion_reason. If no ACK instance exists the result is n/a with
    a status_reason — never a forced value.
    Handover rule, tVD;DAT and tVD;ACK (F-1, Verifier 2026-12-11;
    footnotes [10][11] "whichever is worse"): the value of an
    instance is the WORST valid point among ALL SDA transitions in
    its window (falling @30% / rising @70%, latest wins), not the
    first transition — a handover window holds the release transient
    first and the real signal second. Instances record n_edges /
    dirs / first_value for audit. tHD;DAT still takes the first
    transition (hold time ends at the first deviation).
    Bit phase / fragment policy (F-1, Verifier Stage 2 2026-12-11;
    Maintainer 2026-12-11 17:34): bit_count resets at START (incl. Sr)
    AND STOP — resetting only at Sr let a mid-transaction capture
    start carry a wrong ACK phase across STOP->START into the next
    transaction (172756: is_ack flags off by 2 bits, decode garbled,
    DAT/ACK pools swapped one instance). Bits before the first
    START are FRAGMENT bits: their byte phase is unknown, so their
    tVD instances are excluded from BOTH tVD;DAT and tVD;ACK report
    pools (Maintainer ruled tVD;ACK 2026-12-11; tVD;DAT exclusion
    CONFIRMED by Maintainer 2026-12-14 10:42 — a fragment "data" slot
    may really be an ACK slot, so the DAT/ACK classification
    itself is unreliable there). Excluded fragment instances stay
    in instance_detail with flags + counts, mirroring the
    NACK/stretching precedents. Phase-independent items
    (tHD;DAT, tSU;DAT, tr/tf, ...) keep fragment instances.
    decode_bytes skips fragment bits. No START at all in the
    capture (Maintainer 2026-12-14 10:42): tVD;DAT and tVD;ACK are
    not computed (n/a, never a forced value) and status_reason
    carries the user prompt to increase the horizontal scale /
    capture window for a more complete waveform, mirroring the
    tBUF n/a pattern. Same prompt when a START exists but the
    tVD pool is empty after fragment exclusion (e.g. START at
    the very end of the capture).
    Final judgment (Maintainer 2026-12-10 10:50): the value is the worst
    single instance (smallest margin, across SDA and SCL) in THIS
    capture; no median judgment, no cross-capture statistics.
    Anchors follow Figure 38 (0.3/0.7*VDD, per item); event
    classification (START/STOP/Sr, bit counting, decode) keeps mid.
    """
    # Thresholds are registry-declared and evaluated by the
    # platform loader (stage 1.4): ratio mode keeps the
    # 0.3*vdd / 0.7*vdd operation order bit-for-bit, per-signal
    # overrides apply per line. ChannelEdges itself is the
    # platform hysteresis detector (platform_core).
    if reg is None:
        reg = registry()
    scl_thresholds = registry_loader.evaluate_thresholds(
        reg, vdd, "SCL")
    sda_thresholds = registry_loader.evaluate_thresholds(
        reg, vdd, "SDA")
    scl = ChannelEdges(t, scl_v, scl_thresholds)
    sda = ChannelEdges(t, sda_v, sda_thresholds)
    res = {}
    worst_cases = {}

    def put(name, instances, lo_lim=None, hi_lim=None,
            per_line=None):
        """Pack-side wiring for platform_core.put_result: the
        worst-single-instance judgment is platform code; the
        n/a prompt is this pack's registry-declared copy
        (na_policy.prompt — tBUF's STOP->START prompt, the
        generic no-instance reason otherwise; tVD per-na_code
        prompts are rendered from the registry templates by
        the pack extractor and merged as audit fields).
        For fSCL, margin = max - value (min 0 is no lower
        limit), so smallest margin = FASTEST frequency in the
        pool (Maintainer 2026-12-10 15:04)."""
        return platform_core.put_result(
            res, worst_cases, name, instances, lo_lim, hi_lim,
            per_line=per_line,
            na_reason=registry_loader.na_prompt(reg, name))

    def put_extracted(name, extraction):
        """Record one pack extraction (stage 1.6): platform
        judgment on the report pool, then the pack's audit
        fields merged in declared order."""
        rec = put(name, extraction["instances"],
                  extraction["judge_min"],
                  extraction["judge_max"],
                  per_line=extraction.get("per_line"))
        for key, value in extraction.get("audit", {}).items():
            rec[key] = value
        return rec

    # ---- two-wire structure layer (stage 1.5) ----
    # Event classification only (START/Sr/STOP walk, SCL rise
    # classification, bit counting + fragment marking, all on
    # mid crossings); timing anchors below use 0.3/0.7*VDD.
    # Implementation: twowire_structure.classify_structure,
    # shared by the SCL/SDA bus family.
    _struct = twowire_structure.classify_structure(scl, sda)
    # Protocol-pack extraction context (stage 1.6): reg, items,
    # detectors, structure output and evaluated threshold volts
    # are passed explicitly; extractors read no globals.
    ctx = i2c_extractors.ExtractionContext(
        reg=reg, items=items, scl=scl, sda=sda, struct=_struct,
        scl_thresholds=scl_thresholds,
        sda_thresholds=sda_thresholds)
    starts = _struct["starts"]
    stops = _struct["stops"]
    sr_times = _struct["sr_times"]
    rise_class = _struct["rise_class"]

    # ---- 13-item extraction: I2C protocol pack (stage 1.6) ----
    # One extractor per item in i2c_extractors, executing the
    # registry-declared pool policy; EXTRACTION_ORDER is the
    # historical put order, so result/worst-case insertion
    # order is unchanged. Platform judgment (put_result) and
    # the registry n/a fallback prompt stay in this wiring.
    for _item_id in i2c_extractors.EXTRACTION_ORDER:
        put_extracted(
            _item_id,
            i2c_extractors.extract_instances(_item_id, ctx))

    decoded_bits = _struct["decoded_bits"]
    fragment_bits = _struct["fragment_bits"]
    footnote2_violations = ctx.footnote2_violations

    # ---- VnL / VnH: REMOVED 2026-12-10 (Maintainer). No level-derived
    # items in Phase 1 (13 items). Do not compute, report or plot them.

    detail = {
        "starts_us": [x * 1e6 for x in starts],
        "stops_us": [x * 1e6 for x in stops],
        "sr_us": [x * 1e6 for x in sr_times],
        # protocol structure layer: classified SCL rising edges
        # (Verifier fscl-stop §5, §7)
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
        for item in item_order():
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
                            "µs" if it["unit"] == "us"
                            else it["unit"], "n/a", shot])
            else:
                w.writerow([item, it["parameter"], mode,
                            fmt_limit(it["min"], it["unit"]),
                            fmt_limit(it["max"], it["unit"]),
                            fmt_value(val, it["unit"]),
                            fmt_value(r["margin"], it["unit"]),
                            "µs" if it["unit"] == "us"
                            else it["unit"],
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
# synth_waveform moved to the protocol-pack module i2c_synth at
# stage 1.7 (known-parameter transaction generator, engine
# self-test only); re-exported at the top of this module.

# ---------------------------------------------------------------- plotting
# Registry-driven since stage 1.7: lane order/labels/default
# channels from reg["signals"] (lane_order -- SDA top, SCL
# below, UM10204 Figure 38 order, Maintainer 2026-12-15; the decode
# band below the lanes is GUI/HTML presentation, these PNGs
# are the two lanes), threshold volts and VIH/VIL label text
# from reg["thresholds"] via
# registry_loader.evaluate_thresholds (per-signal overrides
# apply per lane), item units
# and the per-line (group) item set from reg["items"].
# Presentation constants with no registry declaration -- lane
# colours by position -- stay here unchanged. Voltage-axis
# limits are data-driven (v31, Maintainer 2026-12-23: an MSO24 SDA
# trace running -0.45..5.7 V was clipped by the old fixed
# -0.5..5.6 V axis); annotation heights derive from the axis
# limits. Every plot_* takes
# an optional reg (default: the product registry, cached);
# passing a modified registry is how the guard tests prove
# the rendering is declaration-driven, not hard-coded.
_LANE_COLORS = ("#0097a7", "#c8a400")


def _threshold_text(reg, role, side, volts):
    """VIH/VIL annotation text from the threshold declaration:
    'VIH = 0.7×VDD = 3.50 V' in ratio mode (label base before
    any '(min)'/'(max)' qualifier, declared fraction), plain
    volts in absolute mode. Cell selection mirrors
    evaluate_thresholds (per-signal override wins)."""
    thr = reg["thresholds"]
    cell = thr[side]
    override = (thr.get("per_signal_overrides") or {}).get(
        role) or {}
    if side in override:
        cell = {**cell, **override[side]}
    label = str(cell.get("label") or side).split("(")[0]
    if thr.get("mode") == "ratio":
        return "%s = %g×VDD = %.2f V" % (
            label, cell["fraction_of_vdd"], volts)
    return "%s = %.2f V" % (label, volts)


def _lane_config(reg, vdd):
    """Plot lanes in registry lane_order: [{role, label,
    channel, color, lo, hi, lo_text, hi_text}]."""
    lanes = []
    for pos, sig in enumerate(sorted(
            reg["signals"], key=lambda s: s["lane_order"])):
        lo, hi, _mid = registry_loader.evaluate_thresholds(
            reg, vdd, sig["role"])
        lanes.append({
            "role": sig["role"],
            "label": sig["lane_label"],
            "channel": sig["default_channel"],
            "color": _LANE_COLORS[pos % len(_LANE_COLORS)],
            "lo": lo, "hi": hi,
            "lo_text": _threshold_text(reg, sig["role"],
                                       "low", lo),
            "hi_text": _threshold_text(reg, sig["role"],
                                       "high", hi),
        })
    return lanes


def _per_line_items(reg):
    """Item ids declared with per-line children (group) --
    historically tr/tf; the overview annotates only these and
    their worst zoom uses the fixed edge window."""
    return {it["id"] for it in reg["items"] if it.get("group")}


def _item_unit(reg, item):
    entry = registry_loader.registry_item(reg, item)
    return entry["unit"] if entry else "us"


def voltage_axis_limits(vmin, vmax, vdd=None, thresholds=()):
    """Voltage-axis limits for one lane, from the actual data
    (v31, Maintainer 2026-12-23): cover the data's full range, the
    VIL/VIH threshold lines, ground and VDD, plus a margin of
    10% of the covered span (at least 0.3 V) on each side.
    Never a fixed range -- the old -0.5..5.6 V axis clipped a
    real MSO24 SDA trace that ran -0.45..5.7 V (over screen in
    the HTML report). Display only; measurement values are
    untouched. A normal 0..5 V lane still lands near the old
    familiar -0.5..5.5 V."""
    lo = min([float(vmin), 0.0]
             + [float(t) for t in thresholds])
    hi = max([float(vmax)]
             + [float(t) for t in thresholds]
             + ([float(vdd)] if vdd else []))
    margin = max(0.10 * (hi - lo), 0.3)
    return lo - margin, hi + margin


def _fig38_axes(plt, title, lanes, data_by_role=None, vdd=None):
    """Stacked lanes in UM10204 Figure 38 order (Maintainer
    2026-12-15): registry lane_order top to bottom (SDA, then
    SCL), shared time axis. Returns (fig, axes) with axes in
    lane order. Used by every waveform PNG (overview, zoom,
    worst-instance zoom) so GUI preview, HTML report figures
    and exported PNGs all align with the spec figure.

    Each lane's voltage axis follows its own data
    (voltage_axis_limits over data_by_role[role], falling back
    to thresholds/VDD alone when no data is passed); the
    resulting limits are stored as lane["ylim"] so callers can
    place annotations relative to the axis, never at fixed
    volts."""
    fig, axes = plt.subplots(
        len(lanes), 1, sharex=True, figsize=(13, 6.5))
    if len(lanes) == 1:
        axes = (axes,)
    axes[0].set_title(title)
    for ax, lane in zip(axes, lanes):
        ax.set_ylabel("%s (V)" % lane["label"])
        data = (data_by_role or {}).get(lane["role"])
        if data is not None and len(data):
            vmin, vmax = float(np.min(data)), float(np.max(data))
        else:
            vmin, vmax = lane["lo"], lane["hi"]
        lane["ylim"] = voltage_axis_limits(
            vmin, vmax, vdd=vdd,
            thresholds=(lane["lo"], lane["hi"]))
        ax.set_ylim(*lane["ylim"])
        ax.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (µs)")
    return fig, axes


def _fig38_traces(axes, lanes, tus, data_by_role, lw):
    for ax, lane in zip(axes, lanes):
        ax.plot(tus, data_by_role[lane["role"]],
                color=lane["color"], lw=lw,
                label="CH%d %s" % (lane["channel"],
                                   lane["label"]))
        ax.axhline(lane["hi"], color="gray", ls="--", lw=0.8)
        ax.axhline(lane["lo"], color="gray", ls="--", lw=0.8)
        ax.legend(loc="lower right", fontsize=9)


def plot_waveform(t, scl, sda, vdd, results, detail, out_path, title,
                  t_range=None, annotate=True, reg=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if reg is None:
        reg = registry()
    lanes = _lane_config(reg, vdd)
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
    # Axis limits from the FULL data, not the decimated plot
    # arrays: a stride could skip the very peak that must not
    # clip (v31).
    fig, axes = _fig38_axes(plt, title + decim_note, lanes,
                            data_by_role={"SCL": scl, "SDA": sda},
                            vdd=vdd)
    ax = axes[0]  # annotations span both lanes via the loop below
    _fig38_traces(axes, lanes, plot_t,
                  {"SCL": plot_scl, "SDA": plot_sda}, lw=1.0)
    for lane_ax, lane in zip(axes, lanes):
        # v37.9: white chip behind threshold labels so the
        # legend / worst-case annotation cannot overprint.
        _chip = dict(boxstyle="round,pad=0.2", fc="white",
                     ec="none", alpha=0.75)
        lane_ax.text(plot_t[-1], lane["hi"] + 0.08,
                     lane["hi_text"], bbox=_chip,
                     ha="right", va="bottom", fontsize=8, color="gray")
        lane_ax.text(plot_t[-1], lane["lo"] + 0.08,
                     lane["lo_text"], bbox=_chip,
                     ha="right", va="bottom", fontsize=8, color="gray")
    if t_range:
        axes[0].set_xlim(*t_range)
    if annotate:
        # vertical cursors: START / Sr / STOP (Figure 38 S / Sr / P)
        for x, lab in ((detail["starts_us"], "S / Sr"),
                       (detail["stops_us"], "P")):
            for xx in x:
                if t_range and not (t_range[0] <= xx <= t_range[1]):
                    continue
                for lane_ax in axes:
                    lane_ax.axvline(
                        xx, color="red" if lab == "P" else "green",
                        ls=":", lw=1.0, alpha=0.7)
        # worst-case instances (worst single instance rule): magenta
        # markers + label box, dual-line items only (per-item zooms
        # cover the other items)
        per_line = _per_line_items(reg)
        wc_lines = []
        for name, wc in detail.get("worst_cases", {}).items():
            if name not in per_line:
                continue
            tx = wc.get("time_us")
            if tx is None:
                continue
            if t_range and not (t_range[0] <= tx <= t_range[1]):
                continue
            for lane_ax in axes:
                lane_ax.axvline(tx, color="magenta", ls="--",
                                lw=1.2, alpha=0.9)
            unit = _item_unit(reg, name)
            wc_lines.append(
                "%s worst %s: %.1f %s (margin %+.1f %s; median %.1f %s) "
                "@ %.3f µs"
                % (name, wc["line"], wc["value"],
                   "µs" if unit == "us" else unit, wc["margin"],
                   "µs" if unit == "us" else unit,
                   wc["median"],
                   "µs" if unit == "us" else unit, tx))
        if wc_lines:
            ax.text(0.01, 0.97,
                    "Worst case (single instance):\n" + "\n".join(wc_lines),
                    transform=ax.transAxes, ha="left", va="top", fontsize=8,
                    color="magenta",
                    bbox=dict(boxstyle="round,pad=0.3", fc="white",
                              ec="magenta", alpha=0.85))
        # first tLOW / tHIGH span on SCL (annotate the first full cycle)
        ax.annotate("", xy=(0, 0), xytext=(0, 0))  # no-op, keeps import used
    fig.subplots_adjust(left=0.07, right=0.99, top=0.92, bottom=0.10, hspace=0.45)  # v37.17: tight_layout dominated HTML export
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_zoom(t, scl, sda, vdd, detail, out_path, title, reg=None):
    """Zoom on the first START + first byte, with Figure 38 style labels."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if reg is None:
        reg = registry()
    lanes = _lane_config(reg, vdd)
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
    fig, axes = _fig38_axes(plt, title, lanes,
                            data_by_role={"SCL": scl, "SDA": sda},
                            vdd=vdd)
    ax = axes[0]
    _fig38_traces(axes, lanes, tus, {"SCL": scl, "SDA": sda},
                  lw=1.2)
    axes[0].set_xlim(x0, x1)
    # S/P flags just inside the top of the data-driven axis
    # (v31; was a fixed 5.25 V).
    y_lo, y_hi = lanes[0]["ylim"]
    y_flag = y_hi - 0.03 * (y_hi - y_lo)
    for xx in starts:
        if x0 <= xx <= x1:
            for lane_ax in axes:
                lane_ax.axvline(xx, color="green", ls=":", lw=1.2)
            ax.text(xx, y_flag, "S", color="green", fontsize=11,
                    ha="center", va="top", fontweight="bold")
    for xx in detail["stops_us"]:
        if x0 <= xx <= x1:
            for lane_ax in axes:
                lane_ax.axvline(xx, color="red", ls=":", lw=1.2)
            ax.text(xx, y_flag, "P", color="red", fontsize=11,
                    ha="center", va="top", fontweight="bold")
    fig.subplots_adjust(left=0.07, right=0.99, top=0.92, bottom=0.10, hspace=0.45)  # v37.17: tight_layout dominated HTML export
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_worst_zoom(t, scl, sda, vdd, item, wc, res_item, out_path, title,
                    reg=None):
    """Zoom-in on one item's worst single instance (Figure 38 style).

    Vertical dotted cursors at the two Figure 38 anchor times, a
    double-headed dimension arrow between them labelled with the
    worst instance value, and a text box with worst value, median
    (reference only), margin and limits. Per-line edge items
    (registry group; historically tr/tf): window +-0.6 us around
    the worst edge. Other items: window covering the instance
    interval plus padding.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if reg is None:
        reg = registry()
    lanes = _lane_config(reg, vdd)
    tus = t * 1e6
    tx = wc["time_us"]
    if tx is None:
        return
    t0, t1 = wc.get("t_lo_us"), wc.get("t_hi_us")
    if item in _per_line_items(reg):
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
    unit = _item_unit(reg, item)
    fig, axes = _fig38_axes(plt, title, lanes,
                            data_by_role={"SCL": scl, "SDA": sda},
                            vdd=vdd)
    ax = axes[0]
    _fig38_traces(axes, lanes, tus, {"SCL": scl, "SDA": sda},
                  lw=1.2)
    axes[0].set_xlim(x0, x1)
    # Annotation heights relative to the data-driven axis
    # (v31; were fixed 5.35/5.15 V, clipped with the trace
    # when SDA ran to 5.7 V).
    y_lo, y_hi = lanes[0]["ylim"]
    y_span = y_hi - y_lo
    # worst-case instance cursor (magenta) + its Figure 38 anchors
    for lane_ax in axes:
        lane_ax.axvline(tx, color="magenta", ls="--", lw=1.5)
    ax.text(tx, y_hi - 0.02 * y_span,
            "worst %s (%s)" % (item, wc["line"]), color="magenta",
            fontsize=10, ha="center", va="top", fontweight="bold")
    anchors = [a for a in (t0, t1)
               if a is not None and x0 <= a <= x1]
    for a in anchors:
        for lane_ax in axes:
            lane_ax.axvline(a, color="magenta", ls=":", lw=1.2)
    if len(anchors) == 2 and anchors[1] > anchors[0]:
        # Figure 38 style dimension arrow between the two anchors
        y_arrow = y_hi - 0.10 * y_span
        ax.annotate("", xy=(anchors[1], y_arrow),
                    xytext=(anchors[0], y_arrow),
                    arrowprops=dict(arrowstyle="<->", color="magenta",
                                    lw=1.5))
        ax.text((anchors[0] + anchors[1]) / 2.0,
                y_arrow - 0.05 * y_span,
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
            "%s worst instance: %s %s (line %s) @ %.3f µs\n"
            "median (reference only): %s %s; margin %s %s\n%s"
            % (item, fmt_value(wc["value"], unit), unit, wc["line"], tx,
               fmt_value(med, unit) if med is not None else "-",
               unit, fmt_value(wc["margin"], unit), unit, lim_txt),
            transform=ax.transAxes, ha="left", va="bottom", fontsize=9,
            color="magenta",
            bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="magenta",
                      alpha=0.9))
    fig.subplots_adjust(left=0.07, right=0.99, top=0.92, bottom=0.10, hspace=0.45)  # v37.17: tight_layout dominated HTML export
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def plot_item_zooms(t, scl, sda, vdd, name, res, det, outdir, label,
                    reg=None):
    """Per-item worst-instance zoom-in views for every measured item."""
    if reg is None:
        reg = registry()
    for item in registry_loader.item_order(reg):
        wc = det.get("worst_cases", {}).get(item)
        if wc is None:
            continue
        plot_worst_zoom(t, scl, sda, vdd, item, wc, res[item],
                        os.path.join(outdir, "%s_zoom_%s.png" % (name, item)),
                        "%s — worst-case %s zoom-in (%s)"
                        % (label, item, wc["line"]), reg=reg)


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
    try:
        _mode_choices = runnable_modes()
    except Exception:
        _mode_choices = None  # load_profile reports searched paths
    ap.add_argument("--mode", default="Fm", choices=_mode_choices)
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
    items = load_profile(REGISTRY_PATH, vdd, mode)
    print("registry: %s, VDD=%.3g V, mode=%s, items=%d"
          % (REGISTRY_PATH, vdd, mode, len(items)))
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
    print("real capture: %s, n=%d, dt=%.1f ns, range %.1f..%.1f µs, "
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
        print("worst %s: line=%s value=%s margin=%s @ %.3f µs"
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
    # (worst single instance rule, Maintainer 2026-12-10)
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
