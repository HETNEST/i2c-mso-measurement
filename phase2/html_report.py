#!/usr/bin/env python3
"""
Customer HTML report generator (v35 layout, Maintainer 2026-12-23;
v36: result-table verdict is plain Pass/Fail/n/a, sampling
notes in customer wording live in the appendix only).

One self-contained HTML file per measurement:
  title + one-line subtitle (instrument / date / mode / VDD;
  OFFLINE TEST DOUBLE stated here and in the banner when the
  data is offline) -> overall verdict banner (counts, included
  X/13, unchecked names, Fail reasons) -> measurement
  conditions as a compact 5-row table (instrument incl.
  connection type, channels incl. bandwidth limit, capture
  incl. a one-line dt-degradation warning, trigger, standard
  incl. limits source and measurement levels) -> result table
  (13 combined rows; tr/tf per-channel worst values in the
  table note) -> waveform overview (when supplied, Figure 38
  order) -> Decode table (scope style, no cross-check column)
  -> appendix (worst-instance details with Pass Limits,
  traceability by Decode Index and zoom images; exclusion
  note in two lines; statistics only when supplied) -> footer
  (generated time, attached file names, software version in
  small print).

Customer-report guardrails: measured values, verdicts, limits
source, included X/13, custom-spec marking, dt degradation
and the OFFLINE TEST DOUBLE label are always shown (compactly);
development detail (internal version strings, profile/schema,
licence state, probe-check/calibration state, full VISA
resource strings, pool/excluded counts, execution log,
internal ruling notes, frozen-spec identifiers, hard-coded
project names, connection fallback reasons) never reaches the
report -- that data stays in the measurements JSON. The
connection is stated only as USB / LAN / HiSLIP.

Values use the same Phase 1 formatters as the result CSV.
Per-channel worst (table note) uses the engine's own worst
rule -- smallest margin via p1.judge, tie-break smaller value
-- so the combined row is exactly the worse channel value; a
channel with no instance shows n/a, never the combined value.
All copy is bilingual via i18n (zh/en, lang attribute synced).
"""
import base64
import html
import os
import re
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
_GOAL_DIR = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_GOAL_DIR, "phase1"))
import i2c_phase1 as p1  # noqa: E402
import smbus_stretch  # noqa: E402
from i18n import t, translate_text  # noqa: E402

# Customer-facing version, footer small print only (v36).
SOFTWARE_VERSION = "v37.17"


def _entry(item, registry=None):
    if registry is not None:
        import registry_loader
        return registry_loader.registry_item(registry, item)
    return p1.registry_item(item)


def _order(order=None, registry=None):
    if order is not None:
        return list(order)
    if registry is not None:
        import registry_loader
        return registry_loader.item_order(registry)
    return p1.item_order()


def row_order(order=None, registry=None):
    """Core items with per-channel labels after tr/tf.
    Kept for callers that enumerate zoom files; the report
    table itself shows the combined rows only (v35)."""
    out = []
    for item in _order(order, registry):
        out.append(item)
        group = (_entry(item, registry) or {}).get("group")
        if group:
            for line in group["children_per_line"]:
                out.append("%s(%s)" % (item, line))
    return out


def __getattr__(name):
    if name == "ROW_ORDER":
        value = row_order()
        globals()[name] = value
        return value
    raise AttributeError("module %r has no attribute %r"
                         % (__name__, name))


def _grouped_items(order=None, registry=None):
    """[(item_id, group)] for items declaring per-line children,
    in registry order (per-channel values are derived from the
    group declaration, not a hand-written item/line list)."""
    out = []
    for item in _order(order, registry):
        group = (_entry(item, registry) or {}).get("group")
        if group:
            out.append((item, group))
    return out


# Internal markers that must never reach the customer report
# (used to filter recorded reason/trigger text).
_INTERNAL_RE = re.compile(
    r"(W0'|step\s*\d|Stage\s*\d|G\d+[- ]|VBArs|APOSition|LICense|"
    r"HEADer|TRIGger:|CURVe\?|FakeSession|run-report|pending|"
    r"needs live verification|not yet implemented)", re.IGNORECASE)


def _esc(s):
    return html.escape("" if s is None else str(s))


def _b64_image(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def _disp_unit(unit):
    return "µs" if unit == "us" else unit


def _fmt_num(value, unit):
    return p1.fmt_value(value, unit)


def _pass_text(p):
    return "Pass" if p is True else ("Fail" if p is False else "n/a")


def _verdict_text(result):
    """v37.15 verdict-cell text: Pass / Fail / Indeterminate /
    Timeout event / n/a (English in both languages)."""
    return smbus_stretch.verdict_text(
        smbus_stretch.verdict_of(result))


def _stretch_note(item, result, limit):
    """Bilingual stretch/timeout grading explanation for the
    appendix (mirrors gui_model.stretch_verdict_note; the
    i18n keys are shared)."""
    if item not in smbus_stretch.STRETCH_ITEMS:
        return None
    verdict = smbus_stretch.verdict_of(result)
    if verdict == smbus_stretch.NA:
        return None
    combined = result.get("combined_ext_ms")
    est = result.get("ext_est_ms")
    if combined is None or est is None:
        return None
    window = result.get("window") or ""
    if item == "tTIMEOUT":
        if verdict != smbus_stretch.TIMEOUT_EVENT:
            return None
        note = t('gui_model.timeout_event_note') % est
        if result.get("reset_expected"):
            note += t('sep.semicolon') + t(
                'gui_model.timeout_reset_note')
        return note
    if verdict == smbus_stretch.PASS:
        return t('gui_model.stretch_note_pass') % (
            combined, est, window)
    if result.get("verdict_reason") == "critical_band":
        return t('gui_model.stretch_note_critical') % (
            combined, est, limit,
            result.get("band_ms") or 0.0, window)
    if verdict == smbus_stretch.FAIL:
        return t('gui_model.stretch_note_declared') % (
            combined, est, limit, window,
            result.get("attribution") or "")
    return t('gui_model.stretch_note_unattributed') % (
        combined, est, limit, window)


def _anchor_id(label):
    """Stable in-page anchor for an appendix detail subsection:
    'tHD;STA' -> 'detail-tHD-STA'."""
    return "detail-" + re.sub(r"[^A-Za-z0-9]+", "-", label).strip("-")


def _overall_banner(counts):
    """(css_class, main_text, sub_text) for the verdict banner.

    counts: {verdict: n} over the included core items
    (v37.15 five-state grading).  Overall rules live in
    smbus_stretch.overall_verdict: any Fail or Timeout event
    is FAIL, else any Indeterminate is INDETERMINATE (never
    counted as Pass), NA does not affect the overall, all
    NA is n/a, else PASS (with the n/a count stated so the
    banner never masks unjudged items)."""
    total = sum(counts.values())
    verdicts = []
    for verdict, n in counts.items():
        verdicts.extend([verdict] * n)
    overall = smbus_stretch.overall_verdict(verdicts)
    n_pass = counts.get(smbus_stretch.PASS, 0)
    n_fail = counts.get(smbus_stretch.FAIL, 0)
    n_indet = counts.get(smbus_stretch.INDETERMINATE, 0)
    n_timeout = counts.get(smbus_stretch.TIMEOUT_EVENT, 0)
    n_na = counts.get(smbus_stretch.NA, 0)
    if n_indet or n_timeout:
        # Five-state counts whenever the new states occur;
        # otherwise the legacy banner wording is unchanged.
        sub = t('html_report.verdict_counts') % (
            total, n_pass, n_fail, n_indet, n_timeout, n_na)
    elif n_fail:
        sub = t('html_report.d_of_d_items_fail_pass_d') % (
            total, n_fail, n_pass, n_na)
    elif n_pass and n_na:
        sub = t('html_report.pass_d_items_no_fail_d_n') % (
            n_pass, n_na)
    elif n_pass:
        sub = t('html_report.all_d_items_pass') % total
    else:
        sub = t('html_report.none_of_the_d_items_was_judged') % total
    if overall == smbus_stretch.FAIL:
        return ("banner-fail", "FAIL", sub)
    if overall == smbus_stretch.INDETERMINATE:
        return ("banner-indeterminate", "INDETERMINATE",
                sub + t('sep.semicolon')
                + t('html_report.indeterminate_banner_sub'))
    if overall == smbus_stretch.PASS:
        if n_na:
            return ("banner-pass-na",
                    t('gui_app.pass_n_a_d_items') % n_na, sub)
        return ("banner-pass", "PASS", sub)
    return ("banner-na", t('html_report.n_a_not_judged'), sub)


def _pass_limits_text(lo, hi, unit):
    """Appendix Pass Limits inequality, judged limits only (a
    blank side contributes nothing, same rule as the engine)."""
    if lo is not None and hi is not None:
        return "%s %s <= VALUE <= %s %s" % (
            p1.fmt_limit(lo, unit), _disp_unit(unit), p1.fmt_limit(hi, unit), _disp_unit(unit))
    if lo is not None:
        return "%s %s <= VALUE" % (p1.fmt_limit(lo, unit), _disp_unit(unit))
    if hi is not None:
        return "VALUE <= %s %s" % (p1.fmt_limit(hi, unit), _disp_unit(unit))
    return t('html_report.no_limit')


def _generated_time_text():
    """Report generation time with UTC offset (footer)."""
    now = datetime.now()
    if now.tzinfo is None:
        now = now.astimezone()
    offset = now.utcoffset()
    if offset is None:
        return now.strftime("%Y-%m-%d %H:%M:%S")
    total_min = int(offset.total_seconds() // 60)
    sign = "+" if total_min >= 0 else "-"
    total_min = abs(total_min)
    return "%s (UTC%s%02d:%02d)" % (
        now.strftime("%Y-%m-%d %H:%M:%S"), sign,
        total_min // 60, total_min % 60)


# ------------------------------------------------------------------ source
def _source_kind(live_meta):
    """'offline' / 'live' / 'unknown' from live_meta['source'].
    The raw source string is never printed (the live one carries
    the instrument address)."""
    src = str((live_meta or {}).get("source") or "")
    if src.upper().startswith("OFFLINE"):
        return "offline"
    if src.upper().startswith("LIVE"):
        return "live"
    return "unknown"


def _connection_label(live_meta):
    """Connection type only -- 'USB' / 'LAN' / 'HiSLIP' (v35:
    no resource string, no fallback reason in the report; the
    GUI status line and JSON keep the full path). None when
    unrecorded or not one of the three."""
    conn = (live_meta or {}).get("connection")
    texts = []
    if isinstance(conn, dict):
        # Actual path only: fallback_reason mentions HiSLIP
        # even when the run fell back to VXI-11 (LAN).
        for key in ("protocol", "interface"):
            if conn.get(key):
                texts.append(str(conn[key]))
    src = str((live_meta or {}).get("source") or "")
    if src:
        texts.append(src)
    joined = " ".join(texts).upper()
    if "HISLIP" in joined:
        return "HiSLIP"
    if "USB" in joined:
        return "USB"
    if "LAN" in joined or "TCPIP" in joined or "VXI-11" in joined \
            or "VXI11" in joined:
        return "LAN"
    return None


def _is_unverified(live_meta):
    """Unverified-model label, re-judged against the CURRENT
    capability table (Verifier L2, v35): an old record stamped
    verification_status=unverified for a model that has since
    been series-verified (e.g. MDO34) no longer shows the
    label, and vice versa. Unknown models fall back to the
    recorded status."""
    meta = live_meta or {}
    try:
        from capability import verification_status
        current = verification_status(meta.get("model"))
    except Exception:
        current = None
    if current is not None:
        return current == "unverified"
    return meta.get("verification_status") == "unverified"


# ------------------------------------------------------------------ trigger
def _trigger_text(trigger):
    """Human-readable trigger condition. Address/data are hex;
    a recorded WRITE/READ direction is shown, NOCARE is omitted
    (it means either direction). Blank address/data means that
    field is not part of the trigger; both blank = START."""
    if isinstance(trigger, dict):
        ttype = str(trigger.get("type") or "").lower()
        if ttype == "bus":
            parts = []
            addr = trigger.get("address7")
            if addr is not None:
                parts.append(t('html_report.address_0x_02x') % int(addr))
            data = trigger.get("data") or []
            if isinstance(data, (int,)):
                data = [data]
            if data:
                parts.append(t('html_report.data') + " ".join(
                    "0x%02X" % int(b) for b in data))
            if not parts:
                return t('html_report.start_condition_trigger_no_address_data_specified')
            text = "I2C Bus" + t('sep.colon') \
                + t('sep.comma').join(parts)
            direction = trigger.get("direction")
            if direction and str(direction).upper() != "NOCARE":
                text += t('html_report.direction_s') % direction
            return text
        if ttype == "start":
            return t('html_report.start_condition_trigger_no_address_data_specified')
        if ttype == "edge":
            return t('html_report.edge_fallback_trigger_ch1_scl_rising_edge')
        return t('html_report.trigger_condition_not_recorded')
    if isinstance(trigger, str) and trigger.strip() \
            and "{" not in trigger and not _INTERNAL_RE.search(trigger):
        return trigger.strip()
    return t('html_report.trigger_condition_not_recorded')


def _probe_text(raw):
    """'"C081545";"TPP1000"' -> 'TPP1000（序號 C081545）'.
    None when unrecorded -- the report never prints a
    probe not-checked / calibration state (v35)."""
    if not raw:
        return None
    parts = [p.strip().strip('"') for p in str(raw).split(";")
             if p.strip().strip('"')]
    if len(parts) >= 2:
        return t('html_report.s_serial_s') % (parts[-1], parts[0])
    return parts[0] if parts else None


def _capture_text(live_meta, dt_ns):
    """Capture row value: window, timebase, record length,
    sample rate, dt, plus a one-line dt-degradation warning
    from the recorded actuals (never presented as target dt)."""
    meta = live_meta or {}
    parts = []
    cw = meta.get("capture_window") or {}
    window_us = cw.get("requested_window_us")
    tb = meta.get("timebase_s_per_div")
    if meta.get("capture_duration_us"):
        parts.append(t('html_report.capture_duration_us')
                     % float(meta["capture_duration_us"]))
    elif window_us:
        parts.append(t('html_report.capture_window_us')
                     % float(window_us))
    elif tb:
        parts.append(t('html_report.capture_window_us')
                     % (float(tb) * 10 * 1e6))
    if tb:
        parts.append(t('html_report.timebase_g_s_div')
                     % (float(tb) * 1e6))
    rl = meta.get("record_length")
    if rl:
        parts.append(t('html_report.record_length_d_points')
                     % format(int(rl), ","))
    sr = meta.get("samplerate_hz")
    if sr:
        parts.append(t('html_report.sample_rate_g_gs_s')
                     % (float(sr) / 1e9))
    if dt_ns:
        dt = float(dt_ns)
        parts.append(t('html_report.sample_interval_s') % (
            "%g ps" % (dt * 1000) if dt < 1 else "%g ns" % dt))
    retention = meta.get("waveform_retention")
    if retention == "csv" or meta.get("waveform_csv"):
        parts.append(t('html_report.waveform_retention_csv'))
    elif retention == "wfm" or meta.get("waveform_files"):
        parts.append(t('html_report.waveform_retention_wfm'))
    elif retention == "none":
        parts.append(t('html_report.waveform_retention_none'))
    if cw.get("degraded"):
        warn = t('html_report.warning_the_record_length_limit_coarsened_the')
        details = []
        if cw.get("actual_record_length") is not None and \
                cw.get("target_record_length"):
            details.append(
                t('html_report.actual_d_points_target_d_points')
                % (format(int(cw["actual_record_length"]), ","),
                   format(int(cw["target_record_length"]), ",")))
        if cw.get("actual_dt_ns") is not None and \
                cw.get("target_dt_ns"):
            details.append(
                t('html_report.actual_dt_3g_ns_target_3g_ns')
                % (float(cw["actual_dt_ns"]),
                   float(cw["target_dt_ns"])))
        if details:
            warn += t('fmt.paren') % t('sep.semicolon').join(
                d.strip() for d in details)
        parts.append(warn)
    return t('sep.semicolon').join(parts) if parts \
        else t('html_report.not_recorded')


def _bandwidth_text(live_meta):
    """Channel bandwidth limit, compact: requested choice plus
    realized readback per channel when recorded. Offline is
    stated as not applicable; a missing record is 未記錄,
    never filled in as full."""
    bw = (live_meta or {}).get("channel_bandwidth")
    if not isinstance(bw, dict) or not bw.get("requested"):
        return t('html_report.not_recorded')
    req = bw["requested"]
    if req == "offline":
        return t('html_report.not_applicable_offline_file_no_instrument_channel')
    label = {"full": t('gui_model.no_limit'),
             "20mhz": "20 MHz"}.get(req, str(req))
    parts = []
    for ch in ("ch1", "ch2"):
        rec = bw.get(ch) or {}
        hz = rec.get("readback_hz")
        if hz is None:
            continue
        if float(hz) >= 1e9:
            parts.append(t('html_report.s_actual_g_ghz')
                         % (ch.upper(), float(hz) / 1e9))
        else:
            parts.append(t('html_report.s_actual_g_mhz')
                         % (ch.upper(), float(hz) / 1e6))
    if parts:
        return t('fmt.paren_pair') % (label,
                                      t('sep.semicolon').join(parts))
    return label


# ------------------------------------------------------------------ FAIL why
def _limits(item, results, items):
    """(min, max) as the engine judged them."""
    r = results.get(item) or {}
    lo = r["min_lim"] if "min_lim" in r else items[item]["min"]
    hi = r["max_lim"] if "max_lim" in r else items[item]["max"]
    return lo, hi


def _fail_reason(value, lo, hi, unit):
    """One plain sentence: violated side, value, limit, gap.
    None when the value violates neither side."""
    if value is None:
        return None
    # Boundary float tolerance (v37.9): within tolerance of a
    # limit is Pass, so it has no fail reason.
    _pass, _margin = p1.judge(value, lo, hi)
    if _pass:
        return None
    du = _disp_unit(unit)
    if lo is not None and value < lo:
        return (t('html_report.measured_value_s_s_is_below_the')
                % (_fmt_num(value, unit), du,
                   p1.fmt_limit(lo, unit), du,
                   _fmt_num(lo - value, unit), du))
    if hi is not None and value > hi:
        return (t('html_report.measured_value_s_s_exceeds_the_upper')
                % (_fmt_num(value, unit), du,
                   p1.fmt_limit(hi, unit), du,
                   _fmt_num(value - hi, unit), du))
    return None


# ------------------------------------------------------------- per-channel
def per_channel_worst(results, items, order=None, registry=None):
    """tr/tf per-channel worst values from instance_detail.

    Same worst rule as the engine: smallest margin by
    p1.judge(value, min, max), tie-break smaller value, so the
    combined row equals the worse of its two channel values.
    A channel without instances -> value None (n/a), never the
    combined value. Shown in the result-table note (v35)."""
    out = {}
    for item, group in _grouped_items(order, registry):
        r = results.get(item) or {}
        lo, hi = _limits(item, results, items)
        detail = r.get("instance_detail") or []
        for line in group["children_per_line"]:
            label = "%s(%s)" % (item, line)
            pool = [d for d in detail
                    if d.get("line") == line
                    and d.get("value") is not None]
            if not pool:
                per_line_n = ((r.get("per_line") or {}).get(line)
                              or {}).get("n")
                reason = (t('html_report.no_s_edge_instance_in_this_acquisition') % line
                          if not per_line_n else
                          t('html_report.the_measurement_record_contains_no_per_channel'))
                out[label] = {"label": label, "item": item, "line": line,
                              "value": None, "margin": None, "pass": None,
                              "n": 0, "worst": None, "na_reason": reason}
                continue
            scored = []
            for d in pool:
                _, m = p1.judge(d["value"], lo, hi)
                scored.append((m if m is not None else float("inf"),
                               d["value"], d))
            scored.sort(key=lambda s: (s[0], s[1]))
            margin, value, worst_d = scored[0]
            t0, t1 = worst_d.get("t0_us"), worst_d.get("t1_us")
            tmid = ((t0 + t1) / 2.0 if t0 is not None and t1 is not None
                    else (t0 if t0 is not None else t1))
            out[label] = {
                "label": label, "item": item, "line": line,
                "value": float(value),
                "margin": None if margin is None else float(margin),
                "pass": bool(p1.margin_pass(margin, lo, hi)),
                "n": len(pool),
                "worst": {"line": line, "instance_time_us": tmid,
                          "instance_value": float(value),
                          "instance_t_lo_us": t0,
                          "instance_t_hi_us": t1},
                "na_reason": None}
    return out


# ------------------------------------------------------------- uncertainty
def _unc_detail_text(item, flag, results, items, dt_ns):
    """Sampling note in customer wording (appendix detail only,
    v36 Maintainer ruling). The result-table verdict stays plain
    Pass/Fail/n/a; the internal status names
    (direction_only / inconclusive) stay in the JSON and never
    print. Values, verdicts and the sampling_uncertainty data
    itself are unchanged -- this is presentation only.
    Returns None for an unknown/absent status."""
    status = (flag or {}).get("status")
    r = results.get(item) or {}
    unit = items[item]["unit"]
    dt_text = ("%g ns" % float(dt_ns)) if dt_ns \
        else t('html_report.sample_interval')
    value = r.get("value")
    if status == "inconclusive":
        # |margin| < 2*dt: too close to the nearest limit for
        # this sample rate to confirm the verdict either way.
        lo, hi = _limits(item, results, items)
        margin = r.get("margin")
        nearest = ""
        if value is not None:
            gaps = []
            if lo is not None:
                gaps.append((abs(value - lo),
                             t('html_report.lower_limit_s_s')
                             % (p1.fmt_limit(lo, unit), _disp_unit(unit))))
            if hi is not None:
                gaps.append((abs(hi - value),
                             t('html_report.upper_limit_s_s')
                             % (p1.fmt_limit(hi, unit), _disp_unit(unit))))
            if gaps:
                nearest = min(gaps)[1]
        return (t('html_report.unc_close_to_limit')
                % (item, _fmt_num(value, unit), _disp_unit(unit), nearest,
                   _fmt_num(abs(margin), unit)
                   if margin is not None else "—",
                   _disp_unit(unit), dt_text))
    if status == "direction_only":
        # Robust Fail; only the reported number is an
        # estimate. Wording follows the actual bound behind
        # the flag (Verifier M1, v36): never claim the edge is
        # "close to" the sample interval -- the value can be
        # far larger than dt (upper-limit side, or just
        # below the lower limit at a fine dt).
        lo, hi = _limits(item, results, items)
        side = ""
        if lo is not None and value is not None and value < lo:
            side = t('html_report.below_the_lower_limit_s_s') \
                % (p1.fmt_limit(lo, unit), _disp_unit(unit))
        elif hi is not None and value is not None and value > hi:
            side = t('html_report.above_the_upper_limit_s_s') \
                % (p1.fmt_limit(hi, unit), _disp_unit(unit))
        if (value is not None and dt_ns
                and float(value) < float(dt_ns)):
            # Edge faster than one sample interval. If
            # value + dt still stays below the lower limit,
            # "even allowing one interval" is exact; else
            # the real bound is dt itself (< lower limit):
            # the edge completes within one interval, so
            # the actual edge time is < dt < limit, and
            # value + dt must not be implied.
            if (lo is not None and float(dt_ns) < lo
                    and float(value) + float(dt_ns) >= lo):
                return (t('html_report.unc_edge_within_interval')
                        % (item, dt_text, side,
                           _fmt_num(value, unit), _disp_unit(unit)))
            return (t('html_report.unc_edge_faster_than_interval')
                    % (item, dt_text, _fmt_num(value, unit),
                       _disp_unit(unit), side))
        # Value at/above one sample interval: neutral
        # wording, no claim about edge vs interval. The
        # flag guarantees value +/- dt stays beyond the
        # limit, so the allowance sentence is exact.
        return (t('html_report.unc_value_estimate')
                % (item, _fmt_num(value, unit), _disp_unit(unit), dt_text,
                   side))
    return None


# ------------------------------------------------------------- traceability
def _trace_reason_text(note):
    """Plain reason a worst instance could not be traced.
    Raw engine notes (English, internal wording) never print."""
    n = str(note or "")
    if "no measurable instance" in n:
        return t('html_report.no_measurable_instance_in_this_acquisition')
    if "preceding packet is missing" in n:
        return t('html_report.the_packet_containing_the_crossed_stop_is')
    if "no bit_clock rise precedes" in n:
        return t('html_report.no_corresponding_packet_before_the_instance_capture')
    if "falls in no packet interval" in n or "outside" in n:
        return t('html_report.instance_falls_outside_transactions_idle_interval_or')
    if "no anchor" in n or "no start anchor" in n:
        return t('html_report.instance_has_no_anchor_time')
    return t('html_report.instance_does_not_correspond_to_a_decoded')


def _packet_address_indexes(packet):
    idxs = []
    for seg in (packet or {}).get("segments", []):
        idxs.extend(seg.get("address_byte_indexes") or [])
    return sorted(set(idxs))


def _decode_cells(row, packets_by_id=None, include_rw=False):
    """Decode row -> (Index, Start Time, Address (h), Data (h),
    Ack (h), Error) cell strings (scope style), reusing
    gui_model.format_decode_row so Data contains this
    transaction's data bytes only. The backend row itself is
    never mutated. Lazy import: gui_model imports this module."""
    enriched = dict(row)
    pkt = (packets_by_id or {}).get(row.get("packet_id"))
    if pkt and not enriched.get("address_byte_indexes"):
        segs = pkt.get("segments") or []
        si = row.get("segment_index")
        if si is not None and si < len(segs):
            base = segs[si].get("byte_index_start") or 0
            enriched["address_byte_indexes"] = sorted(
                i - base for i in
                (segs[si].get("address_byte_indexes") or []))
        elif si is None:
            enriched["address_byte_indexes"] = \
                _packet_address_indexes(pkt)
            if enriched.get("address") is None:
                enriched["address"] = pkt.get("address")
            if enriched.get("address_bits") is None:
                enriched["address_bits"] = pkt.get("address_bits")
    from gui_model import format_decode_row
    return format_decode_row(enriched, include_rw=include_rw)


def _decode_row_is_error(row, packets_by_id=None):
    """Red rule shared with the GUI drawer: Error text or
    unexpected NACK only; normal end-of-read NACK is not red."""
    from gui_model import decode_row_is_error
    return decode_row_is_error(row)


def _stripped_data_summary(packet_id, summary, packets_by_id):
    """Traceability data text with address bytes stripped (same
    presentation rule as the decode table)."""
    pkt = (packets_by_id or {}).get(packet_id)
    if not pkt or not summary:
        return summary
    cells = _decode_cells(
        {"packet_id": packet_id, "data_hex": summary,
         "ack_flags": ""}, packets_by_id)
    return None if cells[3] in ("—", "--") else cells[3]


def _transaction_trace_text(trace, packets_by_id, decode_rows,
                            instance_time_us, include_rw=False):
    """Worst-instance traceability by Decode Index (v35):
    '所屬交易 Index 1（50:Write，資料 17）'. The segment whose
    start most recently precedes the instance wins for a
    Write + Sr + Read packet. Falls back to address/data from
    the packet when no decode row is at hand; never prints a
    raw packet id."""
    packet_id = trace.get("worst_packet_id")
    candidates = [(i, row) for i, row in enumerate(decode_rows or [])
                  if row.get("packet_id") == packet_id]
    address_label = None
    index = None
    row_data = None
    if candidates:
        chosen = candidates[0]
        for i, row in candidates:
            t0 = row.get("t_start_us")
            if instance_time_us is not None and t0 is not None \
                    and t0 <= instance_time_us:
                chosen = (i, row)
        i, row = chosen
        index = row.get("index") or (i + 1)
        cells = _decode_cells(row, packets_by_id,
                              include_rw=include_rw)
        address_label = cells[2]
        row_data = None if cells[3] in ("—", "--") else cells[3]
    elif trace.get("packet_address_7bit") is not None:
        address_label = "%02X" % int(trace["packet_address_7bit"])
        pkt = (packets_by_id or {}).get(packet_id) or {}
        rw = pkt.get("rw")
        if rw:
            address_label += ":%s" % str(rw).title()
    # Transaction-row data when mapped to an Index (a Write +
    # Sr + Read packet must not repeat both segments' data);
    # packet-level summary only as the no-decode-row fallback.
    data = row_data if candidates else _stripped_data_summary(
        packet_id, trace.get("packet_data_summary"), packets_by_id)
    if index is not None:
        text = t('html_report.transaction_index_d') % index
    else:
        text = t('html_report.transaction')
    details = []
    if address_label:
        details.append(address_label)
    if data:
        details.append(t('html_report.data') + data)
    if trace.get("worst_ack"):
        details.append(t('html_report.that_byte_ack_nack_s')
                       % trace["worst_ack"])
    if details:
        text += t('fmt.paren') % t('sep.comma').join(details)
    return text


# ------------------------------------------------------------- exclusions
# Appendix exclusion note (v35, Maintainer ruling): two lines, rules
# only -- pool/excluded counts stay in the measurements JSON.
# The registry still declares each item's generator id; an
# unknown id is a hard error, never a silent skip.
_KNOWN_GENERATORS = {
    "none", "i2c.fscl_stretch_exclusion", "i2c.tbuf_na_prompt",
    "i2c.tvd_exclusion_generic", "i2c.tvdack_exclusion",
    "smbus.fsmb_periodic", "smbus.tbuf_na_prompt",
    "smbus.stretch_attribution",
}


def _exclusion_lines(results, included=None, order=None,
                     registry=None):
    """Two-line appendix exclusion note."""
    clauses = []
    generic = False
    for item in _order(order, registry):
        if included is not None and item not in included:
            continue
        gen_id = _entry(item, registry)["report_notes_generator"]
        if gen_id not in _KNOWN_GENERATORS:
            raise ValueError(
                "unknown report_notes_generator %r for item %r; "
                "declare its generator before rendering notes"
                % (gen_id, item))
        r = results.get(item) or {}
        if gen_id == "i2c.fscl_stretch_exclusion" \
                and r.get("excluded_count"):
            clauses.append(t('html_report.exclusion_fscl_stretch'))
        elif gen_id == "i2c.tvdack_exclusion" and (
                r.get("nack_excluded_count")
                or r.get("fragment_excluded_count")
                or r.get("excluded_count")):
            clauses.append(t('html_report.exclusion_tvdack_ack_only'))
        elif gen_id == "smbus.fsmb_periodic" \
                and r.get("excluded_count"):
            clauses.append(
                t('html_report.exclusion_fsmb_non_periodic'))
        elif gen_id == "smbus.stretch_attribution" \
                and r.get("excluded_count"):
            clauses.append(
                t('html_report.exclusion_stretch_incomplete'))
        elif gen_id in ("none", "i2c.tvd_exclusion_generic") \
                and r.get("excluded_count"):
            generic = True
    if generic:
        clauses.append(t('html_report.exclusion_generic'))
    if clauses:
        line1 = t('sep.semicolon').join(clauses) \
            + t('html_report.sentence_end')
    else:
        line1 = t('html_report.exclusion_none')
    return [line1, t('html_report.exclusion_json_note')]


def _na_prompt(item, results, registry=None):
    """n/a reason/prompt for the result-table note and the
    appendix detail: the registry-declared prompt for tBUF,
    otherwise the recorded user prompt (internal wording
    filtered)."""
    entry = _entry(item, registry) or {}
    if entry.get("report_notes_generator") in (
            "i2c.tbuf_na_prompt", "smbus.tbuf_na_prompt"):
        return translate_text(entry["na_policy"]["prompt"])
    reason = (results.get(item) or {}).get("status_reason")
    if reason and not _INTERNAL_RE.search(str(reason)):
        return translate_text(reason)
    return t('html_report.no_measurable_instance_in_this_acquisition')


# Attachment descriptions (identity constants; the GUI passes
# them in attached_files and the report footer derives the
# may-differ note from them -- F1 truthfulness, v28).
ATTACHED_CSV_MAY_DIFFER = (
    "量測當下原版結果表（13 核心項）；匯出前已編輯規格或勾選"
    "測項，與本報告可能不一致，一致的結果表請另行匯出 CSV")
ATTACHED_JSON_MAY_DIFFER = (
    "量測當下原版完整量測數據（含全部實例、溯源、執行紀錄；"
    "判定為原版規格，與本報告可能不一致）")


def _attached_default(name, zoom_pngs, may_differ=False,
                      order=None, registry=None):
    files = [("%s_report.html" % name,
              t('gui_app.customer_report_this_file')),
             ("%s_result.csv" % name,
              ATTACHED_CSV_MAY_DIFFER if may_differ else
              (t('html_report.result_table_13_core_items_value_for')
               if len(_order(order, registry)) == 13 else
               t('html_report.result_table_d_core_items')
               % len(_order(order, registry)))),
             ("%s_measurements.json" % name,
              ATTACHED_JSON_MAY_DIFFER if may_differ else
              t('html_report.complete_measurement_data_all_instances_excluded_instances')),
             ("%s_decode_table.csv" % name,
              t('html_report.complete_decode_table_all_transactions'))]
    if zoom_pngs:
        for item in _order(order, registry):
            path = zoom_pngs.get(item)
            if path:
                files.append((os.path.basename(path),
                              t('html_report.s_worst_instance_zoom_image_embedded_in')
                              % item))
    return files


# ------------------------------------------------------------------ main
def generate_html_report(out_path, name, results, detail, items, mode,
                         vdd, live_meta, traceability, packets,
                         decode_rows, zoom_pngs, execution_log=None,
                         cross_check=None, statistics=None,
                         cross_capture_worst=None,
                         sampling_uncertainty=None,
                         custom_fields=None, attached_files=None,
                         source_note=None, overview_png=None,
                         spec_info=None, included_items=None,
                         protocol="i2c", registry=None,
                         vih_v=None, signal_quality=None):
    """Write the HTML report. Returns out_path.

    execution_log / cross_check are accepted for caller
    compatibility but not rendered (v35: execution record and
    decode cross-check state stay in the measurements JSON).
    spec_info: custom spec is bannered and modified limits are
    marked with their original values. included_items: export
    selection; unchecked items leave the table/appendix and
    the verdict counts checked items only, with 包含 X/13 and
    unchecked names in the banner. overview_png: full-capture
    waveform PNG (Figure 38 order), embedded as base64."""
    custom_fields = custom_fields or {}
    live_meta = live_meta or {}
    is_smbus = protocol == "smbus"
    order = _order(None, registry)
    if included_items is None:
        chosen = list(order)
    else:
        chosen = [i for i in order if i in set(included_items)]
        import signal_quality as _sq
        unknown = [i for i in included_items
                   if i not in order and i not in _sq.ITEMS]
        if unknown:
            raise ValueError(t('html_report.unknown_item_s')
                             % t('sep.list').join(unknown))
        if not chosen:
            raise ValueError(
                t('html_report.select_at_least_one_item_to_export'))
    unchecked = [i for i in order if i not in chosen]
    spec = spec_info or {}
    is_custom = bool(spec.get("is_custom"))
    modified = spec.get("modified") or {}
    verdict_counts = smbus_stretch.verdict_counts(
        [smbus_stretch.verdict_of(results[i]) for i in chosen])
    fail_items = [i for i in chosen
                  if smbus_stretch.verdict_of(results[i]) in (
                      smbus_stretch.FAIL,
                      smbus_stretch.TIMEOUT_EVENT)]
    indet_items = [i for i in chosen
                   if smbus_stretch.verdict_of(results[i])
                   == smbus_stretch.INDETERMINATE]
    now = _generated_time_text()
    unc = sampling_uncertainty or {"dt_ns": None, "items": {}}
    unc_items = unc.get("items") or {}
    dt_ns = live_meta.get("dt_ns", unc.get("dt_ns"))
    channels = per_channel_worst(results, items, order=order,
                                 registry=registry)
    source_kind = _source_kind(live_meta)
    packets_by_id = {p["packet_id"]: p for p in (packets or [])
                     if p.get("packet_id") is not None}
    capture_time = None
    for key in ("capture_time", "acquired_at", "trigger_time",
                "capture_timestamp"):
        if live_meta.get(key):
            capture_time = str(live_meta[key])
            break

    h = []
    title_suffix = live_meta.get("model") or (
        t('html_report.offline') if source_kind == "offline"
        else t('html_report.not_recorded'))
    h.append(t('html_report.smbus_electrical_verification_report_s'
               if is_smbus else
               'html_report.i2c_electrical_verification_report_s')
             % _esc(title_suffix))
    h.append(
        "<style>"
        "body{font-family:\"Segoe UI\",\"Microsoft JhengHei\","
        "sans-serif;color:#1a2733;max-width:960px;margin:32px auto;"
        "padding:0 24px;line-height:1.55}"
        "h1{font-size:24px;margin:0}"
        ".sub{color:#5a6b7a;font-size:13px;margin:4px 0 20px}"
        ".offline{color:#b00000;font-weight:bold}"
        "h2{font-size:17px;border-bottom:2px solid #1565c0;"
        "padding-bottom:4px;margin:32px 0 12px}"
        "h3{font-size:15px;margin:20px 0 8px}"
        "table{border-collapse:collapse;width:100%;font-size:14px}"
        "th{background:#eef3f8;text-align:left}"
        "th,td{border:1px solid #cfd8e3;padding:6px 10px}"
        ".meta td:first-child{width:180px;background:#eef3f8;"
        "font-weight:600}"
        "td.pass,.pass{color:#2e7d32;font-weight:700}"
        "td.failtxt,.failtxt{color:#b00000;font-weight:700}"
        "tr.fail{background:#ffe0e0}"
        "td.natxt,.natxt{color:#777}"
        ".modified{background:#fff3cd;font-weight:bold}"
        "img{max-width:100%;border:1px solid #cfd8e3}"
        ".note{color:#5a6b7a;font-size:13px}"
        ".warn{color:#b26a00;font-weight:600}"
        ".nav{font-size:13px}"
        ".seg{border-radius:3px;padding:1px 4px;white-space:nowrap}"
        ".banner{border:3px solid #111;padding:14px 20px;"
        "border-radius:6px;margin-bottom:24px}"
        ".banner .verdict{font-size:28px;font-weight:700;"
        "letter-spacing:1px}"
        ".banner .sub{font-size:14px;color:inherit;margin:2px 0 0}"
        ".banner-pass{border-color:#2e7d32;background:#f1f8f1}"
        ".banner-pass .verdict{color:#2e7d32}"
        ".banner-pass-na{border-color:#2e7d32;border-style:dashed;"
        "background:#f1f8f1}"
        ".banner-pass-na .verdict{color:#2e7d32}"
        ".banner-fail{border-color:#b00000;border-style:double;"
        "border-width:5px;background:#ffe0e0}"
        ".banner-fail .verdict{color:#b00000}"
        ".banner-na{border-color:#777;border-style:dotted;"
        "background:#f0f0f0}"
        ".banner-na .verdict{color:#555}"
        ".banner-indeterminate{border-color:#b26a00;"
        "border-style:dashed;background:#fff8e1}"
        ".banner-indeterminate .verdict{color:#b26a00}"
        "td.indettxt,.indettxt{color:#b26a00;font-weight:700}"
        "tr.indet{background:#fff3cd}"
        ".spec-banner{border:2px solid #b58900;background:#fff8e1;"
        "padding:8px 16px;margin:-12px 0 24px;font-weight:bold}"
        "footer{margin-top:40px;border-top:1px solid #cfd8e3;"
        "padding-top:10px;color:#5a6b7a;font-size:12px}"
        "@media print{body{margin:0}.nav{display:none}"
        "a{color:inherit;text-decoration:none}"
        "h2,h3{break-after:avoid}"
        "thead{display:table-header-group}"
        "tr{break-inside:avoid}"
        "section.detail{break-inside:avoid}"
        "img{break-inside:avoid}"
        ".banner,tr.fail{print-color-adjust:exact;"
        "-webkit-print-color-adjust:exact}}"
        "</style></head><body>")

    # Title + one-line subtitle -------------------------------------
    h.append(t('html_report.smbus_electrical_verification_report'
               if is_smbus else
               'html_report.i2c_electrical_verification_report'))
    sub_parts = []
    if live_meta.get("model"):
        model_text = "Tektronix %s" % live_meta["model"]
        if live_meta.get("serial"):
            model_text += t('fmt.paren') % (
                t('html_report.serial_s') % live_meta["serial"])
        sub_parts.append(_esc(model_text))
    if source_kind == "offline":
        sub_parts.append(
            '<span class="offline">%s</span>'
            % _esc(t('html_report.offline_test_double_offline_test_double_not')))
    elif source_kind == "unknown":
        sub_parts.append(
            '<span class="offline">%s</span>'
            % _esc(t('html_report.source_not_recorded_cannot_confirm_this_is')))
    if capture_time:
        sub_parts.append(_esc(capture_time.replace("T", " ")))
    sub_parts.append(_esc(t('html_report.mode_s') % mode))
    if not is_smbus:
        sub_parts.append(_esc("VDD %.2f V" % vdd))
    if custom_fields.get("customer"):
        sub_parts.append(_esc(t('html_report.customer_label_s')
                              % custom_fields["customer"]))
    if custom_fields.get("dut_id"):
        sub_parts.append(_esc(t('html_report.dut_label_s')
                              % custom_fields["dut_id"]))
    h.append('<div class="sub">%s</div>'
             % t('sep.dot').join(sub_parts))
    if source_note:
        h.append('<p class="note">%s</p>'
                 % _esc(translate_text(source_note)))

    # Verdict banner ---------------------------------------------------
    banner_cls, banner_main, banner_sub = _overall_banner(
        verdict_counts)
    banner_lines = [banner_sub]
    included_line = (
        t('html_report.this_report_includes_d_of_d_items')
        % (len(chosen), len(order)) if is_smbus else
        t('html_report.this_report_includes_d_13_items')
        % len(chosen))
    if unchecked:
        included_line += t('sep.semicolon') + (
            t('html_report.unchecked_items_s')
            % t('sep.list').join(unchecked))
    banner_lines.append(included_line)
    if source_kind == "offline":
        banner_lines.append(
            t('html_report.offline_test_double_offline_test_double_not'))
    elif source_kind == "unknown":
        banner_lines.append(
            t('html_report.source_not_recorded_cannot_confirm_this_is'))
    h.append('<div class="banner %s"><div class="verdict">%s</div>'
             '<div class="sub">%s</div>'
             % (banner_cls, _esc(banner_main),
                _esc(t('sep.sentence').join(banner_lines)
                     + t('html_report.sentence_end'))))
    if fail_items or indet_items:
        h.append("<ul>")
        for item in fail_items:
            r, it = results[item], items[item]
            lo, hi = _limits(item, results, items)
            # Timeout event is worded in the appendix detail,
            # never with a device FAIL reason in the banner.
            reason = (_fail_reason(r["value"], lo, hi, it["unit"])
                      if smbus_stretch.verdict_of(r)
                      == smbus_stretch.FAIL else None)
            h.append(t('html_report.fail_summary_line')
                     % (_anchor_id(item), _esc(item),
                        _esc(_fmt_num(r["value"], it["unit"])),
                        _esc(_disp_unit(it["unit"])),
                        (t('html_report.fail_reason_s_2')
                         % _esc(reason)) if reason else ""))
        for item in indet_items:
            r, it = results[item], items[item]
            h.append(t('html_report.indeterminate_summary_line')
                     % (_anchor_id(item), _esc(item),
                        _esc(_fmt_num(r["value"], it["unit"])),
                        _esc(_disp_unit(it["unit"]))))
        h.append("</ul>")
    h.append("</div>")
    if is_custom and not is_smbus:
        spec_line = t('html_report.custom_spec_s') % spec.get("name")
        if modified:
            spec_line += (t('html_report.d_limits_modified_marked_in_the_table')
                          % len(modified))
        else:
            spec_line += t('html_report.limits_identical_to_the_um10204_original')
        h.append('<div class="spec-banner">%s</div>'
                 % _esc(spec_line))

    # Measurement conditions: compact 5-row table ----------------------
    h.append(t('html_report.measurement_conditions'))
    instrument_parts = []
    if live_meta.get("model"):
        instrument_parts.append("Tektronix %s" % live_meta["model"])
    if live_meta.get("firmware"):
        instrument_parts.append(t('html_report.firmware_s')
                                % live_meta["firmware"])
    if live_meta.get("serial"):
        instrument_parts.append(t('html_report.serial_s')
                                % live_meta["serial"])
    if instrument_parts:
        instrument_text = t('sep.comma').join(instrument_parts)
    elif source_kind == "offline":
        instrument_text = t('html_report.offline_file_no_instrument')
    else:
        instrument_text = t('html_report.not_recorded')
    conn_label = _connection_label(live_meta)
    if conn_label and source_kind == "live":
        instrument_text += t('fmt.paren') % (
            t('html_report.connection_s') % conn_label)
    if _is_unverified(live_meta):
        instrument_text += t('html_report.this_model_has_not_yet_been_verified')

    channel_parts = []
    for ch, line in (("ch1", "SMBCLK" if is_smbus else "SCL"),
                     ("ch2", "SMBDAT" if is_smbus else "SDA")):
        text = "%s = %s" % (ch.upper(), line)
        probe = _probe_text(live_meta.get("probe_%s" % ch))
        if probe:
            text += t('fmt.paren') % probe
        channel_parts.append(text)
    channel_text = t('sep.list').join(channel_parts) \
        + t('sep.semicolon') + t('html_report.bandwidth_limit_s') \
        % _bandwidth_text(live_meta)

    if is_smbus:
        standard_text = (
            t('html_report.standard_smbus_specification_3_3_1')
            % mode)
        standard_text += t('sep.semicolon') + \
            t('html_report.limits_source_smbus_table_2')
        standard_text += t('sep.semicolon') + (
            t('html_report.measurement_levels_smbus_fixed')
            % (vih_v if vih_v is not None else 1.35))
        standard_text += t('sep.semicolon') + (
            t('html_report.smbus_attribution_premise_line')
            % t('html_report.attribution_declared'
                if live_meta.get("smbus_attribution_premise")
                else 'html_report.attribution_undeclared'))
    elif is_custom:
        standard_text = t('html_report.standard_custom_spec_s_copied_from_um10204') \
            % spec.get("name")
        standard_text += t('sep.semicolon') + (
            t('html_report.limits_source_custom_s') % spec.get("name"))
    else:
        standard_text = t('html_report.standard_um10204_rev_7_0_table_11') \
            % mode
        standard_text += t('sep.semicolon') + \
            t('html_report.limits_source_table_11_official')
    if not is_smbus:
        if str(mode).lower().startswith("hs"):
            standard_text += t('html_report.hs_limits_use_the_100_pf_column')
        standard_text += t('sep.semicolon') + (
            t('html_report.measurement_levels_0_3_0_7xvdd_2f')
            % (0.3 * vdd, 0.7 * vdd))
    # v37.2: a level-normalized offline run must state the
    # mapping in the customer report -- timing/decode only.
    norm = live_meta.get("level_normalization")
    if norm:
        chans = norm.get("channels") or {}
        scl_lv = chans.get("scl") or {}
        sda_lv = chans.get("sda") or {}
        standard_text += t('sep.semicolon') + (
            t('html_report.level_normalization_note') % (
                float(scl_lv.get("detected_low_v") or 0.0),
                float(scl_lv.get("detected_high_v") or 0.0),
                float(sda_lv.get("detected_low_v") or 0.0),
                float(sda_lv.get("detected_high_v") or 0.0),
                float(norm.get("rail_v") or 0.0)))
    thr = live_meta.get("decode_threshold_v")
    if thr is not None:
        standard_text += t('sep.semicolon') + (
            t('html_report.decode_threshold_s')
            % (t('html_report.decode_threshold_value_smbus'
                 if is_smbus else
                 'html_report.decode_threshold_value')
               % float(thr)))

    capture_text = _capture_text(live_meta, dt_ns)
    # Emphasise the dt-degradation warning inside the capture row.
    warn_marker = t('html_report.warning_the_record_length_limit_coarsened_the')
    capture_html = _esc(capture_text)
    if warn_marker in capture_text:
        capture_html = capture_html.replace(
            _esc(warn_marker),
            '<span class="warn">%s</span>' % _esc(warn_marker), 1)

    h.append('<table class="meta">')
    for label_key, value_html in (
            ('html_report.cond_instrument', _esc(instrument_text)),
            ('html_report.cond_channels', _esc(channel_text)),
            ('html_report.cond_capture', capture_html),
            ('html_report.cond_trigger',
             _esc(t('html_report.not_applicable_offline_file_no_instrument_channel')
                  if source_kind == "offline"
                  and not live_meta.get("trigger")
                  else _trigger_text(live_meta.get("trigger")))),
            ('html_report.cond_standard', _esc(standard_text))):
        h.append("<tr><td>%s</td><td>%s</td></tr>"
                 % (_esc(t(label_key)), value_html))
    h.append("</table>")

    # Result table: 13 combined rows -----------------------------------
    h.append(t('html_report.result_table'))
    h.append(t('html_report.req_heading'))
    h.append("<table><thead><tr><th>Item</th><th>Parameter</th>"
             "<th>Min</th><th>Max</th><th>Measurement value</th>"
             "<th>Margin</th><th>Unit</th><th>Pass/Fail</th>"
             "</tr></thead><tbody>")
    for item in chosen:
        r, it = results[item], items[item]
        item_verdict = smbus_stretch.verdict_of(r)
        cls = (' class="fail"' if item_verdict in (
                   smbus_stretch.FAIL,
                   smbus_stretch.TIMEOUT_EVENT)
               else ' class="indet"'
               if item_verdict == smbus_stretch.INDETERMINATE
               else "")
        # v36 (Maintainer ruling): verdict cell is plain
        # Pass/Fail/n/a; v37.15 adds Indeterminate / Timeout
        # event for the SMBus stretch grading. Any sampling
        # note goes to the appendix detail, in customer
        # wording.
        verdict = _verdict_text(r)
        vcls = ("pass" if item_verdict == smbus_stretch.PASS
                else "failtxt" if item_verdict in (
                    smbus_stretch.FAIL,
                    smbus_stretch.TIMEOUT_EVENT)
                else "indettxt"
                if item_verdict == smbus_stretch.INDETERMINATE
                else "natxt")
        mod = modified.get(item) or {}
        # v37.3: spec display range (tTIMEOUT 25-35 ms) when
        # declared and not custom-modified; judgement limits
        # stay it["min"]/it["max"].
        min_text = p1.fmt_limit(
            it.get("display_min", it["min"])
            if not mod.get("min_modified") else it["min"],
            it["unit"]) + (
            t('fmt.modified_mark') if mod.get("min_modified") else "")
        max_text = p1.fmt_limit(
            it.get("display_max", it["max"])
            if not mod.get("max_modified") else it["max"],
            it["unit"]) + (
            t('fmt.modified_mark') if mod.get("max_modified") else "")
        min_cls = ' class="modified"' if mod.get("min_modified") else ""
        max_cls = ' class="modified"' if mod.get("max_modified") else ""
        h.append('<tr%s><td><a href="#%s"><b>%s</b></a></td>'
                 "<td>%s</td><td%s>%s</td><td%s>%s</td>"
                 "<td><b>%s</b></td><td>%s</td><td>%s</td>"
                 '<td class="%s">%s</td></tr>'
                 % (cls, _anchor_id(item), _esc(item),
                    _esc(it["parameter"]),
                    min_cls, _esc(min_text),
                    max_cls, _esc(max_text),
                    _esc(_fmt_num(r["value"], it["unit"])),
                    _esc(_fmt_num(r["margin"], it["unit"])),
                    _esc(_disp_unit(it["unit"])), vcls, _esc(verdict)))
    h.append("</tbody></table>")

    notes = [t('html_report.result_note_worst')]
    for item, group in _grouped_items(order, registry):
        if item not in chosen:
            continue
        unit = items[item]["unit"]
        per_line = []
        for line in group["children_per_line"]:
            chan = channels["%s(%s)" % (item, line)]
            if chan["value"] is None:
                per_line.append("%s n/a" % line)
            else:
                per_line.append("%s %s %s" % (
                    line, _fmt_num(chan["value"], unit), _disp_unit(unit)))
        notes.append(t('html_report.result_note_per_channel')
                     % (item, t('sep.list').join(per_line)))
    for item in chosen:
        if smbus_stretch.verdict_of(results[item]) \
                == smbus_stretch.NA:
            notes.append(t('html_report.result_note_na')
                         % (item, _na_prompt(item, results, registry)))
    if is_smbus:
        notes.append(t('html_report.smbus_stretch_grading_note'))
    h.append('<p class="note">%s</p>' % _esc(
        t('sep.sentence').join(notes)
        + t('html_report.sentence_end')))
    if modified:
        import spec_profiles as _sp
        mod_notes = [_sp.modified_note(item, modified[item],
                                       items[item]["unit"])
                     for item in chosen if item in modified]
        if mod_notes:
            h.append(t('html_report.modified_limits_s')
                     % _esc(t('sep.semicolon').join(mod_notes)))

    # Optional observations (v37.12, renamed v37.17): only when the export
    # selection ticked them; never counted in the banner.
    if signal_quality:
        h.append(t('html_report.sq_heading'))
        h.append(t('html_report.sq_note'))
        h.append("<table><thead><tr><th>Item</th>"
                 "<th>Measurement value</th><th>Unit</th>"
                 "<th>Detail</th>"
                 "<th>Pass/Fail</th></tr></thead><tbody>")
        import signal_quality as _sq
        for _row in signal_quality:
            if _row["kind"] in ("overshoot", "undershoot") \
                    and _row["value"] is not None:
                _detail = t('html_report.sq_detail_peak') % (
                    _row["peak_v"], _row["steady_v"],
                    _row["t_us"])
            elif _row["kind"] == "spike_width" and _row["n"]:
                _detail = t('html_report.sq_detail_spikes') % (
                    _row["n"], _row["t_us"])
            elif _row.get("na_reason") == "none_detected":
                _detail = t('html_report.sq_detail_none')
            else:
                _detail = t('html_report.sq_detail_na') % (
                    _row.get("na_reason") or "no data")
            h.append("<tr><td><b>%s</b></td><td><b>%s</b></td>"
                     "<td>%s</td><td>%s</td><td>%s</td></tr>"
                     % (_esc(_row["label"]),
                        _esc(_sq.format_value(_row)),
                        _esc(_row["unit"]), _esc(_detail),
                        _esc(t('html_report.sq_verdict'))))
        h.append("</tbody></table>")

    # Waveform overview --------------------------------------------------
    if overview_png:
        img = _b64_image(overview_png)
        if img:
            h.append(t('html_report.waveform_overview'))
            h.append(t('html_report.text') % img)
            h.append(t('html_report.layout_smbus_smbdat_top' if is_smbus else 'html_report.layout_follows_um10204_figure_38_sda_top'))

    # Decode table ---------------------------------------------------------
    h.append(t('html_report.decode_heading'))
    if decode_rows:
        # v37.4: SMBus rows present the Tektronix SMBus decode
        # columns (semantic classification in smbus_decode);
        # I2C rows keep the v33 scope-style columns.
        smbus_rows = is_smbus and any(
            row.get("smbus") for row in decode_rows)
        # v37.8 color code: field segment backgrounds from the
        # shared decode_colors palette (light theme; report is
        # a light customer document). Error summary counts the
        # full table, never a searched subset.
        import decode_colors
        from gui_model import (DECODE_DRAWER_COLUMNS,
                               SMBUS_DECODE_COLUMNS,
                               format_smbus_decode_row)
        col_ids = [c for c, _h in (SMBUS_DECODE_COLUMNS
                                   if smbus_rows
                                   else DECODE_DRAWER_COLUMNS)]
        # v37.10 Include R/W bit display, frozen in meta at
        # measurement time (default off = 50:Write).
        include_rw = bool(live_meta.get("include_rw_bit"))
        err_counts = {}
        for row in decode_rows:
            cells0 = (list(format_smbus_decode_row(
                          row, include_rw=include_rw))
                      if smbus_rows and row.get("smbus")
                      else list(_decode_cells(
                          row, packets_by_id,
                          include_rw=include_rw)))
            for cat in decode_colors.error_category(cells0[-2]
                    if smbus_rows else cells0[-1]):
                err_counts[cat] = err_counts.get(cat, 0) + 1
        _cat_label = {"pec_error": "PEC Error",
                      "missing_pec": "Missing PEC",
                      "framing": "Framing Error",
                      "unexpected_nack": "Unexpected NACK",
                      "stop": "STOP Error", "other": "Other"}
        if err_counts:
            h.append(t('html_report.decode_error_summary') % "、".join(
                "%s %d" % (_cat_label[c], err_counts[c])
                for c in decode_colors.ERROR_CATEGORIES
                if c in err_counts))
        else:
            h.append(t('html_report.decode_no_errors')
                     % len(decode_rows))
        h.append(t('html_report.decode_radix_note'))
        h.append(t('html_report.smbus_decode_table_head'
                   if smbus_rows
                   else 'html_report.decode_table_head'))
        _pal = decode_colors.PALETTE["light"]
        for row in decode_rows:
            if smbus_rows and row.get("smbus"):
                cells = list(format_smbus_decode_row(
                    row, include_rw=include_rw))
            else:
                cells = list(_decode_cells(
                    row, packets_by_id, include_rw=include_rw))
            seg_cells = decode_colors.segment_cells(cells, col_ids)
            tds = []
            for cell_segs in seg_cells:
                spans = []
                for seg in cell_segs:
                    bg, fg = _pal[seg["field"]]
                    if bg is None:
                        spans.append(_esc(seg["text"]))
                    else:
                        spans.append(
                            '<span class="seg" style="background:%s;'
                            'color:%s%s">%s</span>' % (
                                bg, fg,
                                ";font-weight:700"
                                if seg["field"] == "error" else "",
                                _esc(seg["text"])))
                tds.append("<td>%s</td>" % " ".join(spans))
            h.append("<tr>%s</tr>" % "".join(tds))
        h.append("</tbody></table>")
        n_bytes = sum(len(p.get("bytes", [])) for p in (packets or []))
        if not packets:
            n_bytes = sum(row.get("n_bytes") or 0
                          for row in decode_rows)
        h.append(t('html_report.decode_packets_note')
                 % (len(decode_rows), n_bytes))
    else:
        h.append(t('html_report.decode_none_note'))
    # v36 (Maintainer 2026-12-23): decode table presents 11110XXr
    # as on the scope (152:Write / 79:Read), so the old
    # registry note explaining the 7-bit interpretation
    # discrepancy is no longer rendered; registry data and
    # backend interpretation are unchanged.

    # Appendix: worst-instance details -------------------------------------
    h.append(t('html_report.appendix'))
    h.append(t('html_report.worst_instance_details'))
    h.append(t('html_report.appendix_worst_intro'))
    ordered = (
        [i for i in chosen if smbus_stretch.verdict_of(
            results[i]) in (smbus_stretch.FAIL,
                            smbus_stretch.TIMEOUT_EVENT)]
        + [i for i in chosen if smbus_stretch.verdict_of(
            results[i]) == smbus_stretch.INDETERMINATE]
        + [i for i in chosen if smbus_stretch.verdict_of(
            results[i]) not in (
                smbus_stretch.FAIL, smbus_stretch.TIMEOUT_EVENT,
                smbus_stretch.INDETERMINATE)])
    for item in ordered:
        r, it = results[item], items[item]
        h.append('<section class="detail" id="%s">' % _anchor_id(item))
        h.append("<h3>%s — %s</h3>"
                 % (_esc(item), _verdict_text(r)))
        h.append("<ul>")
        lo_lim, hi_lim = _limits(item, results, items)
        h.append(t('html_report.pass_limits_line')
                 % _esc(_pass_limits_text(lo_lim, hi_lim, it["unit"])))
        if item in modified:
            import spec_profiles as _sp
            h.append(t('html_report.modified_note_line')
                     % _esc(_sp.modified_note(item, modified[item],
                                              it["unit"])))
        if r["value"] is None:
            h.append(t('html_report.measured_value_n_a'))
            h.append("<li>%s</li>" % _esc(_na_prompt(item, results, registry)))
        else:
            h.append(t('html_report.measured_value_s_s_margin_s_s')
                     % (_esc(_fmt_num(r["value"], it["unit"])),
                        _esc(_disp_unit(it["unit"])),
                        _esc(_fmt_num(r["margin"], it["unit"])),
                        _esc(_disp_unit(it["unit"]))))
            if smbus_stretch.verdict_of(r) == smbus_stretch.FAIL:
                reason = _fail_reason(r["value"], lo_lim, hi_lim,
                                      it["unit"])
                if reason:
                    h.append(t('html_report.fail_reason_s')
                             % _esc(reason))
            if r.get("combined_ext_ms") is not None:
                h.append(t('html_report.stretch_detail_line') % (
                    _esc(_fmt_num(r["combined_ext_ms"], "ms")),
                    _esc(_fmt_num(r.get("ext_est_ms"), "ms")),
                    _esc(r.get("window") or ""),
                    _esc(r.get("attribution") or "")))
            stretch_note = _stretch_note(item, r, hi_lim)
            if stretch_note:
                h.append("<li>%s</li>" % _esc(stretch_note))
        w = r.get("worst")
        if w is not None and w.get("instance_time_us") is not None:
            h.append(t('html_report.instance_time_3f_s_anchors_3f_3f')
                     % (w["instance_time_us"], w["instance_t_lo_us"],
                        w["instance_t_hi_us"], _esc(w.get("line"))))
        tr = (traceability or {}).get(item, {})
        if tr.get("worst_packet_id") is not None:
            h.append("<li>%s</li>" % _esc(_transaction_trace_text(
                tr, packets_by_id, decode_rows,
                (w or {}).get("instance_time_us"),
                include_rw=bool(live_meta.get(
                    "include_rw_bit")))))
        elif r["value"] is not None:
            h.append(t('html_report.cannot_trace_s')
                     % _esc(_trace_reason_text(tr.get("note"))))
        if item in unc_items:
            unc_text = _unc_detail_text(
                item, unc_items[item], results, items, dt_ns)
            if unc_text:
                h.append(t('html_report.sampling_note_s')
                         % _esc(unc_text))
        h.append("</ul>")
        img = _b64_image((zoom_pngs or {}).get(item))
        if img:
            h.append('<img alt="%s worst zoom" src="data:image/png;'
                     'base64,%s">' % (_esc(item), img))
        h.append(t('html_report.back_to_result_table'))
        h.append("</section>")

    # Appendix: exclusion note (two lines) ---------------------------------
    h.append(t('html_report.exclusion_heading'))
    for line in _exclusion_lines(
            results, included=set(chosen)
            if included_items is not None else None,
            order=order, registry=registry):
        h.append('<p class="note">%s</p>' % _esc(line))
    if is_smbus:
        # Table 2 items explicitly not measured (registry
        # excluded_items): tPOR and tSPIKE, with reasons, so
        # the 14-item table is never read as full Table 2
        # coverage.
        h.append('<p class="note">%s</p>' % _esc(
            t('html_report.smbus_excluded_items_note')))
        h.append('<p class="note">%s</p>' % _esc(
            t('html_report.smbus_timeout_note')))
        # v37.4 (Maintainer 2026-12-29): items that cannot be
        # measured from an oscilloscope waveform are ignored
        # -- the Table 3/4 DC appendix is removed; only the
        # judgement-scope line remains.
        h.append('<p class="note">%s</p>' % _esc(
            t('html_report.smbus_dc_scope_line')))
    # Appendix: statistics (only when supplied) ------------------------------
    if statistics:
        h.append(t('html_report.statistics_summary_across_acquisitions'))
        h.append(t('html_report.statistics_do_not_rewrite_single_acquisition_verdicts'))
        h.append("<table><thead><tr><th>Item</th><th>n</th><th>Mean</th>"
                 "<th>Std</th><th>Min</th><th>Max</th><th>Unit</th>"
                 "</tr></thead><tbody>")
        for item in chosen:
            s = statistics.get(item)
            if s is None:
                continue
            unit = items[item]["unit"]
            std_s = ("%.4g" % s["std"]) if s["std"] is not None else "—"
            h.append("<tr><td>%s</td><td>%d</td><td>%.4g</td><td>%s</td>"
                     "<td>%.4g</td><td>%.4g</td><td>%s</td></tr>"
                     % (_esc(item), s["n"],
                        s["mean"] if s["mean"] is not None else float("nan"),
                        std_s,
                        s["min"] if s["min"] is not None else float("nan"),
                        s["max"] if s["max"] is not None else float("nan"),
                        _esc(_disp_unit(unit))))
        h.append("</tbody></table>")
        if cross_capture_worst:
            h.append(t('html_report.cross_acquisition_worst_smallest_margin'))
            for item in chosen:
                cw = cross_capture_worst.get(item)
                if cw is None:
                    continue
                h.append(t('html_report.cross_capture_worst_line')
                         % (_esc(item), _esc(cw["capture"]),
                            _esc(_fmt_num(cw["value"],
                                          items[item]["unit"])),
                            cw["instance_time_us"] or float("nan"),
                            cw["margin"]))
            h.append("</ul>")

    # Footer -----------------------------------------------------------------
    attached = attached_files if attached_files is not None else \
        _attached_default(name, zoom_pngs,
                          may_differ=bool(unchecked or modified),
                          order=order, registry=registry)
    may_differ = bool(unchecked or modified) or any(
        desc in (ATTACHED_CSV_MAY_DIFFER, ATTACHED_JSON_MAY_DIFFER)
        or "可能不一致" in str(desc) or "may differ" in str(desc)
        for _fname, desc in attached)
    footer_parts = [t('html_report.report_generated_s') % now]
    attached_names = []
    for fname, _desc in attached:
        base = os.path.basename(str(fname))
        if base.endswith(".html") or "_zoom_" in base:
            continue  # this file itself / embedded zoom images
        if base not in attached_names:
            attached_names.append(base)
    if attached_names:
        footer_parts.append(t('html_report.attached_files_s')
                            % t('sep.list').join(attached_names))
    if may_differ:
        footer_parts.append(t('html_report.attached_may_differ_note'))
    footer_parts.append(t('html_report.software_version_s')
                        % SOFTWARE_VERSION)
    h.append("<footer>%s</footer></body></html>"
             % _esc(t('sep.dot').join(footer_parts)))

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(h))
    return out_path
