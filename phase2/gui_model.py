#!/usr/bin/env python3
"""GUI model layer (Phase 2 GUI wiring, 2026-12-14).

Pure logic behind gui_app.py (tkinter): settings validation,
trigger-condition resolution, result-row shaping, waveform-preview
decimation. No tkinter, no SCPI strings, no instrument access —
everything here is unit-testable headless with fake data, which is
how the GUI is verified offline before Maintainer' live probe.

Presentation rules (Maintainer rulings):
  * Instrument list: flat, reachable only, model first
    (discovery.gui_instruments); manual IP is a fallback.
  * Trigger Address/Data: a blank field is NOT written into the
    trigger; both blank -> START condition (2026-12-11 14:16).
  * Results: core rows in registry order; items whose registry
    group declares per-line children (tr/tf) nest them collapsed
    by default, user expands (2026-12-14). Pass/Fail counts are
    over the core items. Mode list, anchors, grouping and lane
    order are registry knowledge (stage 1.2), read via
    i2c_phase1.registry() — no second copy lives here.
  * No internal judgement detail: no exclusion counts/labels
    (e.g. "排除 NACK 460", "(ACK)") in row text; FAIL rows carry a
    plain FAIL reason (violated side + gap); n/a rows carry the
    user prompt (tBUF / tVD status_reason).
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE1 = os.path.join(os.path.dirname(_HERE), "phase1")
for _p in (_HERE, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import i2c_phase1 as p1  # noqa: E402
import smbus_stretch  # noqa: E402
import html_report  # noqa: E402  (per_channel_worst, fail reason)
from i18n import t, translate_text  # noqa: E402
from capability import (unsupported_model_message,  # noqa: E402
                        unverified_notice, verification_status)


def unsupported_model_warning(model):
    """Connect-time warning for an unsupported model (Verifier
    F1-UX): the Chinese refusal text, or None when supported.
    The GUI still shows 已連線 (session open, 中斷 available)
    but must surface this instead of plain success."""
    return unsupported_model_message(model)


def unverified_model_notice(model):
    """「此型號尚未實機驗證」 for a supported-but-unverified
    model, else None. Such models still run (Maintainer
    2026-12-23); GUI/HTML label them instead of blocking."""
    return unverified_notice(model)


def result_unverified_notice(meta):
    """Unverified label for the results page. Re-judged
    against the CURRENT capability table (Verifier L2, v35): an
    old record stamped unverified for a model that has since
    been series-verified (e.g. MDO34) no longer shows the
    label. Unknown models fall back to the recorded status."""
    meta = meta or {}
    current = verification_status(meta.get("model"))
    if current is not None:
        return unverified_notice(meta.get("model"))
    if meta.get("verification_status") == "unverified":
        return t('gui_model.this_model_has_not_yet_been_verified')
    return None

# (label, SCPI condition, uses address field, uses data field)
# Manual p.1638: {STARt|STOP|REPEATstart|ACKMISS|ADDRess|DATa|
# ADDRANDDATA}. Default START (Maintainer GUI ruling).
TRIGGER_CONDITIONS = [
    ("開始條件 START", "STARt", False, False),
    ("停止條件 STOP", "STOP", False, False),
    ("Repeated START (Sr)", "REPEATstart", False, False),
    ("遺失確認 Missing ACK", "ACKMISS", False, False),
    ("位址 Address", "ADDRess", True, False),
    ("資料 Data", "DATa", False, True),
    ("位址＋資料 Address+Data", "ADDRANDDATA", True, True),
]
# zh labels above are the stable identity (stored trigger_label,
# test fixtures); display labels translate at use (v34 i18n).
CONDITION_LABELS = [c[0] for c in TRIGGER_CONDITIONS]


def condition_labels():
    """Trigger-condition display labels in the active language,
    same order as TRIGGER_CONDITIONS."""
    return [translate_text(c[0]) for c in TRIGGER_CONDITIONS]


def condition_label(condition):
    """Display label for one SCPI condition code."""
    for row in TRIGGER_CONDITIONS:
        if row[1] == condition:
            return translate_text(row[0])
    return condition

CAPTURE_WINDOWS_US = (400, 1000, 2000)
# SMBus adds ms-scale long windows: tTIMEOUT is 25-35 ms, so a
# 50/100 ms capture is needed to judge stretch/timeout (v37).
SMBUS_CAPTURE_WINDOWS_US = (400, 1000, 2000, 50000, 100000)

# Protocol selection (v37): I2C (UM10204) or SMBus
# (Specification 3.3.1, fixed thresholds, speed classes).
PROTOCOLS = (("i2c", "I2C"), ("smbus", "SMBus"))
SMBUS_SPEEDS = (("100k", "100 kHz"), ("400k", "400 kHz"),
                ("1M", "1 MHz"))
SMBUS_VIH_VERSIONS = (("current", "1.35 V"), ("legacy", "2.1 V"))
# v37.4 (Maintainer 2026-12-29): items that cannot be measured
# from an oscilloscope waveform are ignored outright -- the
# v37.3 Low/High Power (Table 3/4 DC) class setting and the
# HTML DC appendix are removed. VIH/VIL fixed thresholds
# (the only DC values the judgement uses) stay.


# v37.6 custom capture window range per protocol (us).
CAPTURE_WINDOW_RANGE_US = {"i2c": (100, 10000),
                           "smbus": (100, 200000)}


def capture_window_in_range(protocol, window_us):
    lo, hi = CAPTURE_WINDOW_RANGE_US.get(
        protocol, CAPTURE_WINDOW_RANGE_US["i2c"])
    return (isinstance(window_us, int)
            and not isinstance(window_us, bool)
            and lo <= window_us <= hi)


def title_key(protocol):
    """Window/header title i18n key for the selected protocol
    (v37.2: SMBus mode must not read 'I2C 電氣量測')."""
    return ('gui_app.smbus_electrical_measurement'
            if protocol == "smbus"
            else 'gui_app.i2c_electrical_measurement')

# Channel bandwidth choices (Maintainer 2026-12-23): value -> label.
# "full" (default) = no limit, "20mhz" = limit both channels.
CHANNEL_BANDWIDTHS = (("full", "不限制"), ("20mhz", "20 MHz"))


def bandwidth_label(value):
    return translate_text(
        dict(CHANNEL_BANDWIDTHS).get(value, str(value)))


def modes():
    """Declared mode ids in registry order, including
    shown-but-not-runnable modes (Hs: listed per the layout
    ruling, cannot run — registry runnable=false)."""
    return tuple(p1.declared_modes())


def runnable_modes():
    """Runnable mode ids in registry order."""
    return tuple(p1.runnable_modes())


def __getattr__(name):
    # MODES / RUNNABLE_MODES / LANE_ORDER kept as public names,
    # derived from the registry on first access (PEP 562) so
    # importing this module never requires the registry file.
    if name == "MODES":
        value = modes()
    elif name == "RUNNABLE_MODES":
        value = runnable_modes()
    elif name == "LANE_ORDER":
        value = lane_order()
    else:
        raise AttributeError("module %r has no attribute %r"
                             % (__name__, name))
    globals()[name] = value
    return value


def _threshold_fractions():
    """(low, high) threshold fractions of VDD from the registry
    (ratio mode: 0.3 / 0.7). Multiplication order at call sites
    stays fraction * vdd, bit-identical to the former literals."""
    thr = p1.registry()["thresholds"]
    return (thr["low"]["fraction_of_vdd"],
            thr["high"]["fraction_of_vdd"])


def condition_by_label(label):
    """Resolve a trigger condition by SCPI code, zh identity
    label, or active-language display label (v34: the GUI stores
    the code, so a language switch cannot break the selection;
    zh labels keep working for stored settings/tests)."""
    for row in TRIGGER_CONDITIONS:
        if label in (row[0], row[1]) or \
                label == translate_text(row[0]):
            return row
    raise ValueError("unknown trigger condition label %r" % label)


def parse_address(text):
    """Hex address field -> int, or None when blank. Blank means
    'not written into the trigger' (Maintainer ruling).

    7-bit / 10-bit rule (Maintainer 2026-12-14 16:43): value-driven —
    0x00-0x7F is a 7-bit address (ADDR7), 0x80-0x3FF is a 10-bit
    address (ADDR10). A 10-bit address below 0x80 cannot be
    expressed this way and triggers as 7-bit; documented
    limitation of the single-field UI."""
    s = (text or "").strip()
    if not s:
        return None
    try:
        value = int(s, 16)
    except ValueError:
        raise ValueError(
            t('gui_model.address_must_be_hexadecimal_7_bit_00') % s)
    if not 0 <= value <= 0x3FF:
        raise ValueError(
            t('gui_model.address_range_is_00_3ff_7f_is') % s)
    return value


def parse_address_pattern(text):
    """Wildcard hex address field -> pattern dict, or None
    when blank / no X present (exact values stay on
    parse_address). v37.10, demo guide p.5: hex "1X"
    triggers 0x10-0x1F, "5X" = 0x50-0x5F. Two hex/X digits
    = 7-bit address (first digit 0-7 or X), three = 10-bit
    (first digit 0-3 or X); optional 0x prefix. Returns
    {bits, pattern, display}: pattern is the binary 0/1/X
    mask for ADDRess:VALue (manual p.1638), e.g. "5X" ->
    "101XXXX". Illegal shapes raise ValueError (bilingual)
    -- never silently treated as an exact address."""
    s = (text or "").strip().upper()
    if not s or "X" not in s:
        return None
    body = s[2:] if s.startswith("0X") else s
    if len(body) not in (2, 3) or any(
            c not in "0123456789ABCDEFX" for c in body):
        raise ValueError(
            t('gui_model.address_wildcard_must_be_two_or_three') % text)
    bits = 7 if len(body) == 2 else 10
    first_max = "7" if bits == 7 else "3"
    if body[0] != "X" and body[0] > first_max:
        raise ValueError(
            t('gui_model.address_wildcard_first_digit_out_of_range')
            % (text, first_max))
    # First hex digit carries only the top bits (3 of 7-bit,
    # 2 of 10-bit); X expands to don't-care bits.
    head_bits = 3 if bits == 7 else 2
    parts = []
    for i, c in enumerate(body):
        width = head_bits if i == 0 else 4
        parts.append("X" * width if c == "X"
                     else format(int(c, 16), "0%db" % width))
    return {"bits": bits, "pattern": "".join(parts),
            "display": body}


def split_address(value):
    """Trigger address value -> (address7, address10); exactly
    one is set. Value-driven rule, see parse_address."""
    if value is None:
        return None, None
    return (value, None) if value <= 0x7F else (None, value)


def parse_data(text):
    """Hex data field -> list of byte ints, or None when blank.
    Bytes separated by spaces/commas ("17 3E"); a bare even-length
    hex string ("173E") is split into bytes."""
    s = (text or "").strip()
    if not s:
        return None
    parts = [p for p in s.replace(",", " ").split() if p]
    if len(parts) == 1 and len(parts[0]) > 2:
        token = parts[0][2:] if parts[0].lower().startswith("0x") \
            else parts[0]
        if len(token) % 2:
            raise ValueError(t('gui_model.data_must_be_hexadecimal_bytes_00_ff') % s)
        parts = [token[i:i + 2] for i in range(0, len(token), 2)]
    out = []
    for part in parts:
        try:
            value = int(part, 16)
        except ValueError:
            raise ValueError(t('gui_model.data_must_be_hexadecimal_bytes_00_ff_2') % s)
        if not 0 <= value <= 0xFF:
            raise ValueError(t('gui_model.each_data_byte_must_be_in_range')
                             % s)
        out.append(value)
    return out or None


def resolve_trigger(label, address_text, data_text):
    """Effective trigger from the GUI fields.

    Returns {condition, address7, data, summary}. Blank-field rule:
    a field the condition does not use, or a used field left
    blank, is not written; ADDRANDDATA with one blank downgrades
    to the filled side; nothing filled -> STARt. Raises ValueError
    with a user-facing message on malformed hex."""
    _label, cond, uses_addr, uses_data = condition_by_label(label)
    pattern = (parse_address_pattern(address_text)
               if uses_addr else None)
    address7 = (None if pattern else
                parse_address(address_text) if uses_addr else None)
    has_addr = address7 is not None or pattern is not None
    data = parse_data(data_text) if uses_data else None
    if cond == "ADDRANDDATA":
        if has_addr and data:
            effective = "ADDRANDDATA"
        elif has_addr:
            effective, data = "ADDRess", None
        elif data:
            effective, address7, pattern = "DATa", None, None
        else:
            effective = "STARt"
    elif cond == "ADDRess" and not has_addr:
        effective = "STARt"
    elif cond == "DATa" and not data:
        effective = "STARt"
    else:
        effective = cond
    if effective != cond:
        keep_addr = effective in ("ADDRess", "ADDRANDDATA")
        address7 = address7 if keep_addr else None
        pattern = pattern if keep_addr else None
        data = data if effective in ("DATa", "ADDRANDDATA") else None
    names = {"STARt": "START", "STOP": "STOP",
             "REPEATstart": "Repeated START (Sr)",
             "ACKMISS": "Missing ACK", "ADDRess": "Address",
             "DATa": "Data", "ADDRANDDATA": "Address+Data"}
    addr7, addr10 = split_address(address7)
    summary = names[effective]
    if pattern is not None:
        summary += " " + pattern["display"] + t(
            'gui_model.wildcard_suffix')
    elif addr10 is not None:
        summary += " 0x%03X (10-bit)" % addr10
    elif addr7 is not None:
        summary += " 0x%02X" % addr7
    if data:
        summary += " " + " ".join("%02X" % b for b in data)
    if effective != cond:
        summary += t('gui_model.blank_fields_are_not_written_to_the')
    return {"condition": effective, "address7": addr7,
            "address10": addr10,
            "address_pattern": (pattern["pattern"]
                                if pattern else None),
            "address_pattern_display": (pattern["display"]
                                        if pattern else None),
            "data": data, "summary": summary}


class ConnectionMachine:
    """Instrument connection semantics (Maintainer ruling 2026-12-14
    16:10): picking from the dropdown only selects a target —
    live capture requires pressing 連線 (open VISA session +
    *IDN? confirm); 中斷 is a forced disconnect (close the
    session immediately, aborting a running measurement).
    Offline file mode is unaffected by connection state.

    States: "disconnected" -> "connected" -> "measuring".
    disconnect() from any state lands in "disconnected" and
    reports whether it forced an abort."""

    def __init__(self):
        self.state = "disconnected"
        self.target = None       # selected resource (not connected)
        self.model = None        # IDN model once connected
        self.resource = None     # connected resource

    def select(self, resource):
        """Dropdown pick: target only, never auto-connects.
        Locked while connected (disconnect first to switch)."""
        if self.state != "disconnected":
            raise ValueError(t('gui_model.already_connected_disconnect_before_changing_instrument'))
        self.target = resource

    def connect(self, resource, model):
        if self.state != "disconnected":
            raise ValueError(t('gui_model.already_connected_disconnect_first'))
        if not resource:
            raise ValueError(t('gui_model.select_an_instrument_from_the_drop_down'))
        self.state = "connected"
        self.resource = resource
        self.model = model

    def disconnect(self):
        """Forced disconnect. Returns True if a measurement was
        aborted."""
        forced = self.state == "measuring"
        self.state = "disconnected"
        self.resource = None
        self.model = None
        return forced

    def begin_measure(self, source):
        if source == "live" and self.state != "connected":
            raise ValueError(t('gui_model.select_an_instrument_and_press_connect_before'))
        if self.state == "measuring":
            raise ValueError(t('gui_model.measurement_in_progress'))
        if source == "live":
            self.state = "measuring"

    def end_measure(self):
        if self.state == "measuring":
            self.state = "connected"

    def can_measure(self, source):
        if source != "live":
            return True
        return self.state == "connected"


def apply_discovery_rows(machine, rows, preferred_resource=None,
                         exclude_resources=None):
    """Decide what a completed discovery poll may change (v30).

    Discovery runs async; a poll started while disconnected can
    finish AFTER 連線 succeeded (the search button is disabled
    while connected, but an in-flight poll is not cancelled).
    The old done() then auto-selected rows[0] and
    ConnectionMachine.select raised ValueError out of the
    Tkinter callback (MSO24 acceptance 2026-12-23).

    Returns a decision dict; the GUI applies it verbatim and
    never calls select() on the keep_connected path:
      * disconnected + rows: action "select_first", resource /
        index of the first auto-selectable row (selection only,
        not connected), or of preferred_resource when given
        and listed (manual-IP probe: the instrument the user
        just typed is the one they mean to connect). Rows the
        caller excludes (exclude_resources: a manual-IP row
        whose classification was not ok — refresh path, Verifier
        M1) and rows flagged supported=False (non-Tektronix /
        unsupported model / unidentifiable, see
        instrument_rows) are never auto-selected; they stay
        listed for a deliberate manual pick only.
      * disconnected + no auto-selectable row: action "none",
        resource None.
      * connected/measuring (any rows, incl. empty): action
        "keep_connected" — refresh the list only; the current
        connection and selection stand. index points at the
        connected resource in the new rows, or None when the
        poll no longer lists it (GUI leaves the combobox
        unselected rather than pointing at another instrument).
    """
    if machine.state != "disconnected":
        index = None
        for i, row in enumerate(rows):
            if row.get("resource") == machine.resource:
                index = i
                break
        return {"action": "keep_connected",
                "resource": machine.resource, "index": index}
    if rows:
        if preferred_resource:
            for i, row in enumerate(rows):
                if row.get("resource") == preferred_resource:
                    return {"action": "select_first",
                            "resource": preferred_resource,
                            "index": i}
        excluded = {r.upper() for r in exclude_resources or []
                    if r}
        for i, row in enumerate(rows):
            if (row.get("resource") or "").upper() in excluded:
                continue
            if row.get("supported") is False:
                continue
            return {"action": "select_first",
                    "resource": row["resource"], "index": i}
    return {"action": "none", "resource": None, "index": None}


def classify_manual_host(host, entries):
    """Manual-IP probe outcome -> status + user message (v30).

    entries: discovery entries (full sweep or manual-only);
    the manual candidates are picked out by resource. Both
    LAN paths were probed (HiSLIP + VXI-11). Statuses:
      ok            supported Tektronix answered; message
                    names model / interface(s) / serial, and
                    preferred_resource is the row to select
                    (HiSLIP first, the candidate order).
      unreachable   neither path answered.
      not_tektronix something answered, but not Tektronix
                    (or an unidentifiable reply).
      unsupported   Tektronix, but a model with no capability
                    entry (same wording as connect-time).
    Reachable entries join the list under the existing
    reachable-only rule either way; the message is what must
    never be silent. manual_resources names both probed
    candidate resources so the refresh path can keep a non-ok
    manual row out of auto-selection (Verifier M1) while it stays
    listed. No exception text / internal detail is shown to
    the customer."""
    import discovery
    host = (host or "").strip()
    try:
        candidates = discovery.host_candidates(host)
    except ValueError:
        return {"status": "invalid", "preferred_resource": None,
                "manual_resources": [],
                "message": t('gui_model.invalid_manual_ip_format_enter_an_ip')}
    by_resource = {e.get("resource"): e for e in entries or []}
    manual = [by_resource[r] for r in candidates
              if r in by_resource]
    reachable = [e for e in manual if e.get("reachable")]
    if not reachable:
        return {"status": "unreachable",
                "preferred_resource": None,
                "manual_resources": list(candidates),
                "message": t('gui_model.manual_ip_s_unreachable_check_the_ip') % host}
    tek = [e for e in reachable
           if (e.get("vendor") or "").upper()
           .startswith("TEKTRONIX")]
    supported = [e for e in tek
                 if not unsupported_model_warning(e.get("model"))]
    if supported:
        first = supported[0]
        interfaces = t('sep.slash').join(e["interface"] for e in supported)
        message = t('gui_model.added_to_list_s_s') % (first["model"],
                                          interfaces)
        if first.get("serial"):
            message += t('gui_model.serial_s') % first["serial"]
        message += t('fmt.paren_close')
        return {"status": "ok",
                "preferred_resource": first["resource"],
                "manual_resources": list(candidates),
                "message": message}
    if tek:
        first = tek[0]
        return {"status": "unsupported",
                "preferred_resource": None,
                "manual_resources": list(candidates),
                "message": t('gui_model.manual_ip_s_is_s_s_s')
                           % (host, first.get("model"),
                              first["interface"],
                              unsupported_model_warning(
                                  first.get("model")))}
    first = reachable[0]
    who = " ".join(x for x in (first.get("vendor"),
                               first.get("model")) if x)
    return {"status": "not_tektronix",
            "preferred_resource": None,
            "manual_resources": list(candidates),
            "message": t('gui_model.manual_ip_s_did_not_reach_a')
                       % (host, t('fmt.paren') % who if who else "")}


def capture_window_warning_text(live_meta):
    """User-facing dt-degradation warning from
    live_meta["capture_window"], or None (v30).

    A scope whose record-length cap is below the selected
    window's target (e.g. MSO24 cap 500000 < 625000 for
    400 µs) still measures, at a coarser dt — that must be
    visible in the GUI, not only in live_meta/stdout. Text is
    built from the ACTUAL readbacks recorded at fetch time
    (actual_record_length / actual_dt_ns vs the targets), so
    400 µs / 1 ms / 2 ms on any model read truthfully without
    hard-coding a model table."""
    cw = (live_meta or {}).get("capture_window") or {}
    if not cw.get("degraded"):
        return None
    window = _window_label(cw.get("requested_window_us") or 400)
    actual_rl = cw.get("actual_record_length")
    target_rl = cw.get("target_record_length")
    actual_dt = cw.get("actual_dt_ns")
    target_dt = cw.get("target_dt_ns")
    parts = [t('gui_model.capture_window_s_the_instrument_record_length') % window]
    if actual_rl is not None and target_rl:
        parts.append(t('gui_model.actual_d_points_target_d_points')
                     % (actual_rl, target_rl))
    if actual_dt is not None:
        dt_text = t('gui_model.actual_dt_3g_ns') % float(actual_dt)
        if target_dt:
            dt_text += t('gui_model.target_3g_ns') % float(target_dt)
        parts.append(dt_text)
    return t('sep.semicolon').join(parts) + t('gui_model.measurement_proceeds')


class MeasurementSettings:
    """Settings-page model; maps onto run_live / Stage1Flow."""

    def __init__(self):
        self.source = "live"          # "live" | "offline"
        self.resource = None          # selected VISA resource
        self.connected = False        # 連線 pressed + IDN confirmed
        self.manual_host = ""         # fallback IP/host text
        self.file_path = ""           # offline file (merged CSV or CH1)
        self.file_path2 = ""          # paired CH2 file (single-channel formats)
        self.window_us = 400
        self.channel_bandwidth = "full"  # "full" | "20mhz"
        self.mode = "Fm"
        self.protocol = "i2c"        # "i2c" | "smbus" (v37)
        self.smbus_speed = "400k"     # 100k | 400k | 1M
        self.smbus_vih = "current"    # current 1.35V | legacy 2.1V
        # v37.15 attribution premise declaration (full-speed
        # counterpart + sole target). Session-only, never
        # persisted: every launch starts undeclared so an
        # over-limit combined extension cannot silently Fail
        # a device on a forgotten declaration.
        self.smbus_attribution_premise = False
        # v37.2: opt-in offline level normalization for files
        # whose stored levels never cross the judgement
        # thresholds (offset/scale-shifted reference WFM).
        self.offline_normalize_levels = False
        # v37.6 opt-ins, both default off, persisted.
        self.save_waveform_csv = False
        self.hislip2_enabled = False
        self.decode_tree_legacy = False  # v37.8 flag
        # v37.10 Include R/W bit address display (app note
        # p.4): False = 50:Write, True = A0/A1.
        self.include_rw_bit = False
        self.vdd = 5.0
        self.trigger_label = CONDITION_LABELS[0]
        self.address_text = ""
        self.data_text = ""

    @property
    def measure_mode(self):
        """Mode id handed to the pack: I2C Sm/Fm/Fm+, or the
        SMBus speed class."""
        return self.smbus_speed if self.protocol == "smbus" \
            else self.mode

    @property
    def vih_v(self):
        """SMBus VIH volts for the selected version, else None."""
        if self.protocol != "smbus":
            return None
        return 2.1 if self.smbus_vih == "legacy" else 1.35

    @property
    def vil(self):
        if self.protocol == "smbus":
            return 0.8
        return _threshold_fractions()[0] * self.vdd

    @property
    def vih(self):
        if self.protocol == "smbus":
            return self.vih_v
        return _threshold_fractions()[1] * self.vdd

    @property
    def bandwidth_enabled(self):
        """Bandwidth limit applies to live capture only; offline
        greys it out but keeps the chosen value (same convention
        as trigger settings)."""
        return self.source == "live"

    @property
    def trigger_enabled(self):
        """Trigger settings only apply to live capture; offline
        greys them out but keeps the entered values."""
        return self.source == "live"

    def validate(self):
        """User-facing error strings; empty list = runnable."""
        errors = []
        if self.source == "live":
            if not self.connected:
                errors.append(t('gui_model.select_an_instrument_and_press_connect_before'))
            elif not self.resource and not self.manual_host.strip():
                errors.append(t('gui_model.connect_an_instrument_first_or_enter_a'))
            try:
                resolve_trigger(self.trigger_label,
                                self.address_text, self.data_text)
            except ValueError as e:
                errors.append(str(e))
        else:
            if not self.file_path:
                errors.append(t('gui_model.select_an_offline_waveform_file'))
            elif not os.path.isfile(self.file_path):
                errors.append(t('gui_model.offline_waveform_file_does_not_exist_s') % self.file_path)
            elif self.file_path2 and \
                    not os.path.isfile(self.file_path2):
                errors.append(t('gui_model.paired_offline_waveform_file_does_not_exist')
                              % self.file_path2)
        if self.protocol not in dict(PROTOCOLS):
            errors.append(t('gui_model.unknown_protocol_s')
                          % self.protocol)
        if not capture_window_in_range(self.protocol,
                                       self.window_us):
            errors.append(
                t('gui_model.capture_window_range_smbus')
                if self.protocol == "smbus" else
                t('gui_model.capture_window_range_i2c'))
        if self.channel_bandwidth not in dict(CHANNEL_BANDWIDTHS):
            errors.append(t('gui_model.channel_bandwidth_must_be_no_limit_20'))
        if self.protocol == "smbus":
            if self.smbus_speed not in dict(SMBUS_SPEEDS):
                errors.append(
                    t('gui_model.unknown_smbus_speed_class_s')
                    % self.smbus_speed)
            if self.smbus_vih not in dict(SMBUS_VIH_VERSIONS):
                errors.append(
                    t('gui_model.unknown_smbus_vih_version_s')
                    % self.smbus_vih)
        else:
            try:
                declared, runnable = modes(), runnable_modes()
            except (OSError, ValueError) as e:
                errors.append(str(e))
            else:
                if self.mode not in declared:
                    errors.append(t('gui_model.unknown_speed_mode_s') % self.mode)
                elif self.mode not in runnable:
                    errors.append(
                        t('gui_model.s_mode_limits_are_not_yet_included')
                        % (self.mode, self.mode))
            if not (isinstance(self.vdd, (int, float))
                    and 0.5 <= self.vdd <= 5.5):
                errors.append(t('gui_model.vdd_must_be_between_0_5_and'))
        return errors

    def trigger(self):
        return resolve_trigger(self.trigger_label,
                               self.address_text, self.data_text)

    def summary_lines(self):
        if self.source == "live":
            src = t('gui_app.live_capture')
        elif self.file_path2:
            src = t('gui_model.offline_files_s_s') % (
                os.path.basename(self.file_path),
                os.path.basename(self.file_path2))
        else:
            src = t('gui_model.offline_file_s') % os.path.basename(self.file_path)
        if self.protocol == "smbus":
            proto_line = (
                t('gui_model.protocol_smbus_speed_s_vih_2f_v')
                % (dict(SMBUS_SPEEDS).get(self.smbus_speed,
                                          self.smbus_speed),
                   self.vih))
        else:
            proto_line = (
                t('gui_model.protocol_i2c_mode_s_vdd_2f_v')
                % (self.mode, self.vdd, self.vil, self.vih))
        lines = [t('gui_model.source_s') % src, proto_line]
        if self.protocol == "smbus":
            lines.append(t(
                'gui_model.smbus_attribution_declared'
                if self.smbus_attribution_premise
                else 'gui_model.smbus_attribution_undeclared'))
        if self.source == "live":
            lines.append(t('gui_model.capture_time_s') % _window_label(self.window_us))
            lines.append(t('gui_model.channel_bandwidth_s')
                         % bandwidth_label(self.channel_bandwidth))
            lines.append(t('gui_model.trigger_s') % self.trigger()["summary"])
        return lines


def result_summary_lines(meta, settings=None):
    """Results-page source line from the *result's* meta
    (v37.2): protocol/parameters as measured, never the
    currently selected settings -- switching protocol after
    measuring must not relabel the result (SMBus result
    showing 'I2C Fm VDD' or vice versa). Falls back to the
    settings summary when meta carries no protocol."""
    meta = meta or {}
    protocol = meta.get("protocol")
    if protocol not in ("i2c", "smbus"):
        return settings.summary_lines() if settings else []
    src = meta.get("source") or ""
    if src:
        # meta source was composed in the language active at
        # measurement time; re-render in the active language.
        src = translate_text(src)
    lines = [t('gui_model.source_s') % src] if src else []
    if protocol == "smbus":
        speed = meta.get("smbus_speed") or meta.get("mode") or ""
        vih = 2.1 if meta.get("smbus_vih") == "legacy" else 1.35
        lines.append(
            t('gui_model.protocol_smbus_speed_s_vih_2f_v')
            % (dict(SMBUS_SPEEDS).get(speed, speed), vih))
        lines.append(t(
            'gui_model.smbus_attribution_declared'
            if meta.get("smbus_attribution_premise")
            else 'gui_model.smbus_attribution_undeclared'))
    else:
        vdd = float(meta.get("vdd") or 5.0)
        lines.append(
            t('gui_model.protocol_i2c_mode_s_vdd_2f_v')
            % (meta.get("mode") or "", vdd,
               0.3 * vdd, 0.7 * vdd))
    if meta.get("window_us"):
        lines.append(t('gui_model.capture_time_s')
                     % _window_label(int(meta["window_us"])))
    bw = meta.get("channel_bandwidth")
    if isinstance(bw, dict) and bw.get("requested") not in (
            None, "offline"):
        lines.append(t('gui_model.channel_bandwidth_s')
                     % bandwidth_label(bw["requested"]))
    if meta.get("trigger_summary"):
        lines.append(t('gui_model.trigger_s')
                     % meta["trigger_summary"])
    return lines


def _window_label(window_us):
    fixed = {400: "400 µs", 1000: "1 ms", 2000: "2 ms",
             50000: "50 ms", 100000: "100 ms"}
    if window_us in fixed:
        return fixed[window_us]
    if window_us >= 1000 and window_us % 1000 == 0:
        return "%d ms" % (window_us // 1000)
    return "%d µs" % window_us


def window_label(window_us):
    return _window_label(int(window_us))


# v37.11 settings three-step layout helpers (Maintainer 2026-12-30).
# Pure presentation logic: initial window geometry and the
# bottom summary bar text. No measurement/judgement change.
def initial_window_geometry(screen_w, screen_h, persisted=None):
    """(width, height, x, y) for the main window.

    First run: near-fullscreen on a 1920x1080 baseline, fitted
    to the usable screen area (small screens shrink, never
    below the 1100x700 minimum the scroll pages guarantee).
    A remembered size/position (settings.json window_*) wins,
    clamped so the window stays reachable on this screen."""
    persisted = persisted or {}
    sw = max(int(screen_w or 1920), 1100)
    sh = max(int(screen_h or 1080), 700)
    w = int(persisted.get("window_width") or 0)
    h = int(persisted.get("window_height") or 0)
    if w >= 1100 and h >= 700:
        w = min(w, sw)
        h = min(h, sh)
        x = int(persisted.get("window_x") or 0)
        y = int(persisted.get("window_y") or 0)
        x = min(max(x, 0), max(sw - 200, 0))
        y = min(max(y, 0), max(sh - 120, 0))
        return w, h, x, y
    w = max(1100, min(1920, sw - 40))
    h = max(700, min(1080, sh - 80))
    return w, h, max((sw - w) // 2, 0), max((sh - h) // 2, 0)


def build_settings_summary(source, protocol, mode, vdd_text,
                           smbus_speed, smbus_vih,
                           trigger_summary, window_us,
                           connected, model=None,
                           file_name="", spec_label="",
                           trigger_error=""):
    """Bottom summary bar: (summary_text, missing_text).

    Follows every settings choice -- source, protocol +
    mode/speed class + VDD/VIH, spec, trigger, capture window,
    connection state. missing_text is "" when ready, else the
    first thing still needed (connection / file / fix)."""
    parts = [t('gui_app.live_capture') if source == "live"
             else t('gui_app.import_file')]
    if protocol == "smbus":
        speed = dict(SMBUS_SPEEDS).get(smbus_speed, smbus_speed)
        vih = 2.1 if smbus_vih == "legacy" else 1.35
        parts.append("SMBus %s" % speed)
        parts.append("VIH %.2f V" % vih)
    else:
        parts.append("I2C %s" % mode)
        parts.append("VDD %s V" % (str(vdd_text).strip() or "?"))
    if spec_label:
        parts.append(t('gui_app.summary_spec_s') % spec_label)
    if trigger_summary:
        parts.append(trigger_summary)
    try:
        parts.append(window_label(int(window_us)))
    except (TypeError, ValueError):
        parts.append("%s µs" % window_us)
    if source == "live":
        parts.append(t('gui_app.s_connected') % (model or "")
                     if connected else t('gui_app.not_connected'))
    elif file_name:
        parts.append(file_name)
    missing = ""
    if trigger_error:
        missing = t('gui_app.summary_missing_fix') % trigger_error
    elif source == "live" and not connected:
        missing = t('gui_app.summary_missing_connect')
    elif source != "live" and not file_name:
        missing = t('gui_app.summary_missing_file')
    return " · ".join(p for p in parts if p), missing


def instrument_rows(entries):
    """discovery entries -> GUI list rows (flat, reachable only,
    model first, interface labelled). Uses gui_instruments().

    Reachable-but-unusable rows stay listed (existing rule;
    Maintainer may still rule them out of the list) but are marked
    so they cannot be mistaken for a connectable scope (Verifier
    M1): non-Tektronix / unidentifiable replies carry
    （非 Tektronix）, Tektronix models with no capability entry
    carry （尚未支援）. supported=False on both kinds keeps
    apply_discovery_rows from auto-selecting them; a deliberate
    dropdown pick is still possible and connect-time wording
    applies as before."""
    import discovery
    rows = []
    for e in discovery.gui_instruments(entries):
        label = t('fmt.paren_pair') % (e.get("model") or t('gui_app.instrument'),
                              e.get("interface") or "")
        vendor = e.get("vendor") or ""
        if not vendor.upper().startswith("TEKTRONIX"):
            label += t('gui_model.not_tektronix')
            supported = False
        elif unsupported_model_warning(e.get("model")):
            label += t('gui_model.not_supported')
            supported = False
        else:
            supported = True
            if unverified_model_notice(e.get("model")):
                # Runnable, auto-selectable, but labelled.
                label += t('gui_model.not_yet_verified_on_real_hardware')
        rows.append({"label": label, "resource": e["resource"],
                     "model": e.get("model"),
                     "vendor": e.get("vendor"),
                     "supported": supported,
                     "interface": e.get("interface"),
                     "protocol": e.get("protocol"),
                     "hislip_expected": e.get("hislip_expected"),
                     "serial": e.get("serial")})
    return rows


def _fmt(value, unit):
    return p1.fmt_value(value, unit)


def display_unit(unit):
    """Presentation unit symbol (v37.9): internal unit stays
    "us" (registry/formatting keys), display is µs everywhere
    (GUI/HTML/CSV)."""
    return "µs" if unit == "us" else unit


def stretch_verdict_note(item, result, limit):
    """Bilingual grading explanation for a stretch/timeout
    row (v37.15), or None for other items / NA rows (the
    n/a prompt covers those).  Dual values ride in the
    result record; this only words them."""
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
    reason = result.get("verdict_reason")
    if verdict == smbus_stretch.PASS:
        return t('gui_model.stretch_note_pass') % (
            combined, est, window)
    if reason == "critical_band":
        return t('gui_model.stretch_note_critical') % (
            combined, est, limit,
            result.get("band_ms") or 0.0, window)
    if verdict == smbus_stretch.FAIL:
        return t('gui_model.stretch_note_declared') % (
            combined, est, limit, window,
            result.get("attribution") or "")
    return t('gui_model.stretch_note_unattributed') % (
        combined, est, limit, window)



class _LazyRow(dict):
    """Result row whose "instances" list materializes on first
    access (v37.17: building navigable instances for every
    item -- ~190k dicts on a 311-packet SMBus capture -- on
    every render dominated results_render; only the selected
    row is ever navigated)."""
    def __getitem__(self, key):
        if key == "instances" and dict.get(self, "_lazy") is not None:
            result, line = dict.pop(self, "_lazy")
            dict.__setitem__(self, "instances",
                             _instances(result, line=line))
        return dict.__getitem__(self, key)


def result_rows(results, items, mode, modified=None,
                order=None, registry=None):
    """Core rows in registry order; grouped items carry nested
    per-channel children (collapsed by default in the GUI).
    Row text never carries internal exclusion labels.

    modified (v28): spec_profiles.modified_map() for the active
    custom spec, or None under the original. A modified Min/Max
    cell text carries the ＊ mark and the row flags
    min_modified/max_modified so the GUI can colour it; the
    numeric limits themselves come from the re-judged results
    (min_lim/max_lim), never from a second copy here."""
    per_channel = html_report.per_channel_worst(
        results, items, order=order, registry=registry)
    rows = []
    for item in (order if order is not None else p1.item_order()):
        r = results[item]
        it = items[item]
        lo, hi = html_report._limits(item, results, items)
        mod = (modified or {}).get(item) or {}
        value = r.get("value")
        verdict = smbus_stretch.verdict_of(r)
        passed = (smbus_stretch.pass_flag(verdict)
                  if value is not None else None)
        row = {
            "item": item, "label": item,
            "parameter": it.get("parameter", ""),
            "mode": mode,
            # v37.3: spec display range (tTIMEOUT 25-35 ms)
            # overrides the judge-limit text when declared and
            # not custom-modified; judgement uses lo/hi.
            "min": p1.fmt_limit(
                it.get("display_min", lo)
                if not mod.get("min_modified") else lo,
                it["unit"]) + (
                t('fmt.modified_mark') if mod.get("min_modified") else ""),
            "max": p1.fmt_limit(
                it.get("display_max", hi)
                if not mod.get("max_modified") else hi,
                it["unit"]) + (
                t('fmt.modified_mark') if mod.get("max_modified") else ""),
            "min_raw": lo, "max_raw": hi,
            "min_modified": bool(mod.get("min_modified")),
            "max_modified": bool(mod.get("max_modified")),
            "value": _fmt(value, it["unit"]),
            "value_raw": value,
            "margin": _fmt(r.get("margin"), it["unit"]),
            "margin_raw": r.get("margin"),
            "unit": it["unit"],
            "pass": passed,
            "verdict": verdict,
            "pass_text": smbus_stretch.verdict_text(verdict),
            "verdict_note": stretch_verdict_note(item, r, hi),
            "combined_ext_ms": r.get("combined_ext_ms"),
            "ext_est_ms": r.get("ext_est_ms"),
            "window": r.get("window"),
            "attribution": r.get("attribution"),
            # A declared-premise stretch Fail keeps the plain
            # FAIL reason; Indeterminate / Timeout event are
            # worded by verdict_note, never as a device Fail.
            "fail_reason": (html_report._fail_reason(
                value, lo, hi, it["unit"])
                if verdict == smbus_stretch.FAIL else None),
            # status_reason is registry/engine copy (frozen zh);
            # translate at this presentation boundary (v34).
            "na_prompt": (translate_text(r.get("status_reason"))
                          if value is None else None),
            "n": r.get("n"),
            "instances": [],
            "_lazy": (r, None),
            "children": [],
        }
        row = _LazyRow(row)
        entry = None
        if registry is not None:
            import registry_loader
            entry = registry_loader.registry_item(registry, item)
        else:
            entry = p1.registry_item(item)
        group = (entry or {}).get("group")
        if group:
            for line in group["children_per_line"]:
                pc = per_channel["%s(%s)" % (item, line)]
                row["children"].append(_LazyRow({
                    "item": item, "label": pc["label"],
                    "parameter": it.get("parameter", ""),
                    "mode": mode,
                    "min": row["min"], "max": row["max"],
                    "min_raw": lo, "max_raw": hi,
                    "min_modified": row["min_modified"],
                    "max_modified": row["max_modified"],
                    "value": _fmt(pc["value"], it["unit"]),
                    "value_raw": pc["value"],
                    "margin": _fmt(pc["margin"], it["unit"]),
                    "margin_raw": pc["margin"],
                    "unit": it["unit"],
                    "pass": pc["pass"],
                    "verdict": smbus_stretch.verdict_of(pc),
                    "pass_text": smbus_stretch.verdict_text(
                        smbus_stretch.verdict_of(pc)),
                    "verdict_note": None,
                    "fail_reason": (html_report._fail_reason(
                        pc["value"], lo, hi, it["unit"])
                        if pc["pass"] is False else None),
                    "na_prompt": translate_text(pc.get("na_reason")),
                    "n": pc["n"],
                    "instances": [],
                    "_lazy": (r, line),
                    "children": [],
                }))
        rows.append(row)
    return rows



def margin_percent(row):
    """Margin as % of the nearer limit (v37.12 presentation
    only; judgement unchanged). margin is the signed distance
    to the nearer limit, so the denominator is that limit:
    below/at the min side -> |min|, above -> |max|; a zero or
    missing nearer limit falls back to |value|, then None.
    Negative = Fail side. Display rounding never changes the
    verdict (the row's pass flag is authoritative)."""
    margin = row.get("margin_raw")
    value = row.get("value_raw")
    if margin is None or value is None:
        return None
    lo, hi = row.get("min_raw"), row.get("max_raw")
    nearer = None
    if lo is not None and hi is not None:
        nearer = lo if (value - lo) <= (hi - value) else hi
    elif lo is not None:
        nearer = lo
    elif hi is not None:
        nearer = hi
    if not nearer:
        # A zero nearer limit (tHD;DAT min 0) has no meaningful
        # percentage -- show —, never a fabricated +100%.
        return None
    denom = abs(nearer)
    return 100.0 * float(margin) / denom


def margin_percent_text(row):
    pct = margin_percent(row)
    if pct is None:
        return "—"
    if pct > 999:
        return ">+999%"
    if pct < -999:
        return "<-999%"
    return "%+.1f%%" % pct


def limit_text(row):
    """Combined limit cell (v37.12): "≥ min · ≤ max unit";
    a missing side is omitted, both missing -> "—". The
    min/max texts already carry the custom-spec ＊ mark."""
    parts = []
    if row.get("min_raw") is not None:
        parts.append("≥ " + row["min"])
    if row.get("max_raw") is not None:
        parts.append("≤ " + row["max"])
    if not parts:
        return "—"
    return " · ".join(parts) + " " + display_unit(row["unit"])


def _row_verdict(row):
    verdict = row.get("verdict")
    if verdict in smbus_stretch.VERDICTS:
        return verdict
    return smbus_stretch.verdict_of(row)


def sort_result_rows(rows):
    """Fail / Timeout event first, then Indeterminate, Pass,
    n/a (v37.12 order, v37.15 states); registry order is
    kept inside each group (stable sort). Children stay
    attached to their parent row."""
    rank = {smbus_stretch.FAIL: 0,
            smbus_stretch.TIMEOUT_EVENT: 0,
            smbus_stretch.INDETERMINATE: 1,
            smbus_stretch.PASS: 2,
            smbus_stretch.NA: 3}
    return sorted(rows, key=lambda r: rank[_row_verdict(r)])


def filter_result_rows(rows, fail_only=False):
    """全部 / 只看 Fail (v37.12). Fail-only keeps the rows
    that fail the overall verdict (Fail + Timeout event,
    v37.15) with their children; everything else is hidden,
    never re-judged. Indeterminate is not a Fail and stays
    hidden under this filter."""
    if not fail_only:
        return list(rows)
    return [r for r in rows if _row_verdict(r) in (
        smbus_stretch.FAIL, smbus_stretch.TIMEOUT_EVENT)]


def _instances(result, line=None):
    """Navigable instances for one row: time-ordered, each with
    its value; worst flagged. Excluded instances (stretching,
    NACK, fragments) stay out of navigation — the GUI shows the
    judged pool only, without exclusion labels."""
    detail = result.get("instance_detail") or []
    out = []
    for d in detail:
        if d.get("value") is None:
            continue
        if line is not None and d.get("line") != line:
            continue
        if d.get("fragment") or d.get("excluded_from_report") \
                or d.get("excluded_from_fscl_report") \
                or d.get("excluded_from_fsmb_report") \
                or d.get("excluded_from_tvddat_report") \
                or d.get("excluded_from_tvdack_report"):
            continue
        t_us = d.get("t_us", d.get("instance_time_us"))
        if t_us is None:
            t0, t1 = d.get("t0_us"), d.get("t1_us")
            t_us = ((t0 + t1) / 2.0 if t0 is not None
                    and t1 is not None else t0)
        if t_us is None:
            continue
        out.append({"t_us": float(t_us), "value": float(d["value"]),
                    "t0_us": (float(d["t0_us"])
                              if d.get("t0_us") is not None else None),
                    "t1_us": (float(d["t1_us"])
                              if d.get("t1_us") is not None else None),
                    "line": d.get("line")})
    out.sort(key=lambda x: x["t_us"])
    worst = result.get("worst") or {}
    worst_t = worst.get("instance_time_us", worst.get("t_us"))
    if out and worst_t is not None:
        nearest = min(range(len(out)),
                      key=lambda i: abs(out[i]["t_us"] - worst_t))
        out[nearest]["worst"] = True
    return out


def counts(rows, included=None):
    """Legacy (n_pass, n_fail, rest) over the core rows.
    Timeout event counts with Fail (its pass flag is False);
    Indeterminate falls in the rest bucket here -- use
    verdict_counts() / overall_verdict() for the v37.15
    five-state banner. included (v28 export selection)
    restricts the count to those items."""
    if included is not None:
        chosen = set(included)
        rows = [r for r in rows if r["item"] in chosen]
    n_pass = sum(1 for r in rows if r["pass"] is True)
    n_fail = sum(1 for r in rows if r["pass"] is False)
    return n_pass, n_fail, len(rows) - n_pass - n_fail


def verdict_counts(rows, included=None):
    """{verdict: count} over core rows (v37.15)."""
    if included is not None:
        chosen = set(included)
        rows = [r for r in rows if r["item"] in chosen]
    return smbus_stretch.verdict_counts(
        [_row_verdict(r) for r in rows])


def overall_verdict(rows, included=None):
    """Overall verdict enum over core rows (v37.15 rules in
    smbus_stretch.overall_verdict). Non-required rows are
    never in `rows`, so they cannot affect it."""
    if included is not None:
        chosen = set(included)
        rows = [r for r in rows if r["item"] in chosen]
    return smbus_stretch.overall_verdict(
        [_row_verdict(r) for r in rows])


def zoom_window(item, inst, t_min_us, t_max_us, registry=None):
    """Zoom view (us) centred on one instance, same window logic
    as the HTML zoom figures (p1.plot_worst_zoom): edge items +-0.6 us
    around the edge; other items cover the anchor interval plus
    padding (30% of span, 1..50 us). Clamped to the capture."""
    t0, t1 = inst.get("t0_us"), inst.get("t1_us")
    tx = inst["t_us"]
    if registry is not None:
        import registry_loader
        entry = registry_loader.registry_item(registry, item) or {}
    else:
        entry = p1.registry_item(item) or {}
    if entry.get("kind") == "edge_interval":
        half = 0.6
    else:
        span = (abs(t1 - t0) if t0 is not None and t1 is not None
                else 0.0)
        half = min(max(0.3 * span, 1.0), 50.0) + span / 2.0
    return (max(t_min_us, tx - half), min(t_max_us, tx + half))


# Voltage-axis limits (v31, Maintainer 2026-12-23): one shared rule
# in i2c_phase1.voltage_axis_limits for every waveform view --
# HTML overview, worst-zoom/PNG export and this GUI preview --
# so a trace outside the old fixed -0.5..5.75 V range (MSO24
# SDA at -0.45..5.7 V) is never clipped over screen.
voltage_axis_limits = p1.voltage_axis_limits


def preview_voltage_limits(scl, sda, vdd, thresholds=None):
    """Per-lane (lo, hi) voltage limits for the GUI preview,
    from the FULL capture (not the zoom window, so the scale
    does not jump while panning/zooming): {"SCL": (lo, hi),
    "SDA": (lo, hi)}, VIL/VIH lines and VDD always inside."""
    import numpy as np
    out = {}
    for line, data in (("SCL", scl), ("SDA", sda)):
        arr = np.asarray(data, dtype=float)
        if len(arr):
            vmin, vmax = float(np.min(arr)), float(np.max(arr))
        else:
            vmin, vmax = 0.0, float(vdd)
        out[line] = voltage_axis_limits(
            vmin, vmax, vdd=vdd,
            thresholds=(thresholds if thresholds is not None
                        else (0.3 * vdd, 0.7 * vdd)))
    return out


def decimate_preview(t, scl, sda, max_points=4000,
                     t_lo_us=None, t_hi_us=None):
    """Min/max envelope decimation for the waveform preview:
    at most max_points (t_us, scl_lo, scl_hi, sda_lo, sda_hi)
    buckets so narrow edges survive downsampling. Optional
    t_lo_us/t_hi_us restrict to the zoom window first, so a
    zoomed view keeps full resolution on the instance."""
    import numpy as np
    t = np.asarray(t, dtype=float)
    scl = np.asarray(scl, dtype=float)
    sda = np.asarray(sda, dtype=float)
    if t_lo_us is not None or t_hi_us is not None:
        lo = -np.inf if t_lo_us is None else t_lo_us * 1e-6
        hi = np.inf if t_hi_us is None else t_hi_us * 1e-6
        keep = (t >= lo) & (t <= hi)
        t, scl, sda = t[keep], scl[keep], sda[keep]
    n = len(t)
    if n == 0:
        return []
    bucket = max(1, int(np.ceil(n / float(max_points))))
    out = []
    for start in range(0, n, bucket):
        end = min(n, start + bucket)
        out.append((float(t[start]) * 1e6,
                    float(np.min(scl[start:end])),
                    float(np.max(scl[start:end])),
                    float(np.min(sda[start:end])),
                    float(np.max(sda[start:end]))))
    return out


# ---------------------------------------------------------- anchors
# Anchor spec per item comes from the registry (stage 1.2):
# signal / edge / threshold per anchor, start then end. frac is
# the registry threshold fraction (low/high); the worse-of
# threshold (tVD SDA-valid: falling @low or rising @high) maps
# to frac None and the GUI resolves it by sampling SDA at the
# anchor time and snapping to the nearer threshold, so the
# marker always sits ON VIH/VIL (Maintainer 2026-12-14 16:41).
_ANCHOR_DIR = {"rising": "↑", "falling": "↓",
               "either": "", "valid_output": ""}


def anchor_points(item, inst, registry=None, thresholds_v=None):
    """Anchor markers for one instance: [{t_us, line, frac, dir,
    label}] in time order, derived from the registry anchors.

    Stored-time convention (engine): ordinary items store
    t0=start-anchor time, t1=end-anchor time. Per-line edge
    items (tr/tf) store t0=@low-threshold time, t1=@high-
    threshold time regardless of edge direction, so their
    anchor times resolve by threshold, not by role."""
    t0, t1 = inst.get("t0_us"), inst.get("t1_us")
    if t0 is None or t1 is None:
        return []
    if registry is not None:
        import registry_loader
        entry = registry_loader.registry_item(registry, item)
    else:
        entry = p1.registry_item(item)
    if entry is None:
        return []
    low_frac, high_frac = _threshold_fractions()
    fracs = {"low": low_frac, "high": high_frac,
             "worse_of_falling_low_rising_high": None}
    volts = {}
    if thresholds_v is not None:
        volts = {"low": thresholds_v[0], "high": thresholds_v[1],
                 "worse_of_falling_low_rising_high": None}
    out = []
    for anchor in entry["anchors"]:
        line = anchor["signal"]
        if line == "per_line":
            line = inst.get("line") or "SCL"
            t_us = t0 if anchor["threshold"] == "low" else t1
        else:
            t_us = t0 if anchor["role"] == "start" else t1
        frac = fracs[anchor["threshold"]]
        direction = _ANCHOR_DIR[anchor["edge"]]
        label = line + (" " + direction if direction else "")
        volt = volts.get(anchor["threshold"])
        if volt is not None:
            label += " %.2f V" % volt
            frac = None
        elif frac is not None:
            label += " %.1f×VDD" % frac
        out.append({"t_us": float(t_us), "line": line,
                    "frac": frac, "volts": volt,
                    "dir": direction, "label": label})
    out.sort(key=lambda a: a["t_us"])
    return out


def snap_threshold(voltage, vdd):
    """Nearest registry threshold frac (low VIL / high VIH) for
    a sampled voltage — resolves tVD's SDA-valid anchor."""
    low_frac, high_frac = _threshold_fractions()
    return low_frac if abs(voltage - low_frac * vdd) <= abs(
        voltage - high_frac * vdd) else high_frac


# --------------------------------------------------- horizontal scale
H_DIVS = 10  # graticule divisions across the preview

# UM10204 Figure 38 lane order (Maintainer 2026-12-15): SDA on top,
# SCL below, so the preview aligns with the spec figure. The
# decode band sits below both lanes in the GUI
# (Maintainer 2026-12-15 14:51: SDA, SCL, decode). Read from the
# registry signals' lane_order (stage 1.2); LANE_ORDER is the
# lazy public name (see __getattr__ above).
def lane_order():
    signals = sorted(p1.registry()["signals"],
                     key=lambda sig: sig["lane_order"])
    return tuple(sig["role"] for sig in signals)


def scale_steps_us_per_div():
    """1-2-5 horizontal scale steps (us/div), 0.1 us to 20 ms."""
    steps = []
    for decade in range(-1, 5):
        for mult in (1, 2, 5):
            steps.append(mult * (10.0 ** decade))
    return steps


def fit_us_per_div(span_us):
    """Smallest 1-2-5 step whose 10-div window covers span_us."""
    for step in scale_steps_us_per_div():
        if step * H_DIVS >= span_us:
            return step
    return scale_steps_us_per_div()[-1]


def view_window(center_us, us_per_div, full_lo_us, full_hi_us):
    """View (lo, hi) for a centre + scale, clamped inside the
    capture (window wider than the capture -> full capture)."""
    span = us_per_div * H_DIVS
    if span >= full_hi_us - full_lo_us:
        return (full_lo_us, full_hi_us)
    lo = min(max(center_us - span / 2.0, full_lo_us),
             full_hi_us - span)
    return (lo, lo + span)


def pan_view(view, dx_px, plot_w_px, full_lo_us, full_hi_us):
    """Drag-pan the preview window (Maintainer 2026-12-14 17:40):
    dragging right pulls the waveform right, so the visible
    window moves earlier by dx/plot_w of its span. Clamped to
    the capture; a full-capture view does not pan."""
    if view is None or plot_w_px <= 0:
        return view
    lo, hi = view
    span = hi - lo
    if span >= full_hi_us - full_lo_us:
        return view
    lo = min(max(lo - dx_px / plot_w_px * span, full_lo_us),
             full_hi_us - span)
    return (lo, lo + span)


def scale_label(us_per_div):
    if us_per_div < 1:
        return "%g ns/div" % (us_per_div * 1000)
    if us_per_div < 1000:
        return "%g µs/div" % us_per_div
    return "%g ms/div" % (us_per_div / 1000.0)


# ------------------------------------------------------ decode overlay
def decode_marks(detail, view_lo_us, view_hi_us, width_px,
                 include_rw=False):
    """Protocol-decode overlay marks for the waveform preview.

    Source: packetizer over the engine classification (live and
    offline alike — the GUI live flow does not fetch the scope
    event table). Address-box labels present as on the scope
    (v36, Maintainer 2026-12-23): 11110XX0 + second byte compose
    the 10-bit address ACKed or NACKed ("152:Write"), the
    Sr Read header shows "79:Read"; packetizer annotation
    and traceability keep the backend interpretation.

    Returns [{kind, t_us, t_end_us, label}] with kind in
    start/sr/stop/addr/data/ack/nack, density-tiered by pixels
    per us so labels never smear: byte boxes need >= 30 px of
    byte span, ACK/NACK flags >= 9 px spacing from neighbours,
    START/Sr/STOP ticks always kept (label dropped when crowded).
    """
    from packetizer import build_packets
    px_per_us = width_px / max(view_hi_us - view_lo_us, 1e-9)
    marks = []

    def in_view(t):
        return view_lo_us <= t <= view_hi_us

    for pkt in build_packets(detail)["packets"]:
        segs = pkt["segments"]
        for i, seg in enumerate(segs):
            t = seg["t_start_us"]
            if in_view(t):
                marks.append({
                    "kind": "start" if i == 0 else "sr",
                    "t_us": t, "t_end_us": t,
                    "label": "START" if i == 0 else "Sr"})
        if pkt["t_stop_us"] is not None and in_view(pkt["t_stop_us"]):
            marks.append({"kind": "stop", "t_us": pkt["t_stop_us"],
                          "t_end_us": pkt["t_stop_us"],
                          "label": "STOP"})
        # Address boxes, scope presentation (v36): a 11110XX0
        # header + second byte merge into one 10-bit box even
        # when NACKed; a 11110XX1 Read header is its own box
        # labelled "79:Read". Other segments use the backend
        # segment resolution as before.
        addr_byte_indexes = set()
        for si, seg in enumerate(segs):
            lo = seg.get("byte_index_start")
            if lo is None:
                continue
            hi = (segs[si + 1].get("byte_index_start")
                  if si + 1 < len(segs) else None)
            if hi is None:
                hi = len(pkt["bytes"])
            values = [b["value"] for b in pkt["bytes"][lo:hi]]
            pres = _scope_address_presentation(values)
            if pres is not None:
                label, n_addr = pres
                idxs = list(range(lo, lo + n_addr))
            else:
                idxs = seg.get("address_byte_indexes") or []
                if not idxs or seg.get("address") is None:
                    continue
                label = address_label(
                    seg["address"], seg.get("address_bits"),
                    seg["direction"],
                    [pkt["bytes"][i]["value"] for i in idxs])
            if include_rw:
                # 8-bit address-byte form (v37.10).
                label = " ".join(
                    "%02X" % pkt["bytes"][i]["value"]
                    for i in idxs)
            addr_byte_indexes.update(idxs)
            t0 = pkt["bytes"][idxs[0]]["t_first_clock_us"]
            t1 = pkt["bytes"][idxs[-1]]["t_ack_us"]
            if t1 < view_lo_us or t0 > view_hi_us:
                continue
            marks.append({"kind": "addr", "t_us": t0,
                          "t_end_us": t1, "label": label,
                          "show_label": (t1 - t0) * px_per_us >= 30})
        for byte in pkt["bytes"]:
            t0 = byte["t_first_clock_us"]
            t1 = byte["t_ack_us"]
            if byte["index"] not in addr_byte_indexes and \
                    not (t1 < view_lo_us or t0 > view_hi_us):
                marks.append({
                    "kind": "data", "t_us": t0, "t_end_us": t1,
                    "label": "%02X" % byte["value"],
                    "show_label": (t1 - t0) * px_per_us >= 30})
            if in_view(t1):
                marks.append({
                    "kind": "ack" if byte["ack"] == "ACK" else "nack",
                    "t_us": t1, "t_end_us": t1,
                    "label": "A" if byte["ack"] == "ACK" else "N"})
    marks.sort(key=lambda m: m["t_us"])
    # Density tiers: drop ACK/NACK flags closer than 9 px to the
    # previous kept flag; drop event labels (keep ticks) when
    # events crowd under 26 px spacing.
    out, last_flag_px, last_event_px = [], -1e9, -1e9
    for m in marks:
        x = (m["t_us"] - view_lo_us) * px_per_us
        if m["kind"] in ("ack", "nack"):
            if x - last_flag_px < 9:
                continue
            last_flag_px = x
        if m["kind"] in ("start", "sr", "stop"):
            if x - last_event_px < 26:
                m = dict(m, label="")
            else:
                last_event_px = x
        out.append(m)
    return out


# ------------------------------------------------- decode search drawer
# Proposal A (Maintainer 2026-12-16): collapsible "Decode 搜尋" drawer
# under the waveform preview, default collapsed; clicking a hit
# jumps the preview to that packet. Search itself is the existing
# backend (decode_table.search, D-5) — no new judgement logic here,
# only presentation shaping + the jump-window calculation, both
# headless-testable. Internal values (scope_cross_check /
# no_scope_decode / not_checked) never reach the drawer columns.
# v33 (Maintainer 2026-12-23): scope Bus Decode Results presentation --
# one row per transaction (Write+Sr+Read = two rows, backend
# decode_table), columns Index / Start Time / Address (h) /
# Data (h) / Ack (h) / Error, "N Packets Decoded" count, red
# only for a true anomaly (Error or unexpected NACK; the normal
# end-of-read NACK is not red and Ack shows "--" as on scope).
DECODE_DRAWER_COLUMNS = (
    ("index", "Index"), ("time", "Start Time"),
    ("address", "Address (h)"), ("data", "Data (h)"),
    ("ack", "Ack (h)"), ("error", "Error"),
)

# v37.4 (Maintainer 2026-12-29): SMBus decode presents the
# Tektronix SMBus Bus Decode Results columns, one row per
# segment (Command / Response split at Repeated START),
# semantic classification in smbus_decode. I2C presentation
# above is unchanged.
SMBUS_DECODE_COLUMNS = (
    ("start", "Start Time"), ("protocol", "Protocol Type"),
    ("address", "Address(h)"), ("rdwr", "RD/WR(h)"),
    ("command", "Command Code(h)"),
    ("count", "Byte Count(h)"),
    ("data", "Data_LSB_MSB(h)"),
    ("ack", "Acknowledgement(h)"), ("pec", "PEC(h)"),
    ("unframed", "Unframed(h)"), ("error", "Error"),
    ("stop", "Stop Time"),
)


def format_smbus_decode_row(row, include_rw=False, radix=None):
    """One SMBus decode row -> 12 cell strings in
    SMBUS_DECODE_COLUMNS order, scope style: Start/Stop Time
    in ms, blank cells blank (as the scope export), Error
    from the generic row (framing / No STOP / PEC Error /
    Missing PEC already merged by build_decode_table)."""
    sem = row.get("smbus") or {}
    address = sem.get("address") or ""
    if include_rw and address:
        # 8-bit address-byte form (v37.10): Address(h) gains
        # the R/W bit, RD/WR(h) column stays as exported.
        try:
            addr7 = int(str(address).split(":")[-1], 16)
        except ValueError:
            addr7 = None
        if addr7 is not None and addr7 <= 0x7F:
            rw_bit = 1 if (sem.get("rdwr") or "").endswith("1") else 0
            address = "%02X" % ((addr7 << 1) | rw_bit)
    t_start = row.get("t_start_us")
    t_stop = row.get("t_stop_us")
    command = sem.get("command") or ""
    byte_count = sem.get("byte_count") or ""
    data = sem.get("data") or ""
    pec = sem.get("pec") or ""
    if radix is not None:
        # v37.14 global radix (GUI only; radix=None keeps the
        # scope Hex form for HTML/CSV): Address/Command/Data/
        # PEC convert together, Byte Count fixed Decimal,
        # time/protocol/RD-WR/ack/error fixed.
        import decode_radix as _rx
        address = _rx.convert_address_text(address, radix)
        command = _rx.convert_command_text(command, radix)
        byte_count = _rx.byte_count_decimal(byte_count)
        data = _rx.convert_hex_text(data, radix,
                                    ascii_segment=True)
        pec = _rx.convert_hex_text(pec, radix)
    return (
        "%.4fms" % (t_start / 1000.0)
        if t_start is not None else "",
        sem.get("protocol_type") or "",
        address,
        sem.get("rdwr") or "",
        command,
        byte_count,
        data,
        sem.get("ack") or "",
        pec,
        sem.get("unframed") or "",
        row.get("error") or "",
        "%.4fms" % (t_stop / 1000.0)
        if t_stop is not None else "",
    )


def address_label(address, address_bits, rw, byte_values=None):
    """Addr cell, scope style (v33, Maintainer 2026-12-23):
    "50:Write" / "50:Read" / "79:Write"; 10-bit "1A5:Write".
    No (A0)/(A1) raw address-byte parenthesis -- search still
    hits A0/A1/F2 via the backend address_byte/data_hex
    tokens. byte_values accepted for call-site compatibility
    (waveform band) and not shown. rw accepts READ/WRITE
    or R/W."""
    if address is None:
        return "—"
    direction = {"READ": "Read", "WRITE": "Write",
                 "R": "Read", "W": "Write"}.get(rw)
    text = ("%03X" % address
            if address_bits == 10 or address > 0x7F
            else "%02X" % address)
    if direction:
        text += ":" + direction
    return text


def _address_byte_count(row, tokens):
    """How many leading tokens of a transaction row are
    address bytes: exact positions when the caller attached
    address_byte_indexes (relative to this row), else 2 for a
    10-bit write header+low byte, 1 otherwise (7-bit and the
    10-bit Sr read header)."""
    idxs = row.get("address_byte_indexes")
    if idxs:
        return len([i for i in idxs if i < len(tokens)])
    if not tokens:
        return 0
    if row.get("address_bits") == 10 and \
            (row.get("rw") or "").upper().startswith("W"):
        return min(2, len(tokens))
    return 1


def _strip_address_bytes(tokens, row, force_first=False):
    """Drop address-byte positions from a per-byte token list
    (data hex or ACK flags) so Data/Ack show data bytes only.
    v33 rows are single transactions, so the address bytes
    lead the row; legacy merged rows with exact
    address_byte_indexes keep working."""
    idxs = row.get("address_byte_indexes")
    if idxs:
        drop = set(idxs)
        return [tok for i, tok in enumerate(tokens)
                if i not in drop]
    return tokens[_address_byte_count(row, tokens):]


def _scope_address_presentation(values):
    """Scope-style address presentation for a 11110XXr header
    (v36, Maintainer 2026-12-23, scope Bus Decode Results
    screenshot): a Write header plus its second byte always
    compose the 10-bit address ("152:Write"), ACKed or
    NACKed alike, and the second byte is not Data; a Read
    header (Sr) shows as the scope does ("79:Read"), with
    no low byte to compose. A lone Write header with no
    second byte cannot compose and shows "79:Write".
    Presentation only: packetizer annotation, traceability
    and measurement pools keep the backend interpretation.
    Returns (label, n_address_bytes) or None when the first
    byte is not a 11110XXr header."""
    if not values or (values[0] & 0xF8) != 0xF0:
        return None
    header = values[0]
    if header & 1:
        return "%02X:Read" % (header >> 1), 1
    if len(values) >= 2:
        addr10 = (((header >> 1) & 0x3) << 8) | values[1]
        return "%03X:Write" % addr10, 2
    return "%02X:Write" % (header >> 1), 1


def _unexpected_nack_positions(row, flags, n_addr):
    rw = (row.get("rw") or "").upper()
    out = []
    for i, flag in enumerate(flags):
        if flag != "NACK":
            continue
        is_last_data = (i == len(flags) - 1 and i >= n_addr)
        if rw.startswith("R") and is_last_data:
            continue  # normal end-of-read NACK
        out.append(i)
    return out


def _unexpected_nack_error(row, flags, n_addr, n_bytes):
    """Error-column text for unexpected NACKs, scope wording
    (v36): "Unexpected NACK on Addr" / "on Addr(2)" /
    "on Data" / "on Data(n)", English in both UI languages
    like the scope (and like the existing Framing Error /
    No STOP labels). Scope naming rules from the screenshot
    and event-table evidence: a 10-bit Write header NACK is
    not named separately -- the second address byte is
    "Addr(2)"; when every data byte is NACKed the Data
    error names the last evaluated data position (final
    data byte not named: 2 data bytes -> "Data", 3 ->
    "Data(2)"); otherwise each unexpected data position is
    named. "" when no unexpected NACK."""
    positions = _unexpected_nack_positions(row, flags, n_addr)
    if not positions:
        return ""
    parts = []
    if n_addr == 2:
        if 1 in positions:
            parts.append("Unexpected NACK on Addr(2)")
    elif 0 in positions:
        parts.append("Unexpected NACK on Addr")
    data_pos = [i - n_addr + 1 for i in positions
                if i >= n_addr]
    n_data = max(0, n_bytes - n_addr)
    if data_pos:
        if n_data >= 2 and data_pos == list(
                range(1, n_data + 1)):
            idx = n_data - 1
            parts.append("Unexpected NACK on Data"
                         if idx == 1 else
                         "Unexpected NACK on Data(%d)" % idx)
        else:
            for idx in data_pos:
                parts.append("Unexpected NACK on Data"
                             if idx == 1 else
                             "Unexpected NACK on Data(%d)" % idx)
    return "; ".join(parts)


def decode_ack_state(row, n_addr=None):
    """(ack_display, unexpected_nack) for one transaction row.

    Expected ACK pattern: address byte(s) ACK; Write data
    ACK; Read data ACK except the final data byte, whose
    NACK is the normal end-of-read (scope shows Ack "--",
    no red). Anything else NACKed is unexpected: Ack shows
    the NACK(s) and the caller marks the row red. Scope Ack
    convention (v36 screenshot): with two or more data
    bytes the final data byte's NACK is not listed again
    (153:Write BE EB, all NACK, shows three NACK) -- it
    still counts as unexpected for the red rule and the
    Error text, and a lone final-byte NACK still shows.
    Rows with no byte detail show "--", not an invented
    status."""
    flags = (row.get("ack_flags") or "").split()
    if not flags:
        return "--", False
    if n_addr is None:
        n_addr = _address_byte_count(row, flags)
    positions = _unexpected_nack_positions(row, flags, n_addr)
    if not positions:
        return "--", False
    display = list(positions)
    n_data = len(flags) - n_addr
    if (len(display) > 1 and n_data >= 2
            and display[-1] == len(flags) - 1):
        display = display[:-1]
    return " ".join(flags[i] for i in display), True


def decode_row_is_error(row):
    """Red-row rule (v33): only a true anomaly -- an Error
    text (framing/truncated) or an unexpected NACK. A normal
    read ending in NACK is never red."""
    if (row.get("error") or "").strip():
        return True
    return decode_ack_state(row)[1]


def format_decode_row(row, include_rw=False, radix=None):
    """One transaction row -> drawer cell strings, in
    DECODE_DRAWER_COLUMNS order (Index, Start Time,
    Address (h), Data (h), Ack (h), Error), scope style:
    Index from 1, Start Time µs relative to trigger with
    unit ("-86.04604µs"), Address "50:Write" / "50:Read" (no (A0)/(A1)
    parenthesis; search still hits A0/A1/F2), Data = this transaction's data bytes
    only, Ack "--" when the ACK pattern is as expected
    (incl. normal end-of-read NACK), Error "--" when none.
    Backend data_hex/ack_flags are untouched, so A0/A1/F2
    still hit via address_byte/data_hex tokens (search also
    hits the presented 152/79 forms, decode_table).
    v36 (Maintainer 2026-12-23): 11110XXr headers present as on
    the scope -- Write header + second byte compose the
    10-bit address regardless of ACK ("152:Write", second
    byte not in Data), Read header shows "79:Read"; Error
    gains the scope Unexpected NACK wording. Presentation
    only; backend address/traceability/pools unchanged.
    Legacy rows without index fall back to packet_id+1."""
    tokens = (row.get("data_hex") or "").split()
    values = []
    for tok in tokens:
        try:
            values.append(int(tok, 16))
        except ValueError:
            values = []
            break
    pres = _scope_address_presentation(values)
    if pres is not None:
        address, n_addr = pres
        data = tokens[n_addr:]
        if include_rw:
            # Raw address byte(s) incl. R/W: 10-bit write
            # header+low byte ("F2 52"), read header ("F3").
            address = " ".join(tokens[:n_addr])
    else:
        addr = row.get("address")
        if addr is None:
            addr = row.get("address_7bit")
        if addr is None and row.get("address_hex"):
            try:
                addr = int(row["address_hex"], 16)
            except ValueError:
                addr = None
        address = address_label(addr, row.get("address_bits"),
                                row.get("rw"))
        if include_rw and tokens:
            # 8-bit address-byte form (v37.10): "A0"/"A1".
            address = tokens[0]
        elif include_rw and addr is not None and addr <= 0x7F:
            rw_bit = 1 if (row.get("rw") or "").upper() \
                .startswith("R") else 0
            address = "%02X" % ((addr << 1) | rw_bit)
        data = _strip_address_bytes(tokens, row)
        n_addr = _address_byte_count(row, tokens)
    flags = (row.get("ack_flags") or "").split()
    ack_display, _unexpected = decode_ack_state(row, n_addr)
    error_parts = []
    nack_error = _unexpected_nack_error(
        row, flags, n_addr, len(tokens))
    if nack_error:
        error_parts.append(nack_error)
    backend_error = (row.get("error") or "").strip()
    if backend_error and backend_error not in error_parts:
        error_parts.append(backend_error)
    t_start = row.get("t_start_us")
    index = row.get("index")
    if index is None:
        index = (row.get("packet_id") or 0) + 1
    data_text = " ".join(data) if data else "--"
    if radix is not None:
        # v37.14 global radix (GUI only; radix=None keeps Hex
        # for HTML/CSV): Address numeric part and Data bytes
        # convert, R/W text / time / Ack / Error fixed.
        import decode_radix as _rx
        address = _rx.convert_address_text(address, radix)
        if data:
            data_text = _rx.convert_hex_text(
                data_text, radix, ascii_segment=True)
    return (str(index),
            "%.5fµs" % t_start if t_start is not None else "—",
            address,
            data_text,
            ack_display,
            "; ".join(error_parts) or "--")


def decode_count_text(n_hits, n_total, query):
    """Drawer count line, scope style (v33): the title count
    is "N Packets Decoded" (transactions); a search adds the
    hit count. Zero hits is a plain empty-result prompt,
    never an error."""
    if n_total == 0:
        return t('gui_model.0_packets_decoded_no_packets_in_this')
    if n_hits == 0:
        return (t('gui_model.0_hits_d_rows_no_matching_packet')
                % (n_total, n_total))
    if query and str(query).strip():
        return t('gui_model.d_hits_d_rows_d_packets_decoded') % (
            n_hits, n_total, n_total)
    return "%d Packets Decoded" % n_total


def decode_jump_window(row, full_lo_us, full_hi_us):
    """Preview jump target for one hit row: centre on the packet
    START (t_start_us — the hit location, e.g. Tek000 packet 1 at
    415.245 us), window sized to the packet span but clamped to
    20..200 us so a long packet still lands as a readable zoom
    instead of near-full-capture. Returns {target_us, center_us,
    us_per_div, view}; the GUI applies it through the existing
    apply_view/horizontal-scale mechanism, so drag-pan and scale
    keep working after the jump (nothing is locked)."""
    t_start = row.get("t_start_us")
    if t_start is None:
        raise ValueError("decode row has no t_start_us: %r" % (row,))
    t_start = float(t_start)
    t_stop = row.get("t_stop_us")
    span = (abs(float(t_stop) - t_start)
            if t_stop is not None else 0.0)
    desired_us = min(max(span * 1.2, 20.0), 200.0)
    us_per_div = fit_us_per_div(desired_us)
    return {"target_us": t_start, "center_us": t_start,
            "us_per_div": us_per_div,
            "view": view_window(t_start, us_per_div,
                                full_lo_us, full_hi_us)}


def probe_reminder_needed(source, dismissed):
    """v34 probe-check reminder gate: live capture only, unless
    the user ticked "do not show again" (persisted in settings).
    Offline import never reminds. The reminder never blocks the
    flow beyond one quick confirm dialog in the GUI."""
    return source == "live" and not dismissed
