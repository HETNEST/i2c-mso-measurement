#!/usr/bin/env python3
"""Custom spec profiles + re-judgment (v28, Maintainer 2026-12-23).

Presentation/judgment layer only: the measurement core (phase1)
is untouched. A measurement always runs against the original
UM10204 registry exactly as before; the ACTIVE spec (original or
a custom copy) is then applied by re-judging the already
extracted instance pools with that spec's limits. Instance
values, pool policies (fSCL stretch exclusion, tVD ACK-only /
fragment exclusion, ...) and anchors never change -- only
worst-instance selection, margin and Pass/Fail are recomputed,
with the engine's own rule (smallest margin via p1.judge,
tie-break smaller value; margin formula unchanged).

Why re-judge instead of measuring with the custom registry:
phase1 extractors hard-code the fSCL judge_min=None degenerate
bound, so a custom fSCL Min would be silently ignored by a
custom-registry measurement. Re-judging here applies every
edited limit uniformly, keeps the golden path bit-identical
under the original spec, and makes "edit limits on the results
page, verdict updates on the existing capture" the same code
path as "switch spec, re-judge".

Spec storage: one JSON file per custom profile in
phase2/spec_profiles/, each a FULL schema v2 registry copy
(same structure as phase1/i2c_profile_v2.json) plus a
"custom_profile" metadata block {name, based_on, created}.
The original UM10204 profile is read-only and never written;
editing requires copying it to a custom profile first.
VIL/VIH threshold fractions (0.3/0.7 x VDD) are NOT editable:
a stored profile whose thresholds differ from the original is
rejected on load.

Editable limits are the JUDGE limits for the current mode
(judge_limits cell when declared -- fSCL -- else the limits
cell). Blank = no limit on that side, same semantics as the
engine. tf Min in Fm/Fm+ is the formula 20*(VDD/5.5): the GUI
shows the evaluated formula value and an override replaces it
with a plain number (marked modified); restoring the exact
original judge limits restores the original cells verbatim
(formula / fSCL degenerate Min 0 display included).

Export/import of profile files is deliberately NOT in v28
(Maintainer ruling: evaluate first). The files are already plain
schema v2 JSON in a known folder, so a later export/import is
a file-dialog + validation wrapper around load/save here.
"""
import copy
import csv
import json
import math
import os
import re
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE1 = os.path.join(os.path.dirname(_HERE), "phase1")
for _p in (_HERE, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import i2c_phase1 as p1  # noqa: E402
import registry_loader  # noqa: E402
import smbus_stretch  # noqa: E402
from i18n import t, translate_text  # noqa: E402

ORIGINAL_ID = "um10204"
ORIGINAL_LABEL = "UM10204 原版"
DEFAULT_PROFILE_DIR = os.path.join(_HERE, "spec_profiles")


def is_original_label(label):
    """True for the original spec's label in either language
    (or its id) -- GUI combobox values follow the language."""
    return label in (ORIGINAL_ID, ORIGINAL_LABEL,
                     translate_text(ORIGINAL_LABEL, lang="en"))
# zh identity mark; display via t("fmt.modified_mark") (v34).
MODIFIED_MARK = "＊"


# ------------------------------------------------------------------ limits
def original_registry():
    """Deep copy of the shipped UM10204 registry (read-only
    source; callers may mutate the copy)."""
    return copy.deepcopy(p1.registry())


def _entry(reg, item):
    entry = registry_loader.registry_item(reg, item)
    if entry is None:
        raise ValueError("unknown item %r" % (item,))
    return entry


def judge_limits(reg, item, mode, vdd):
    """(min, max) actually judged for item/mode at vdd:
    judge_limits cell when declared (fSCL Min is null -- the
    Table 11 Min 0 is a degenerate display bound), else the
    limits cell. Formula cells evaluate at vdd."""
    entry = _entry(reg, item)
    cell = (entry.get("judge_limits") or entry["limits"])[mode]
    return (registry_loader.evaluate_limit(cell["min"], vdd),
            registry_loader.evaluate_limit(cell["max"], vdd))


def display_limits(reg, item, mode, vdd):
    """(min, max) shown in the result table Min/Max columns
    (the limits cell; fSCL Min shows the Table 11 0)."""
    cell = _entry(reg, item)["limits"][mode]
    return (registry_loader.evaluate_limit(cell["min"], vdd),
            registry_loader.evaluate_limit(cell["max"], vdd))


def limit_formula(reg, item, mode, side):
    """Formula text of a limits cell side, or None (tf Min:
    '20*(VDD/5.5)'). Lets the GUI show 'formula value, may
    override' instead of a bare number."""
    cell = _entry(reg, item)["limits"][mode][side]
    if isinstance(cell, dict):
        return cell.get("formula")
    return None


def modified_map(reg, mode, vdd, orig=None):
    """{item: {min_modified, max_modified, orig_min, orig_max,
    min, max}} -- judge limits vs the original UM10204 judge
    limits at the same mode/vdd. Only items with a modified
    side are included. Exact comparison: an override typed as
    the rounded display value (tf 18.18 vs formula 18.1818...)
    IS a modification and is marked as one."""
    orig = orig if orig is not None else p1.registry()
    out = {}
    for item in registry_loader.item_order(orig):
        lo, hi = judge_limits(reg, item, mode, vdd)
        olo, ohi = judge_limits(orig, item, mode, vdd)
        if lo != olo or hi != ohi:
            out[item] = {"min_modified": lo != olo,
                         "max_modified": hi != ohi,
                         "orig_min": olo, "orig_max": ohi,
                         "min": lo, "max": hi}
    return out


def parse_limit_text(text, item, side_label, unit):
    """GUI entry text -> float or None (blank = no limit).
    Rejects non-numbers and non-finite values with a
    user-facing message; never silently coerces."""
    s = ("" if text is None else str(text)).strip()
    if not s or s in ("—", "-"):
        return None
    try:
        value = float(s)
    except ValueError:
        raise ValueError(
            t('spec_profiles.s_s_must_be_a_number_or')
            % (item, side_label, s))
    if not math.isfinite(value):
        raise ValueError(
            t('spec_profiles.s_s_must_be_a_finite_number')
            % (item, side_label, s))
    return value


def validate_limit_pair(item, lo, hi, unit):
    """Min <= Max when both sides are set (blank side = no
    limit, always valid). Raises ValueError, user-facing."""
    if lo is not None and hi is not None and lo > hi:
        raise ValueError(
            t('spec_profiles.s_min_s_s_must_not_exceed')
            % (item, p1.fmt_limit(lo, unit), unit,
               p1.fmt_limit(hi, unit), unit))


def apply_limit_edit(reg, item, mode, lo, hi, vdd):
    """New registry (deep copy) with item/mode judge limits set
    to (lo, hi); the input registry is not mutated.

    Restoring the exact original judge limits restores the
    original limits/judge_limits cells verbatim, so the tf
    formula and the fSCL degenerate Min 0 display come back
    and the modified mark clears. Any other value is written
    as plain numbers/null to BOTH the limits cell (display)
    and judge_limits (judgment), so table, CSV and verdict can
    never disagree about an edited limit. Other modes keep
    their copied values -- editing is per current mode."""
    unit = _entry(reg, item)["unit"]
    validate_limit_pair(item, lo, hi, unit)
    orig = p1.registry()
    olo, ohi = judge_limits(orig, item, mode, vdd)
    new = copy.deepcopy(reg)
    entry = _entry(new, item)
    orig_entry = _entry(orig, item)
    if lo == olo and hi == ohi:
        entry["limits"][mode] = copy.deepcopy(
            orig_entry["limits"][mode])
        if "judge_limits" in orig_entry:
            entry.setdefault("judge_limits", {})[mode] = \
                copy.deepcopy(orig_entry["judge_limits"][mode])
        elif "judge_limits" in entry:
            # Judge limits were only introduced by an edit;
            # back to original means the declaration goes away
            # (limits cell alone judges, as shipped).
            del entry["judge_limits"]
        return new
    entry["limits"][mode] = {"min": lo, "max": hi}
    judge = entry.get("judge_limits")
    if judge is None:
        # Materialise judge_limits for every runnable mode from
        # the current cells so the declaration stays complete
        # (validator requires exactly the runnable modes).
        judge = {}
        for m in registry_loader.runnable_modes(new):
            cell = entry["limits"][m]
            judge[m] = {"min": copy.deepcopy(cell["min"]),
                        "max": copy.deepcopy(cell["max"])}
        entry["judge_limits"] = judge
    judge[mode] = {"min": lo, "max": hi}
    return new


def items_for(reg, vdd, mode):
    """Legacy items dict {item: {unit, parameter, min, max}}
    from a (possibly custom) registry -- display limits."""
    return registry_loader.items_from_registry(reg, vdd, mode)


# --------------------------------------------------------------- re-judge
def _report_pool(result):
    """Judged instances of one result record: instance_detail
    minus excluded instances (fSCL suspected-stretch, tVD
    NACK/fragment -- the pool policy already decided these;
    re-judging must not resurrect them). Falls back to the
    single worst value when no detail was recorded."""
    pool = []
    for d in result.get("instance_detail") or []:
        if d.get("value") is None:
            continue
        if d.get("fragment") or d.get("excluded_from_report") \
                or d.get("excluded_from_fscl_report") \
                or d.get("excluded_from_fsmb_report") \
                or d.get("excluded_from_tvddat_report") \
                or d.get("excluded_from_tvdack_report"):
            continue
        pool.append(d)
    if not pool and result.get("value") is not None:
        worst = result.get("worst") or {}
        pool = [{"value": result["value"],
                 "t0_us": worst.get("instance_t_lo_us"),
                 "t1_us": worst.get("instance_t_hi_us"),
                 "line": worst.get("line")}]
    return pool


def _rejudge_stretch(r, item, hi, reg):
    """Re-grade one SMBus stretch/timeout item under a new
    max limit (v37.15).  The generic margin rule must never
    resurrect the pre-v37.15 combined Fail: windows are
    reclassified from their stored dual values / band /
    completeness with the measurement-time attribution
    premise.  Returns (value, margin, tmid, worst_rec) or
    None when the item is NA under the new limit."""
    premise = bool(r.get("attribution_premise"))
    windows = [d for d in (r.get("instance_detail") or [])
               if d.get("value") is not None]
    if not windows or hi is None:
        r["verdict"] = smbus_stretch.NA
        r["pass"] = None
        return None
    for d in windows:
        if item == "tTIMEOUT":
            verdict, reason = smbus_stretch.classify_timeout(
                d["value"], hi,
                complete=not d.get("ongoing"))
            d["attribution"] = (
                smbus_stretch.ATTR_BUS_TIMEOUT
                if verdict == smbus_stretch.TIMEOUT_EVENT
                else smbus_stretch.ATTR_BUS
                if verdict == smbus_stretch.PASS
                else smbus_stretch.ATTR_NA)
            d["reset_expected"] = bool(d["value"] > 35.0)
        else:
            verdict, reason = smbus_stretch.classify_extension(
                d.get("ext_est_ms", d["value"]), hi,
                d.get("band_ms") or 0.0, premise,
                complete=bool(d.get("complete", True)))
            if verdict == smbus_stretch.FAIL and premise:
                d["attribution"] = (
                    smbus_stretch.ATTR_CONTROLLER
                    if item == "tLOW:CEXT"
                    else smbus_stretch.ATTR_TARGET)
            elif verdict == smbus_stretch.NA:
                d["attribution"] = smbus_stretch.ATTR_NA
            else:
                d["attribution"] = (
                    smbus_stretch.ATTR_UNATTRIBUTED)
        d["verdict"] = verdict
        d["verdict_reason"] = reason
    verdict = smbus_stretch.worst_verdict(
        [d["verdict"] for d in windows])
    worst_d = sorted(
        windows,
        key=lambda d: (-smbus_stretch._PRIORITY[d["verdict"]],
                       -float(d["value"]),
                       d.get("t0_us") or 0.0))[0]
    r["verdict"] = verdict
    r["verdict_reason"] = worst_d.get("verdict_reason")
    r["combined_ext_ms"] = worst_d.get("combined_ext_ms")
    r["ext_est_ms"] = worst_d.get("ext_est_ms")
    r["band_ms"] = worst_d.get("band_ms")
    r["window"] = worst_d.get("window")
    r["attribution"] = worst_d.get("attribution")
    if worst_d.get("sr_segments") is not None:
        r["sr_segments"] = worst_d["sr_segments"]
    if item == "tTIMEOUT":
        r["reset_expected"] = bool(
            worst_d.get("reset_expected"))
    r["excluded_count"] = sum(
        1 for d in windows
        if d["verdict"] == smbus_stretch.NA)
    r["excluded_instances"] = [
        d for d in windows
        if d["verdict"] == smbus_stretch.NA]
    if verdict == smbus_stretch.NA:
        r["pass"] = None
        if not r.get("status_reason"):
            r["status_reason"] = registry_loader.na_prompt(
                reg, item)
        return None
    r["status_reason"] = None
    value = float(worst_d["value"])
    margin = float(hi) - value
    r["pass"] = smbus_stretch.pass_flag(verdict)
    r["median"] = value
    t0, t1 = worst_d.get("t0_us"), worst_d.get("t1_us")
    tmid = ((t0 + t1) / 2.0 if t0 is not None and t1 is not None
            else (t0 if t0 is not None else t1))
    worst_rec = {"line": worst_d.get("line"),
                 "instance_time_us": tmid,
                 "instance_value": value,
                 "instance_t_lo_us": t0,
                 "instance_t_hi_us": t1}
    for key in ("txn", "byte", "bit"):
        if worst_d.get(key) is not None:
            worst_rec[key] = worst_d[key]
    return value, margin, tmid, worst_rec



def rejudge(results, detail, reg, mode, vdd, order=None):
    """(new_results, new_detail) judged under reg's limits.

    Copies: the measured results/detail passed in are never
    mutated, so switching back to the original spec (or
    editing again) always starts from the measured record.
    v37.17: shallow per-record copies -- instance_detail dicts
    are shared read-only (only stretch windows, which
    _rejudge_stretch annotates, are copied); deepcopying
    ~190k instance dicts dominated results_render.
    Instance values/n/median/exclusion audit fields are carried
    over unchanged; value/margin/pass/worst/min_lim/max_lim
    and detail['worst_cases'] are recomputed with the engine
    rule. Under the original registry this reproduces the
    measured verdicts value-for-value (golden guard)."""
    new_results = {}
    for _item, _r in results.items():
        _nr = dict(_r)
        if _item in smbus_stretch.STRETCH_ITEMS:
            _nr["instance_detail"] = [
                dict(d) for d in _r.get("instance_detail") or []]
        new_results[_item] = _nr
    new_detail = dict(detail) if detail else {}
    worst_cases = {}
    for item in (order if order is not None
                 else registry_loader.item_order(reg)):
        r = new_results[item]
        lo, hi = judge_limits(reg, item, mode, vdd)
        r["min_lim"], r["max_lim"] = lo, hi
        if item in smbus_stretch.STRETCH_ITEMS and \
                r.get("verdict") in smbus_stretch.VERDICTS:
            graded = _rejudge_stretch(r, item, hi, reg)
            if graded is None:
                r["value"] = None
                r["margin"] = None
                r["pass"] = None
                r["worst"] = None
                r["n"] = 0
                r["median"] = None
                continue
            value, margin, tmid, worst_rec = graded
            r["value"] = value
            r["margin"] = margin
            r["worst"] = worst_rec
            r["n"] = 1
            if tmid is not None:
                worst_cases[item] = {
                    "line": worst_rec.get("line"),
                    "time_us": tmid, "value": value,
                    "median": r.get("median"),
                    "margin": margin,
                    "t_lo_us": worst_rec.get("instance_t_lo_us"),
                    "t_hi_us": worst_rec.get("instance_t_hi_us")}
            continue
        pool = _report_pool(r)
        if not pool:
            r["value"] = None
            r["margin"] = None
            r["pass"] = None
            r["verdict"] = smbus_stretch.NA
            r["worst"] = None
            continue
        import numpy as _np
        _vals = _np.array([float(d["value"]) for d in pool])
        _margins = _np.full(len(pool), _np.inf)
        if lo is not None:
            _margins = _np.minimum(_margins, _vals - lo)
        if hi is not None:
            _margins = _np.minimum(_margins, hi - _vals)
        _order = _np.lexsort((_vals, _margins))
        _wi = int(_order[0])
        margin, value, worst_d = (float(_margins[_wi]),
                                  float(_vals[_wi]), pool[_wi])
        margin = None if margin == float("inf") else float(margin)
        t0, t1 = worst_d.get("t0_us"), worst_d.get("t1_us")
        tmid = ((t0 + t1) / 2.0 if t0 is not None and t1 is not None
                else (t0 if t0 is not None else t1))
        worst_rec = {"line": worst_d.get("line"),
                     "instance_time_us": tmid,
                     "instance_value": value,
                     "instance_t_lo_us": t0,
                     "instance_t_hi_us": t1}
        if worst_d.get("ack") is not None:
            worst_rec["ack"] = worst_d["ack"]
        for key in ("txn", "byte", "bit"):
            if worst_d.get(key) is not None:
                worst_rec[key] = worst_d[key]
        r["value"] = value
        r["margin"] = margin
        r["pass"] = bool(p1.margin_pass(margin, lo, hi))
        r["verdict"] = smbus_stretch.verdict_of(r)
        r["worst"] = worst_rec
        if tmid is not None:
            worst_cases[item] = {
                "line": worst_d.get("line"), "time_us": tmid,
                "value": value, "median": r.get("median"),
                "margin": margin, "t_lo_us": t0, "t_hi_us": t1}
    if new_detail:
        new_detail["worst_cases"] = worst_cases
    return new_results, new_detail


def spec_info(name, is_custom, reg, mode, vdd, orig=None):
    """Report/GUI spec descriptor: name + per-item modified
    map (empty under the original spec)."""
    return {"name": name, "is_custom": bool(is_custom),
            "modified": (modified_map(reg, mode, vdd, orig=orig)
                         if is_custom else {})}


def modified_note(item, mod, unit):
    """One-line modified-limit description, e.g.
    'tLOW Min 已修改（原版 0.600 us → 自訂 1.000 us）'."""
    parts = []
    for side, key, orig_key in (("Min", "min", "orig_min"),
                                ("Max", "max", "orig_max")):
        if mod.get("%s_modified" % key):
            parts.append(
                t('spec_profiles.s_s_modified_original_s_s_custom')
                % (item, side,
                   p1.fmt_limit(mod[orig_key], unit),
                   "µs" if unit == "us" else unit,
                   p1.fmt_limit(mod[key], unit),
                   "µs" if unit == "us" else unit))
    return t('sep.semicolon').join(parts)


# ------------------------------------------------------------------- store
class SpecProfile:
    """One selectable spec: the read-only original, or a custom
    copy backed by a JSON file in the profile directory."""

    def __init__(self, profile_id, name, registry, is_custom,
                 path=None):
        self.id = profile_id
        self.name = name
        self.registry = registry
        self.is_custom = is_custom
        self.path = path

    @property
    def label(self):
        # Custom names are user data (shown as entered); the
        # original label follows the active language (v34).
        return self.name if self.is_custom else translate_text(
            ORIGINAL_LABEL)

    def banner_text(self, mode, vdd):
        """Results-page / report banner line, or None under the
        original spec (no banner change, golden-safe)."""
        if not self.is_custom:
            return None
        mods = modified_map(self.registry, mode, vdd)
        text = t('html_report.custom_spec_s') % self.name
        if mods:
            text += t('spec_profiles.d_limits_modified_marked_s') % (
                len(mods), t('fmt.modified_mark'))
        return text


def _validate_custom_registry(reg, name):
    """A stored custom profile must be a valid schema v2
    registry with the SAME items and the SAME VIL/VIH
    thresholds as the original -- only limits may differ.
    Anything else is rejected loudly, never half-applied."""
    errors = registry_loader.validate_registry(reg)
    if errors:
        raise ValueError(t('spec_profiles.custom_spec_s_has_an_invalid_format')
                         % (name, t('sep.semicolon').join(errors[:5])))
    orig = p1.registry()
    if registry_loader.item_order(reg) != p1.item_order():
        raise ValueError(t('spec_profiles.custom_spec_s_items_differ_from_the')
                         % name)
    if reg.get("thresholds") != orig.get("thresholds"):
        raise ValueError(
            t('spec_profiles.custom_spec_s_has_vil_vih_ratios') % name)


def _slug(name):
    slug = re.sub(r'[\\/:*?"<>|\s]+', "_", name.strip()).strip("._")
    return slug or "custom"


class ProfileStore:
    """Custom profiles on disk: list / create (copy original) /
    save / delete / rename. The original is always available
    and never written -- '還原原版' is switching back to it."""

    def __init__(self, directory=DEFAULT_PROFILE_DIR):
        self.directory = directory

    # -- listing / loading -------------------------------------
    def original(self):
        return SpecProfile(ORIGINAL_ID, ORIGINAL_LABEL,
                           original_registry(), False)

    def _files(self):
        if not os.path.isdir(self.directory):
            return []
        return sorted(f for f in os.listdir(self.directory)
                      if f.lower().endswith(".json"))

    def list_custom(self):
        """[SpecProfile] for every readable custom file.
        Unreadable/invalid files are skipped here (the GUI
        list must not die on one bad file) but load() by name
        raises with the reason."""
        out = []
        for fname in self._files():
            try:
                out.append(self._load_file(
                    os.path.join(self.directory, fname)))
            except (OSError, ValueError):
                continue
        out.sort(key=lambda p: p.name)
        return out

    def list_all(self):
        return [self.original()] + self.list_custom()

    def _load_file(self, path):
        with open(path, encoding="utf-8") as f:
            reg = json.load(f)
        meta = reg.get("custom_profile") or {}
        name = meta.get("name") or os.path.splitext(
            os.path.basename(path))[0]
        _validate_custom_registry(reg, name)
        return SpecProfile(
            os.path.splitext(os.path.basename(path))[0],
            name, reg, True, path=path)

    def load(self, name_or_id):
        """Profile by custom name (or file id); ORIGINAL_ID /
        ORIGINAL_LABEL return the original. Raises ValueError
        when missing or invalid."""
        if name_or_id in (None, "") or is_original_label(name_or_id):
            return self.original()
        for fname in self._files():
            path = os.path.join(self.directory, fname)
            stem = os.path.splitext(fname)[0]
            try:
                profile = self._load_file(path)
            except (OSError, ValueError):
                if stem == name_or_id:
                    raise
                continue
            if profile.name == name_or_id or stem == name_or_id:
                return profile
        raise ValueError(t('spec_profiles.custom_spec_not_found_s') % name_or_id)

    # -- create / save / delete / rename ------------------------
    def _check_name(self, name, exclude_id=None):
        name = (name or "").strip()
        if not name:
            raise ValueError(t('spec_profiles.spec_name_must_not_be_blank'))
        if is_original_label(name):
            raise ValueError(t('spec_profiles.s_is_the_original_spec_name_choose') % name)
        for profile in self.list_custom():
            if profile.name == name and profile.id != exclude_id:
                raise ValueError(t('spec_profiles.a_custom_spec_with_this_name_already') % name)
        return name

    def _path_for(self, name):
        base = _slug(name)
        path = os.path.join(self.directory, base + ".json")
        n = 2
        while os.path.exists(path):
            path = os.path.join(
                self.directory, "%s_%d.json" % (base, n))
            n += 1
        return path

    def create_custom(self, name, from_registry=None):
        """Copy the original (or from_registry) into a new named
        custom profile and save it. The copy starts identical
        to its source -- limits change only via explicit edits."""
        name = self._check_name(name)
        reg = copy.deepcopy(from_registry or original_registry())
        reg["custom_profile"] = {
            "name": name,
            "based_on": "UM10204 Rev. 7.0 Table 11 "
                        "(i2c_profile_v2.json)",
            "created": datetime.now().astimezone().isoformat(
                timespec="seconds"),
        }
        _validate_custom_registry(reg, name)
        profile = SpecProfile(_slug(name), name, reg, True,
                              path=self._path_for(name))
        profile.id = os.path.splitext(
            os.path.basename(profile.path))[0]
        self.save(profile)
        return profile

    def save(self, profile):
        """Persist a custom profile (schema v2 JSON). The
        original can never be saved over."""
        if not profile.is_custom:
            raise ValueError(t('spec_profiles.the_um10204_original_is_read_only_and'))
        _validate_custom_registry(profile.registry, profile.name)
        os.makedirs(self.directory, exist_ok=True)
        if not profile.path:
            profile.path = self._path_for(profile.name)
            profile.id = os.path.splitext(
                os.path.basename(profile.path))[0]
        profile.registry.setdefault("custom_profile", {})[
            "name"] = profile.name
        tmp = profile.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(profile.registry, f, ensure_ascii=False,
                      indent=1)
            f.write("\n")
        os.replace(tmp, profile.path)
        return profile

    def delete(self, name_or_id):
        """Delete a custom profile file. The original cannot be
        deleted. Returns the deleted profile's name."""
        profile = self.load(name_or_id)
        if not profile.is_custom:
            raise ValueError(t('spec_profiles.the_um10204_original_cannot_be_deleted'))
        os.remove(profile.path)
        return profile.name

    def rename(self, name_or_id, new_name):
        profile = self.load(name_or_id)
        if not profile.is_custom:
            raise ValueError(t('spec_profiles.the_um10204_original_cannot_be_renamed'))
        profile.name = self._check_name(
            new_name, exclude_id=profile.id)
        return self.save(profile)


# ------------------------------------------------------------- export CSV
def validate_included(included, order=None):
    """Export item selection -> ordered list of item ids.
    None = all 13 (default). Unknown ids and an empty
    selection are errors (an empty report is never written)."""
    order = list(order) if order is not None else p1.item_order()
    if included is None:
        return list(order)
    chosen = [item for item in order if item in set(included)]
    import signal_quality as _sq
    unknown = [item for item in included
               if item not in order and item not in _sq.ITEMS]
    if unknown:
        raise ValueError(t('html_report.unknown_item_s') % t('sep.list').join(unknown))
    if not chosen:
        raise ValueError(t('html_report.select_at_least_one_item_to_export'))
    return chosen


def write_result_csv(path, results, items, mode, name,
                     included=None, spec=None, order=None,
                     signal_quality=None):
    """Result CSV export (v28): same 10 columns as phase1
    write_result_csv; rows = the included items only (all 13
    by default, Table 11 order). Custom-spec marking rides in
    the Parameter text -- no extra rows/columns, so the
    13-row structure and downstream parsers are preserved:
    every row carries ［自訂規格：名稱］ under a custom spec,
    and a modified limit adds its original value, e.g.
    'LOW period...［自訂規格：客戶A；Min 已修改，原版 0.600 µs］'.
    Included-count / unchecked names are stated in the HTML
    report (the CSV row set itself is the selection)."""
    chosen = validate_included(included, order=order)
    modified = (spec or {}).get("modified") or {}
    is_custom = bool((spec or {}).get("is_custom"))
    # v37.15: SMBus exports append the stretch dual-value
    # columns; the I2C 10-column structure is unchanged.
    is_smbus = any(item in results
                   for item in smbus_stretch.STRETCH_ITEMS)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(p1.RESULT_COLUMNS
                   + (smbus_stretch.CSV_COLUMNS
                      if is_smbus else []))
        for item in chosen:
            r = results[item]
            it = items[item]
            parameter = it["parameter"]
            if is_custom:
                marks = ["自訂規格：%s" % spec["name"]]
                mod = modified.get(item)
                if mod:
                    for side, key, orig_key in (
                            ("Min", "min", "orig_min"),
                            ("Max", "max", "orig_max")):
                        if mod.get("%s_modified" % key):
                            marks.append(
                                "%s 已修改，原版 %s %s"
                                % (side,
                                   p1.fmt_limit(mod[orig_key],
                                                it["unit"]),
                                   ("µs" if it["unit"] == "us" else it["unit"])))
                parameter = "%s［%s］" % (parameter, "；".join(marks))
            shot = ("%s_zoom_%s.png" % (name, item)
                    if r.get("worst") is not None
                    else "%s_waveform.png" % name)
            val = r["value"]
            verdict = smbus_stretch.verdict_text(
                smbus_stretch.verdict_of(r))
            row = [item, parameter, mode,
                   p1.fmt_limit(it["min"], it["unit"]),
                   p1.fmt_limit(it["max"], it["unit"]),
                   p1.fmt_value(val, it["unit"]),
                   p1.fmt_value(r["margin"], it["unit"]),
                   it["unit"], verdict, shot]
            if is_smbus:
                row += smbus_stretch.csv_values(item, r)
            w.writerow(row)
        # v37.12 optional observations (renamed v37.17): appended only when
        # ticked in the export selection (default excluded, so
        # the core row structure is unchanged). No Min/Max/
        # Margin, verdict "n/a (optional)" -- never a
        # Pass/Fail. CSV text is not translated (v34 rule).
        if signal_quality:
            import signal_quality as _sq
            for _row in signal_quality:
                sq_row = [
                    _row["item"],
                    "%s [optional, not a spec judgement "
                    "item; %s]" % (_row["label"],
                                   _sq.detail_text(_row)),
                    mode, "", "",
                    _sq.format_value(_row), "",
                    _row["unit"], "n/a (optional)",
                    "%s_waveform.png" % name]
                if is_smbus:
                    sq_row += ["", "", "", ""]
                w.writerow(sq_row)
    return path
