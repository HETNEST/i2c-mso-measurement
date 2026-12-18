#!/usr/bin/env python3
"""GUI model layer (Phase 2 GUI wiring, 2026-12-14).

Pure logic behind gui_app.py (tkinter): settings validation,
trigger-condition resolution, result-row shaping, waveform-preview
decimation. No tkinter, no SCPI strings, no instrument access —
everything here is unit-testable headless with fake data, which is
how the GUI is verified offline before the project owner's live probe.

Presentation rules (the project owner rulings):
  * Instrument list: flat, reachable only, model first
    (discovery.gui_instruments); manual IP is a fallback.
  * Trigger Address/Data: a blank field is NOT written into the
    trigger; both blank -> START condition (2026-12-11 14:16).
  * Results: 13 core rows; tr(SCL)/tr(SDA) nested under tr and
    tf(SCL)/tf(SDA) under tf, collapsed by default, user expands
    (2026-12-14). Pass/Fail counts are over the 13 core items.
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
import html_report  # noqa: E402  (per_channel_worst, fail reason)

# (label, SCPI condition, uses address field, uses data field)
# Manual p.1638: {STARt|STOP|REPEATstart|ACKMISS|ADDRess|DATa|
# ADDRANDDATA}. Default START (the project owner GUI ruling).
TRIGGER_CONDITIONS = [
    ("開始條件 START", "STARt", False, False),
    ("停止條件 STOP", "STOP", False, False),
    ("Repeated START (Sr)", "REPEATstart", False, False),
    ("遺失確認 Missing ACK", "ACKMISS", False, False),
    ("位址 Address", "ADDRess", True, False),
    ("資料 Data", "DATa", False, True),
    ("位址＋資料 Address+Data", "ADDRANDDATA", True, True),
]
CONDITION_LABELS = [c[0] for c in TRIGGER_CONDITIONS]

CAPTURE_WINDOWS_US = (400, 1000, 2000)
MODES = ("Sm", "Fm", "Fm+", "Hs")
# Hs limits are not in the frozen profile yet (D-2: the reviewer verifies
# Hs limits/anchors first; current DUT has no Hs). The GUI shows
# Hs per the layout ruling but cannot run it.
RUNNABLE_MODES = ("Sm", "Fm", "Fm+")


def condition_by_label(label):
    for row in TRIGGER_CONDITIONS:
        if row[0] == label:
            return row
    raise ValueError("unknown trigger condition label %r" % label)


def parse_address(text):
    """Hex address field -> int, or None when blank. Blank means
    'not written into the trigger' (the project owner ruling).

    7-bit / 10-bit rule (the project owner 2026-12-14 16:43): value-driven —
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
            "Address 須為十六進位（7-bit 00–7F／10-bit 080–3FF），"
            "目前輸入：%s" % s)
    if not 0 <= value <= 0x3FF:
        raise ValueError(
            "Address 範圍 00–3FF（>7F 為 10-bit），目前輸入：%s" % s)
    return value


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
            raise ValueError("Data 須為十六進位位元組（00–FF），"
                             "多位元組以空白分隔，目前輸入：%s" % s)
        parts = [token[i:i + 2] for i in range(0, len(token), 2)]
    out = []
    for part in parts:
        try:
            value = int(part, 16)
        except ValueError:
            raise ValueError("Data 須為十六進位位元組（00–FF），"
                             "目前輸入：%s" % s)
        if not 0 <= value <= 0xFF:
            raise ValueError("Data 每位元組範圍 00–FF，目前輸入：%s"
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
    address7 = parse_address(address_text) if uses_addr else None
    data = parse_data(data_text) if uses_data else None
    if cond == "ADDRANDDATA":
        if address7 is not None and data:
            effective = "ADDRANDDATA"
        elif address7 is not None:
            effective, data = "ADDRess", None
        elif data:
            effective, address7 = "DATa", None
        else:
            effective = "STARt"
    elif cond == "ADDRess" and address7 is None:
        effective = "STARt"
    elif cond == "DATa" and not data:
        effective = "STARt"
    else:
        effective = cond
    if effective != cond:
        address7 = address7 if effective in ("ADDRess",
                                             "ADDRANDDATA") else None
        data = data if effective in ("DATa", "ADDRANDDATA") else None
    names = {"STARt": "START", "STOP": "STOP",
             "REPEATstart": "Repeated START (Sr)",
             "ACKMISS": "Missing ACK", "ADDRess": "Address",
             "DATa": "Data", "ADDRANDDATA": "Address+Data"}
    addr7, addr10 = split_address(address7)
    summary = names[effective]
    if addr10 is not None:
        summary += " 0x%03X (10-bit)" % addr10
    elif addr7 is not None:
        summary += " 0x%02X" % addr7
    if data:
        summary += " " + " ".join("%02X" % b for b in data)
    if effective != cond:
        summary += "（未填欄位不寫入觸發）"
    return {"condition": effective, "address7": addr7,
            "address10": addr10,
            "data": data, "summary": summary}


class ConnectionMachine:
    """Instrument connection semantics (the project owner ruling 2026-12-14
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
            raise ValueError("已連線：請先中斷連線再更換儀器")
        self.target = resource

    def connect(self, resource, model):
        if self.state != "disconnected":
            raise ValueError("已連線：請先中斷連線")
        if not resource:
            raise ValueError("請先從下拉選單選擇儀器")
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
            raise ValueError("請先選擇儀器並按下「連線」後再開始量測")
        if self.state == "measuring":
            raise ValueError("量測進行中")
        if source == "live":
            self.state = "measuring"

    def end_measure(self):
        if self.state == "measuring":
            self.state = "connected"

    def can_measure(self, source):
        if source != "live":
            return True
        return self.state == "connected"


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
        self.mode = "Fm"
        self.vdd = 5.0
        self.trigger_label = CONDITION_LABELS[0]
        self.address_text = ""
        self.data_text = ""

    @property
    def vil(self):
        return 0.3 * self.vdd

    @property
    def vih(self):
        return 0.7 * self.vdd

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
                errors.append("請先選擇儀器並按下「連線」後再開始量測")
            elif not self.resource and not self.manual_host.strip():
                errors.append("請先連接儀器，或輸入手動 IP 後連線")
            try:
                resolve_trigger(self.trigger_label,
                                self.address_text, self.data_text)
            except ValueError as e:
                errors.append(str(e))
        else:
            if not self.file_path:
                errors.append("請選擇離線波形檔案")
            elif not os.path.isfile(self.file_path):
                errors.append("離線波形檔案不存在：%s" % self.file_path)
            elif self.file_path2 and \
                    not os.path.isfile(self.file_path2):
                errors.append("配對的離線波形檔案不存在：%s"
                              % self.file_path2)
        if self.window_us not in CAPTURE_WINDOWS_US:
            errors.append("擷取時間須為 400 µs／1 ms／2 ms")
        if self.mode not in MODES:
            errors.append("未知速度模式：%s" % self.mode)
        elif self.mode not in RUNNABLE_MODES:
            errors.append("Hs 模式限值尚未納入，暫無法量測"
                          "（需支援 Hs 的裝置與限值確認）")
        if not (isinstance(self.vdd, (int, float))
                and 0.5 <= self.vdd <= 5.5):
            errors.append("VDD 須介於 0.5–5.5 V")
        return errors

    def trigger(self):
        return resolve_trigger(self.trigger_label,
                               self.address_text, self.data_text)

    def summary_lines(self):
        if self.source == "live":
            src = "即時擷取"
        elif self.file_path2:
            src = "離線檔案 %s + %s" % (
                os.path.basename(self.file_path),
                os.path.basename(self.file_path2))
        else:
            src = "離線檔案 %s" % os.path.basename(self.file_path)
        lines = ["來源：%s" % src,
                 "協定：I2C　模式：%s　VDD：%.2f V"
                 "（VIL %.2f V／VIH %.2f V）"
                 % (self.mode, self.vdd, self.vil, self.vih)]
        if self.source == "live":
            lines.append("擷取時間：%s" % _window_label(self.window_us))
            lines.append("觸發：%s" % self.trigger()["summary"])
        return lines


def _window_label(window_us):
    return {400: "400 µs", 1000: "1 ms", 2000: "2 ms"}.get(
        window_us, "%d µs" % window_us)


def instrument_rows(entries):
    """discovery entries -> GUI list rows (flat, reachable only,
    model first, interface labelled). Uses gui_instruments()."""
    import discovery
    rows = []
    for e in discovery.gui_instruments(entries):
        label = "%s（%s）" % (e.get("model") or "儀器",
                              e.get("interface") or "")
        rows.append({"label": label, "resource": e["resource"],
                     "model": e.get("model"),
                     "interface": e.get("interface"),
                     "serial": e.get("serial")})
    return rows


def _fmt(value, unit):
    return p1.fmt_value(value, unit)


def result_rows(results, items, mode):
    """13 core rows in Table 11 order; tr/tf carry nested
    per-channel children (collapsed by default in the GUI).
    Row text never carries internal exclusion labels."""
    per_channel = html_report.per_channel_worst(results, items)
    rows = []
    for item in p1.TABLE11_ORDER:
        r = results[item]
        it = items[item]
        lo, hi = html_report._limits(item, results, items)
        value = r.get("value")
        passed = r.get("pass") if value is not None else None
        row = {
            "item": item, "label": item,
            "parameter": it.get("parameter", ""),
            "mode": mode,
            "min": p1.fmt_limit(lo, it["unit"]),
            "max": p1.fmt_limit(hi, it["unit"]),
            "value": _fmt(value, it["unit"]),
            "value_raw": value,
            "margin": _fmt(r.get("margin"), it["unit"]),
            "unit": it["unit"],
            "pass": passed,
            "pass_text": ("n/a" if passed is None
                          else "Pass" if passed else "Fail"),
            "fail_reason": (html_report._fail_reason(
                value, lo, hi, it["unit"]) if passed is False
                else None),
            "na_prompt": (r.get("status_reason")
                          if value is None else None),
            "n": r.get("n"),
            "instances": _instances(r),
            "children": [],
        }
        if item in ("tr", "tf"):
            for line in ("SCL", "SDA"):
                pc = per_channel["%s(%s)" % (item, line)]
                row["children"].append({
                    "item": item, "label": pc["label"],
                    "parameter": it.get("parameter", ""),
                    "mode": mode,
                    "min": row["min"], "max": row["max"],
                    "value": _fmt(pc["value"], it["unit"]),
                    "value_raw": pc["value"],
                    "margin": _fmt(pc["margin"], it["unit"]),
                    "unit": it["unit"],
                    "pass": pc["pass"],
                    "pass_text": ("n/a" if pc["pass"] is None
                                  else "Pass" if pc["pass"]
                                  else "Fail"),
                    "fail_reason": (html_report._fail_reason(
                        pc["value"], lo, hi, it["unit"])
                        if pc["pass"] is False else None),
                    "na_prompt": pc.get("na_reason"),
                    "n": pc["n"],
                    "instances": _instances(r, line=line),
                    "children": [],
                })
        rows.append(row)
    return rows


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
        if d.get("fragment") or any(
                k.startswith("excluded_from") and d.get(k)
                for k in d):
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


def counts(rows):
    """Pass/Fail/n-a over the 13 core rows only."""
    n_pass = sum(1 for r in rows if r["pass"] is True)
    n_fail = sum(1 for r in rows if r["pass"] is False)
    return n_pass, n_fail, len(rows) - n_pass - n_fail


def zoom_window(item, inst, t_min_us, t_max_us):
    """Zoom view (us) centred on one instance, same window logic
    as the HTML zoom figures (p1.plot_worst_zoom): tr/tf +-0.6 us
    around the edge; other items cover the anchor interval plus
    padding (30% of span, 1..50 us). Clamped to the capture."""
    t0, t1 = inst.get("t0_us"), inst.get("t1_us")
    tx = inst["t_us"]
    if item in ("tr", "tf"):
        half = 0.6
    else:
        span = (abs(t1 - t0) if t0 is not None and t1 is not None
                else 0.0)
        half = min(max(0.3 * span, 1.0), 50.0) + span / 2.0
    return (max(t_min_us, tx - half), min(t_max_us, tx + half))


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
# Figure 38 anchor spec per item: (line, frac, direction) for the
# t0 and t1 ends. frac None = threshold depends on the actual
# transition (tVD SDA-valid: falling @0.3 or rising @0.7); the GUI
# resolves it by sampling SDA at the anchor time and snapping to
# the nearer threshold, so the marker always sits ON VIH/VIL
# (the project owner 2026-12-14 16:41: 錨點應標記在 VIH/VIL 上).
_ANCHOR_SPEC = {
    "fSCL": (("SCL", 0.3, "↑"), ("SCL", 0.3, "↑")),
    "tLOW": (("SCL", 0.3, "↓"), ("SCL", 0.3, "↑")),
    "tHIGH": (("SCL", 0.7, "↑"), ("SCL", 0.7, "↓")),
    "tHD;STA": (("SDA", 0.3, "↓"), ("SCL", 0.7, "↓")),
    "tSU;STA": (("SCL", 0.7, "↑"), ("SDA", 0.7, "↓")),
    "tSU;STO": (("SCL", 0.7, "↑"), ("SDA", 0.3, "↑")),
    "tBUF": (("SDA", 0.7, "↑"), ("SDA", 0.7, "↓")),
    "tHD;DAT": (("SCL", 0.3, "↓"), ("SDA", 0.3, "")),
    "tSU;DAT": (("SDA", 0.3, ""), ("SCL", 0.3, "↑")),
    "tVD;DAT": (("SCL", 0.3, "↓"), ("SDA", None, "")),
    "tVD;ACK": (("SCL", 0.3, "↓"), ("SDA", None, "")),
}


def anchor_points(item, inst):
    """Anchor markers for one instance: [{t_us, line, frac, dir,
    label}] in time order. tr/tf anchors sit on the instance's
    own line (@0.3 -> @0.7 rising, @0.7 -> @0.3 falling; the
    engine stores tf t0=@0.3 time, t1=@0.7 time)."""
    t0, t1 = inst.get("t0_us"), inst.get("t1_us")
    if t0 is None or t1 is None:
        return []
    if item in ("tr", "tf"):
        line = inst.get("line") or "SCL"
        if item == "tr":
            spec = ((line, 0.3, "↑"), (line, 0.7, "↑"))
            times = (t0, t1)
        else:
            spec = ((line, 0.7, "↓"), (line, 0.3, "↓"))
            times = (t1, t0)
    elif item in _ANCHOR_SPEC:
        spec = _ANCHOR_SPEC[item]
        times = (t0, t1)
    else:
        return []
    out = []
    for (line, frac, direction), t_us in zip(spec, times):
        label = line + (" " + direction if direction else "")
        if frac is not None:
            label += " %.1f×VDD" % frac
        out.append({"t_us": float(t_us), "line": line,
                    "frac": frac, "dir": direction,
                    "label": label})
    out.sort(key=lambda a: a["t_us"])
    return out


def snap_threshold(voltage, vdd):
    """Nearest Figure 38 threshold frac (0.3 VIL / 0.7 VIH) for a
    sampled voltage — resolves tVD's SDA-valid anchor."""
    return 0.3 if abs(voltage - 0.3 * vdd) <= abs(
        voltage - 0.7 * vdd) else 0.7


# --------------------------------------------------- horizontal scale
H_DIVS = 10  # graticule divisions across the preview

# UM10204 Figure 38 lane order (the project owner 2026-12-15): SDA on top,
# SCL below, so the preview aligns with the spec figure. The
# decode band sits below both lanes in the GUI
# (the project owner 2026-12-15 14:51: SDA, SCL, decode).
LANE_ORDER = ("SDA", "SCL")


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
    """Drag-pan the preview window (the project owner 2026-12-14 17:40):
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
def decode_marks(detail, view_lo_us, view_hi_us, width_px):
    """Protocol-decode overlay marks for the waveform preview.

    Source: packetizer over the engine classification (live and
    offline alike — the GUI live flow does not fetch the scope
    event table; 10-bit headers parse per the packetizer
    discriminator — ACKed 11110XXr + second byte — while
    NACKed reserved-range frames stay 7-bit 0x79, G6-2).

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
        # Address boxes from segment resolution (10-bit header +
        # low byte merge into one box; reserved 0x79 stays 7-bit).
        addr_byte_indexes = set()
        for seg in segs:
            idxs = seg.get("address_byte_indexes") or []
            if not idxs or seg.get("address") is None:
                continue
            addr_byte_indexes.update(idxs)
            t0 = pkt["bytes"][idxs[0]]["t_first_clock_us"]
            t1 = pkt["bytes"][idxs[-1]]["t_ack_us"]
            if t1 < view_lo_us or t0 > view_hi_us:
                continue
            label = "0x%02X %s" % (
                seg["address"],
                "R" if seg["direction"] == "READ" else "W")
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
# Proposal A (the project owner 2026-12-16): collapsible "Decode 搜尋" drawer
# under the waveform preview, default collapsed; clicking a hit
# jumps the preview to that packet. Search itself is the existing
# backend (decode_table.search, D-5) — no new judgement logic here,
# only presentation shaping + the jump-window calculation, both
# headless-testable. Internal values (scope_cross_check /
# no_scope_decode / not_checked) never reach the drawer columns.
DECODE_DRAWER_COLUMNS = (
    ("packet", "#"), ("time", "時間 (µs)"), ("address", "位址"),
    ("rw", "R/W"), ("data", "資料 (hex)"), ("ack", "ACK/NACK"),
)


def format_decode_row(row):
    """One decode-table row -> drawer cell strings, in
    DECODE_DRAWER_COLUMNS order. Rows built by
    gui_app._build_decode_rows carry the packet's full
    "address"/"address_bits": a 10-bit row shows 0x%03X
    (e.g. 0x1A5, the project owner 2026-12-14), even when the address value
    itself is < 0x80. 7-bit rows (incl. 0x79 reserved frames,
    G6-2) show address_hex ("79" -> "0x79"). Rows without the
    packet address (e.g. read back from CSV) fall back to
    address_hex, then "—"."""
    addr = row.get("address")
    if addr is not None and (row.get("address_bits") == 10
                             or addr > 0x7F):
        address = "0x%03X" % addr
    elif row.get("address_hex"):
        address = "0x%s" % row["address_hex"]
    elif addr is not None:
        address = "0x%02X" % addr
    else:
        address = "—"
    rw = {"WRITE": "W", "READ": "R"}.get(row.get("rw"), "—")
    t_start = row.get("t_start_us")
    return (str(row["packet_id"]),
            "%.3f" % t_start if t_start is not None else "—",
            address, rw,
            row.get("data_hex") or "—",
            row.get("ack_flags") or "—")


def decode_count_text(n_hits, n_total, query):
    """Drawer count line. Empty query lists every row; zero hits
    is a plain empty-result prompt, never an error."""
    if n_total == 0:
        return "共 0 筆（本次擷取無封包）"
    if n_hits == 0:
        return ("命中 0 / 共 %d 筆：查無符合封包，"
                "請調整搜尋條件" % n_total)
    if query and str(query).strip():
        return "命中 %d / 共 %d 筆" % (n_hits, n_total)
    return "共 %d 筆" % n_total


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
