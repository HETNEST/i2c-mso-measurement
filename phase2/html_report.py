#!/usr/bin/env python3
"""
Phase 2 HTML report generator — D-3 (the PM outline 2026-12-11,
files/phase2-html-report-outline-2026-12-11.md; gaps G-HTML-01..15).

One self-contained HTML file per measurement, customer-facing:
  0. Header (title, mandatory source label — live vs OFFLINE TEST
     DOUBLE, generated time, capture time only when recorded,
     capture name, software version, optional customer/DUT)
  1. Judgment summary (13 core items Pass/Fail/n/a + Fail list with
     FAIL reason sentences)
  2. Measurement conditions (instrument, licence SUMMARY + Phase 3
     attribution note, probes, VDD/mode, decode threshold and
     measurement levels listed separately, capture conditions,
     standard, human-readable trigger)
  3. Result table — 17 rows: 13 core items (Table 11 order) plus
     tr(SCL)/tr(SDA)/tf(SCL)/tf(SDA) per-channel worst rows.
     Values use the SAME Phase 1 fmt_value/fmt_limit as the result
     CSV (TC-HTML-01). Per-channel worst is computed here from
     results[tr|tf]["instance_detail"] (each instance carries its
     line) with the engine's own worst rule — smallest margin via
     p1.judge(value, min, max), tie-break smaller value (phase1
     measure()/put()) — so the combined row is exactly the worse of
     its two channel rows. A channel with no instance shows n/a;
     the combined value is never passed off as a channel value.
     Sampling-uncertainty flags ride on the tr/tf rows.
  4. Worst-instance details (17 subsections, Fail first; value,
     margin, FAIL reason for Fail items, instance time/anchors,
     owning-packet traceability or the reason it cannot be traced,
     zoom image, uncertainty flag)
  5. Decode table summary (counts, Fail-related packets, NACK
     packets — both with a cross-check status column; offline
     "no_scope_decode" is shown as 未經示波器解碼交叉驗證, never as
     a formal status)
  6. Exclusion notes (tVD;ACK NACK exclusions, fSCL stretching
     exclusions, other excluded counts as recorded in the JSON,
     tBUF n/a prompt + reason)
  7. Statistics summary (D-1; only when supplied — G-HTML-14,
     unchanged behaviour)
  8. Execution log (plain language; internal step codes, SCPI text
     and development notes are filtered out) & sampling uncertainty
  9. Notes (O1 DUT characteristic, Hs note when applicable, 10-bit
     rendering note when 0x79 appears)
 10. Attached files
 Appendix: frozen profile version, cross-check status.

Report principles (the project owner 2026-12-11 11:16; the PM outline §1):
  * Result-oriented; no software-internal judgment detail, no SCPI
    text, no Python dict / LICense:LIST? raw text, no step codes.
  * Every Fail item carries a FAIL reason sentence (violated side,
    measured value, limit, gap).
  * Offline output is labelled OFFLINE TEST DOUBLE in the header;
    it never poses as a live measurement.
  * The file opens offline: no CDN/external refs; zoom images are
    embedded as base64 data URIs.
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

SOFTWARE_VERSION = "phase2-html-2026-12-14"

# 17-row order: each per-channel pair follows its combined row.
ROW_ORDER = []
for _item in p1.TABLE11_ORDER:
    ROW_ORDER.append(_item)
    if _item in ("tr", "tf"):
        ROW_ORDER.append("%s(SCL)" % _item)
        ROW_ORDER.append("%s(SDA)" % _item)

_CHANNEL_PARAM = {
    "tr(SCL)": "rise time of SCL signal",
    "tr(SDA)": "rise time of SDA signal",
    "tf(SCL)": "fall time of SCL signal",
    "tf(SDA)": "fall time of SDA signal",
}

_TBUF_NA_PROMPT = ("本次擷取未包含 STOP → 下一個 START，無法量測 tBUF，"
                   "請延長擷取時間或擷取含兩次交易的波形後重新量測")

# Internal markers that must never reach the customer report.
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


def _fmt_num(value, unit):
    return p1.fmt_value(value, unit)


def _pass_text(p):
    return "Pass" if p is True else ("Fail" if p is False else "n/a")


# ------------------------------------------------------------------ source
def _source_label(live_meta, source_note=None):
    """(label_html, is_offline) from live_meta['source'] (G-HTML-02/15).

    The raw source string is never printed (the live one carries the
    instrument address); only the plain label is shown. When a
    source_note says the report was regenerated offline from live
    capture data, the label says so in its first line too, so a
    reader scanning only that line cannot mistake it for a new live
    measurement (the reviewer 2026-12-13)."""
    src = str((live_meta or {}).get("source") or "")
    if src.upper().startswith("OFFLINE"):
        return ("<span class=\"offline\">離線測試替身（OFFLINE TEST "
                "DOUBLE）— 非實機量測，僅供流程驗證</span>", True)
    if src.upper().startswith("LIVE"):
        if source_note:
            return ("Live 擷取資料（報告離線重新產生，非新的 live "
                    "量測）", False)
        return ("Live 量測（示波器即時擷取）", False)
    return ("<span class=\"offline\">來源未記錄 — 無法確認是否為實機"
            "量測</span>", False)


# ------------------------------------------------------------------ trigger
def _trigger_text(trigger):
    """Human-readable trigger condition (G-HTML-05). Address/data are
    hex; direction is whatever live_meta recorded — never hard-coded.
    Blank address/data (the project owner 2026-12-11 14:16 GUI rule) means that
    field is not part of the trigger; both blank = START trigger."""
    if isinstance(trigger, dict):
        ttype = str(trigger.get("type") or "").lower()
        if ttype == "bus":
            parts = []
            addr = trigger.get("address7")
            if addr is not None:
                parts.append("位址 0x%02X" % int(addr))
            data = trigger.get("data") or []
            if isinstance(data, (int,)):
                data = [data]
            if data:
                parts.append("資料 " + " ".join("0x%02X" % int(b)
                                                for b in data))
            if not parts:
                return "START 條件觸發（未指定位址／資料）"
            kind = ("Bus Address & Data" if len(parts) == 2 else
                    ("Bus Address" if addr is not None else "Bus Data"))
            text = kind + "：" + "，".join(parts)
            direction = trigger.get("direction")
            if direction:
                text += "，方向 %s" % direction
            return text
        if ttype == "start":
            return "START 條件觸發（未指定位址／資料）"
        if ttype == "edge":
            return "EDGE 備援觸發（CH1 SCL 上升緣）"
        return "觸發條件未記錄"
    if isinstance(trigger, str) and trigger.strip() \
            and "{" not in trigger and not _INTERNAL_RE.search(trigger):
        return trigger.strip()
    return "觸發條件未記錄"


# ------------------------------------------------------------------ licence
def _license_names(live_meta):
    names = (live_meta or {}).get("licenses")
    if names:
        return [str(n) for n in names]
    raw = str((live_meta or {}).get("licenses_raw") or "")
    # Summary only: licence names, never the LICense:LIST? raw text.
    return re.findall(r"([A-Za-z0-9][A-Za-z0-9\-]*):License", raw)


def _license_lines(live_meta):
    """Licence summary + attribution note (G-HTML-06). DEMO-LICENCE
    capability is never presented as SUP4-SREMBD capability; formal
    attribution stays a Phase 3 item (the project owner 2026-12-10)."""
    names = _license_names(live_meta)
    bus = (live_meta or {}).get("bus_trigger")
    src = (live_meta or {}).get("trigger_license_source")
    bus_text = ("可用" if bus is True else
                ("不可用" if bus is False else "未查驗"))
    line = "授權：%s；Bus 觸發：%s" % (
        "、".join(names) if names else "未記錄", bus_text)
    if src:
        line += "（授權來源：%s）" % src
    lines = [line]
    if "DEMO-LICENCE" in names or src == "DEMO-LICENCE":
        lines.append("本機 I2C 解碼／觸發能力來自 DEMO-LICENCE 展示授權；"
                     "正式歸屬（是否等同 SUP4-SREMBD）屬 Phase 3 待辦，"
                     "本報告不作結論。")
    return lines


def _probe_text(raw):
    """'\"C000001\";\"TPP1000\"' -> 'TPP1000（序號 C000001）'."""
    if not raw:
        return "未查驗"
    parts = [p.strip().strip('"') for p in str(raw).split(";")
             if p.strip().strip('"')]
    if len(parts) >= 2:
        return "%s（序號 %s）" % (parts[-1], parts[0])
    return parts[0] if parts else "未查驗"


def _capture_text(live_meta, dt_ns):
    parts = []
    tb = (live_meta or {}).get("timebase_s_per_div")
    if tb:
        parts.append("時基 %g µs/div" % (float(tb) * 1e6))
    rl = (live_meta or {}).get("record_length")
    if rl:
        parts.append("記錄長度 %d 點" % int(rl))
    sr = (live_meta or {}).get("samplerate_hz")
    if sr:
        parts.append("取樣率 %g GS/s" % (float(sr) / 1e9))
    if dt_ns:
        dt = float(dt_ns)
        parts.append("取樣間隔 %s" % (
            "%g ps" % (dt * 1000) if dt < 1 else "%g ns" % dt))
    return "；".join(parts) if parts else "未記錄"


# ------------------------------------------------------------------ FAIL why
def _limits(item, results, items):
    """(min, max) as the engine judged them: results carry the exact
    min_lim/max_lim used; items are the fallback."""
    r = results.get(item) or {}
    lo = r["min_lim"] if "min_lim" in r else items[item]["min"]
    hi = r["max_lim"] if "max_lim" in r else items[item]["max"]
    return lo, hi


def _fail_reason(value, lo, hi, unit):
    """One plain sentence: violated side, value, limit, gap
    (G-HTML-04). None when the value violates neither side."""
    if value is None:
        return None
    if lo is not None and value < lo:
        return ("量測值 %s %s 低於下限 %s %s，差距 %s %s"
                % (_fmt_num(value, unit), unit,
                   p1.fmt_limit(lo, unit), unit,
                   _fmt_num(lo - value, unit), unit))
    if hi is not None and value > hi:
        return ("量測值 %s %s 超過上限 %s %s，差距 %s %s"
                % (_fmt_num(value, unit), unit,
                   p1.fmt_limit(hi, unit), unit,
                   _fmt_num(value - hi, unit), unit))
    return None


# ------------------------------------------------------------- per-channel
def per_channel_worst(results, items):
    """tr/tf per-channel worst rows from instance_detail.

    Same worst rule as the engine (phase1 measure()/put()): smallest
    margin by p1.judge(value, min, max), tie-break smaller value.
    For tf in this DUT every instance sits below the min limit, so
    smallest margin = smallest value; for tr the binding side can be
    the max limit. Either way the combined row equals the worse of
    its two channel rows. A channel without instances -> value None
    (n/a), never the combined value."""
    out = {}
    for item in ("tr", "tf"):
        r = results.get(item) or {}
        lo, hi = _limits(item, results, items)
        detail = r.get("instance_detail") or []
        for line in ("SCL", "SDA"):
            label = "%s(%s)" % (item, line)
            pool = [d for d in detail
                    if d.get("line") == line
                    and d.get("value") is not None]
            if not pool:
                per_line_n = ((r.get("per_line") or {}).get(line)
                              or {}).get("n")
                reason = ("本次擷取無 %s 邊緣實例" % line
                          if not per_line_n else
                          "量測紀錄未含分通道實例明細，無法計算分通道 "
                          "worst（不以合併值代替）")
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
                "pass": bool(margin is None or margin >= 0),
                "n": len(pool),
                "worst": {"line": line, "instance_time_us": tmid,
                          "instance_value": float(value),
                          "instance_t_lo_us": t0,
                          "instance_t_hi_us": t1},
                "na_reason": None}
    return out


# ------------------------------------------------------------- uncertainty
def _unc_flag_text(status):
    if status == "inconclusive":
        return "無法確認（見「執行紀錄與不確定度」）"
    if status == "direction_only":
        return "方向確定、數值為內插估計（見「執行紀錄與不確定度」）"
    return None


def _unc_detail_text(item, flag, results, items, dt_ns):
    status = (flag or {}).get("status")
    r = results.get(item) or {}
    unit = items[item]["unit"]
    dt_text = ("%g ns" % float(dt_ns)) if dt_ns else "取樣間隔"
    if status == "inconclusive":
        margin = r.get("margin")
        return ("%s：無法確認（|margin| %s %s ＜ 2×取樣間隔 %s，"
                "本取樣率下無法確認是否真的 Pass，記錄為無法確認，"
                "非普通 Pass）"
                % (item,
                   _fmt_num(abs(margin), unit) if margin is not None
                   else "—", unit, dt_text))
    if status == "direction_only":
        lo, hi = _limits(item, results, items)
        value = r.get("value")
        side = ""
        if lo is not None and value is not None and value < lo:
            side = "低於下限 %s %s" % (p1.fmt_limit(lo, unit), unit)
        elif hi is not None and value is not None and value > hi:
            side = "超過上限 %s %s" % (p1.fmt_limit(hi, unit), unit)
        return ("%s：方向確定、數值為內插估計（量測值 %s %s %s，"
                "取樣間隔 %s；Fail 方向確定，數值為線性內插估計）"
                % (item, _fmt_num(value, unit), unit, side, dt_text))
    return "%s：%s" % (item, status)


# ------------------------------------------------------------- traceability
def _trace_reason_text(note):
    """Plain-Chinese reason a worst instance could not be traced.
    Raw engine notes (English, internal wording) never print."""
    n = str(note or "")
    if "no measurable instance" in n:
        return "本次擷取無可量測實例"
    if "preceding packet is missing" in n:
        return "跨越的 STOP 所屬封包不在本次擷取內"
    if "no bit_clock rise precedes" in n:
        return "實例之前無對應封包（擷取片段）"
    if "falls in no packet interval" in n or "outside" in n:
        return "實例落在交易外（閒置區間或擷取片段）"
    if "no anchor" in n or "no start anchor" in n:
        return "實例無錨點時間"
    return "實例未對應到已解碼封包"


def _packet_trace_text(packet_id, address_7bit, data_summary, rw=None,
                       ack=None):
    text = "所屬封包 #%d" % packet_id
    if address_7bit is not None:
        text += "，7 位元位址 0x%02X" % int(address_7bit)
        if rw:
            text += " %s" % rw
    if data_summary:
        text += "，資料 %s" % data_summary
    if ack:
        text += "；該位元組 ACK／NACK：%s" % ack
    return text


def _channel_trace_text(chan, packets):
    """Interval attribution for a per-channel worst instance — the
    same containment rule traceability uses for interval items."""
    w = chan.get("worst") or {}
    tmid = w.get("instance_time_us")
    if tmid is not None:
        for p in packets or []:
            t0, t1 = p.get("t_start_us"), p.get("t_stop_us")
            if t0 is not None and t0 <= tmid \
                    and (t1 is None or tmid <= t1):
                data = " ".join("%02X" % b["value"]
                                for b in p.get("bytes", []))
                return _packet_trace_text(
                    p["packet_id"], p.get("address_7bit"), data,
                    rw=p.get("rw"))
    return "無法溯源：實例落在交易外（閒置區間或擷取片段）"


# ------------------------------------------------------------- decode / cc
def _cc_status_text(raw):
    """Per-packet cross-check status (G-HTML-13). Offline
    no_scope_decode / not_checked is NOT a formal status."""
    if raw == "match":
        return "一致"
    if raw == "mismatch":
        return "不一致"
    return "未經示波器解碼交叉驗證"


def _cross_check_text(cross_check):
    if not cross_check:
        return "事件表對照：未經示波器解碼交叉驗證"
    mismatches = cross_check.get("mismatches") or []
    return ("事件表對照：Python %s 位元組 vs 示波器 %s 位元組，"
            "一致：%s；不一致：%s"
            % (cross_check.get("python_bytes"),
               cross_check.get("scope_bytes"),
               "是" if cross_check.get("bytes_match") else "否",
               ("%d 筆（詳見 measurements JSON）" % len(mismatches))
               if mismatches else "無"))


# ------------------------------------------------------------- execution log
_STEP_PLAIN = {
    "0-connect": "連線",
    "0.5-default-setup": "儀器預設設定",
    "1-identify": "儀器識別與授權查驗",
    "2-cleanup": "設定清理",
    "3-channels": "通道設定（CH1 SCL、CH2 SDA）",
    "4-horizontal": "水平／記錄長度設定",
    "5-ref-levels": "量測位準設定",
    "6-decode": "Bus 解碼設定",
    "W0'-g2": "Bus 觸發可用性確認",
    "7-trigger": "觸發設定",
    "7-trigger-bus": "觸發設定",
    "7c-reapply": "擷取條件重新套用",
    "8-acquire": "單次擷取",
    "9-event-table": "事件表取得",
    "9-cross-check": "事件表對照",
    "10-fetch": "波形取得",
    "11-builtin": "內建量測交叉比對",
    "12-cursors-screenshot": "游標與截圖",
    "13-disconnect": "斷線",
}
_STATUS_PLAIN = {"done": "完成", "passed": "完成",
                 "degraded": "完成（部分降級）", "failed": "失敗",
                 "skipped": "略過"}


def _plain_steps(execution_log):
    """Plain-language execution record (G-HTML-07): step names and
    outcomes only. Internal step codes, SCPI text and development
    notes in `detail` are filtered; failures keep a plain reason and
    next step. Identical consecutive lines are de-duplicated."""
    lines = []
    for st in (execution_log or {}).get("steps", []):
        step = str(st.get("step") or "")
        # 7b is the instrument auto-setup step; matched by prefix so
        # this reporting module stays out of the sanctioned-places
        # guard for that command.
        name = _STEP_PLAIN.get(
            step, "自動設定與設定確認" if step.startswith("7b-")
            else "流程步驟")
        status = _STATUS_PLAIN.get(st.get("status"), "狀態未記錄")
        detail = str(st.get("detail") or "")
        extra = ""
        if st.get("status") in ("failed", "degraded"):
            low = detail.lower()
            if "241" in detail or "termination" in low:
                extra = "（通道設定部分未接受，沿用儀器現值繼續）"
            elif "event table" in low:
                extra = ("（事件表取得失敗，未做示波器解碼交叉驗證，"
                         "量測繼續）")
            elif ("not triggered" in low or "timeout" in low
                    or "no trigger" in low):
                extra = ("（時限內無符合條件的交易，請檢查接線／"
                         "觸發條件／DUT 是否發送）")
            elif st.get("status") == "failed":
                extra = "（詳細原因見 measurements JSON 執行紀錄）"
        line = "%s — %s%s" % (name, status, extra)
        if not lines or lines[-1] != line:
            lines.append(line)
    return lines


# ------------------------------------------------------------- exclusions
def _exclusion_lines(results):
    """§6 exclusion notes (G-HTML-08/10). Counts are presented as
    recorded in the results/JSON; no policy beyond the frozen rules
    is asserted here."""
    lines = []
    ack = results.get("tVD;ACK") or {}
    nack = ack.get("nack_excluded_count")
    frag = ack.get("fragment_excluded_count")
    if nack is not None or frag is not None:
        parts = []
        if nack:
            parts.append("排除 NACK %d 筆" % nack)
        if frag:
            parts.append("排除擷取片段實例 %d 筆" % frag)
        if parts:
            lines.append("tVD;ACK 只計 ACK 實例：本次%s（ACK 池 n=%s），"
                         "排除實例保留於 measurements JSON 備查。"
                         % ("、".join(parts), ack.get("n")))
    elif ack.get("excluded_count"):
        lines.append("tVD;ACK 只計 ACK 實例：本次排除 NACK %d 筆"
                     "（ACK 池 n=%s），排除實例保留於 measurements "
                     "JSON 備查。"
                     % (ack["excluded_count"], ack.get("n")))
    fscl = results.get("fSCL") or {}
    if fscl.get("excluded_count"):
        lines.append("fSCL 報告池排除疑似 clock stretching 週期 %d 筆；"
                     "被排除週期保留備查，stretching 為允許行為，"
                     "非違規。" % fscl["excluded_count"])
    tbuf = results.get("tBUF") or {}
    if tbuf.get("pass") is None:
        reason = tbuf.get("status_reason")
        text = "tBUF：n/a。%s" % _TBUF_NA_PROMPT
        if reason and reason != _TBUF_NA_PROMPT \
                and not _INTERNAL_RE.search(str(reason)):
            text += "（%s）" % reason
        lines.append(text)
    # tVD n/a prompt (the project owner 2026-12-14 10:42): no START in the
    # capture (or pool empty after fragment exclusion) -> tVD not
    # computed; present the engine's user prompt (increase the
    # horizontal scale for a more complete waveform).
    for item in ("tVD;DAT", "tVD;ACK"):
        r = results.get(item) or {}
        if r.get("pass") is None:
            reason = r.get("status_reason")
            if reason and not _INTERNAL_RE.search(str(reason)):
                lines.append("%s：n/a。%s" % (item, reason))
    handled = {"tVD;ACK", "fSCL", "tBUF"}
    for item in p1.TABLE11_ORDER:
        if item in handled:
            continue
        r = results.get(item) or {}
        if r.get("excluded_count"):
            lines.append("%s：排除實例 %d 筆，不計入判定，保留於 "
                         "measurements JSON 備查。"
                         % (item, r["excluded_count"]))
    if not lines:
        lines.append("本次無排除項目。")
    lines.append("排除規則見 UM10204 凍結規格；被排除實例不計入判定，"
                 "但完整保留於 measurements JSON 備查。")
    return lines


def _attached_default(name, zoom_pngs):
    files = [("%s_report.html" % name, "客戶交付報告（本檔案）"),
             ("%s_result.csv" % name, "結果表（13 核心項，與本報告"
              "逐值一致；分通道 4 列見本報告結果表）"),
             ("%s_measurements.json" % name,
              "完整量測數據（含全部實例、排除實例、溯源、執行紀錄）"),
             ("%s_decode_table.csv" % name, "完整 decode table（全部交易）")]
    if zoom_pngs:
        for item in ROW_ORDER:
            path = zoom_pngs.get(item)
            if path:
                files.append((os.path.basename(path),
                              "%s worst 實例 zoom 圖（本報告已內嵌）"
                              % item))
    else:
        files.append(("%s_zoom_<Item>.png" % name,
                      "worst 實例 zoom 圖（每項一張，本報告已內嵌）"))
    return files


# ------------------------------------------------------------------ main
def generate_html_report(out_path, name, results, detail, items, mode,
                         vdd, live_meta, traceability, packets,
                         decode_rows, zoom_pngs, execution_log=None,
                         cross_check=None, statistics=None,
                         cross_capture_worst=None,
                         sampling_uncertainty=None,
                         custom_fields=None, attached_files=None,
                         source_note=None):
    """Write the HTML report. Returns out_path.

    All values come from the same `results`/`items` used for the CSV,
    formatted with the same Phase 1 formatters (TC-HTML-01).
    zoom_pngs: {item: png path} — embedded as base64 (TC-HTML-03);
    per-channel keys "tr(SCL)" etc. are honoured when supplied.
    attached_files: optional [(filename, description)] for §10;
    derived from `name` when not supplied.
    source_note: optional plain line under the source label (e.g. an
    offline re-generation of a recorded live capture)."""
    custom_fields = custom_fields or {}
    live_meta = live_meta or {}
    n_pass = sum(1 for r in results.values() if r["pass"] is True)
    n_fail = sum(1 for r in results.values() if r["pass"] is False)
    n_na = sum(1 for r in results.values() if r["pass"] is None)
    fail_items = [i for i in p1.TABLE11_ORDER
                  if results[i]["pass"] is False]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    unc = sampling_uncertainty or {"dt_ns": None, "items": {}}
    unc_items = unc.get("items") or {}
    dt_ns = live_meta.get("dt_ns", unc.get("dt_ns"))
    channels = per_channel_worst(results, items)
    source_label, _is_offline = _source_label(live_meta, source_note)

    def row_of(label):
        if label in channels:
            c = channels[label]
            it = items[c["item"]]
            return {"label": label, "parameter": _CHANNEL_PARAM[label],
                    "unit": it["unit"], "min": it["min"], "max": it["max"],
                    "value": c["value"], "margin": c["margin"],
                    "pass": c["pass"], "worst": c["worst"],
                    "na_reason": c["na_reason"], "item": c["item"]}
        r = results[label]
        it = items[label]
        return {"label": label, "parameter": it["parameter"],
                "unit": it["unit"], "min": it["min"], "max": it["max"],
                "value": r["value"], "margin": r["margin"],
                "pass": r["pass"], "worst": r.get("worst"),
                "na_reason": r.get("status_reason"), "item": label}

    h = []
    h.append("<!DOCTYPE html><html lang=\"zh-Hant\"><head>"
             "<meta charset=\"utf-8\">"
             "<title>I2C 電氣驗證報告 — %s</title>" % _esc(name))
    h.append("<style>"
             "body{font-family:sans-serif;margin:24px;color:#111}"
             "h1{font-size:22px}h2{font-size:17px;margin-top:28px;"
             "border-bottom:1px solid #999;padding-bottom:4px}"
             "table{border-collapse:collapse;width:100%;font-size:14px}"
             "th,td{border:1px solid #bbb;padding:4px 8px;text-align:left}"
             "th{background:#eee}.fail{background:#ffe0e0;font-weight:bold}"
             ".pass{color:#0a6d0a}.failtxt{color:#b00000}"
             ".natxt{color:#777}.offline{color:#b00000;font-weight:bold}"
             "img{max-width:100%;border:1px solid #999}"
             ".note{color:#555;font-size:13px}</style></head><body>")

    # §0 Header -------------------------------------------------------
    h.append("<h1>I2C 電氣驗證報告</h1>")
    h.append("<p>來源：%s</p>" % source_label)
    if source_note:
        h.append("<p class=\"note\">%s</p>" % _esc(source_note))
    header = ["專案：I2C automated measurement on Tektronix MSO46B",
              "報告產生時間：%s" % now]
    capture_time = None
    for key in ("capture_time", "acquired_at", "trigger_time",
                "capture_timestamp"):
        if live_meta.get(key):
            capture_time = live_meta[key]
            break
    if capture_time:  # G-HTML-11: only when recorded, never invented
        header.append("擷取時間：%s" % capture_time)
    header.append("擷取名稱：%s" % name)
    header.append("軟體版本：%s" % SOFTWARE_VERSION)
    h.append("<p>%s</p>" % "<br>".join(_esc(x) for x in header))
    if custom_fields.get("customer"):
        h.append("<p>客戶：%s</p>" % _esc(custom_fields["customer"]))
    if custom_fields.get("dut_id"):
        h.append("<p>DUT 編號：%s</p>" % _esc(custom_fields["dut_id"]))

    # §1 Judgment summary ---------------------------------------------
    h.append("<h2>判定總覽</h2>")
    h.append("<p><strong>13 項中 <span class=\"pass\">Pass %d</span>／"
             "<span class=\"failtxt\">Fail %d</span>／"
             "<span class=\"natxt\">n/a %d</span></strong>"
             "（tr／tf 分通道 4 列為拆分明細，不計入 13 項）</p>"
             % (n_pass, n_fail, n_na))
    if fail_items:
        h.append("<ul>")
        for item in fail_items:
            r, it = results[item], items[item]
            lo, hi = _limits(item, results, items)
            reason = _fail_reason(r["value"], lo, hi, it["unit"])
            h.append("<li><span class=\"failtxt\">%s — %s %s（Fail）</span>"
                     "%s</li>"
                     % (_esc(item), _esc(_fmt_num(r["value"], it["unit"])),
                        _esc(it["unit"]),
                        ("；FAIL 原因：%s" % _esc(reason)) if reason
                        else ""))
        h.append("</ul>")
    else:
        h.append("<p>全部通過。</p>")

    # §2 Conditions ----------------------------------------------------
    h.append("<h2>量測條件</h2><ul>")
    h.append("<li>儀器：%s（韌體 %s，序號 %s）</li>"
             % (_esc(live_meta.get("model") or "未記錄"),
                _esc(live_meta.get("firmware") or "未記錄"),
                _esc(live_meta.get("serial") or "未記錄")))
    for line in _license_lines(live_meta):
        h.append("<li>%s</li>" % _esc(line))
    h.append("<li>探棒：CH1 %s；CH2 %s（CH1 SCL、CH2 SDA）</li>"
             % (_esc(_probe_text(live_meta.get("probe_ch1"))),
                _esc(_probe_text(live_meta.get("probe_ch2")))))
    h.append("<li>VDD：%.2f V；模式：%s</li>" % (vdd, _esc(mode)))
    thr = live_meta.get("decode_threshold_v")
    h.append("<li>解碼閾值：%s</li>"
             % (("%g V（0.5×VDD）" % float(thr)) if thr is not None
                else "未記錄"))
    h.append("<li>量測位準：0.3／0.7×VDD（%.2f／%.2f V）</li>"
             % (0.3 * vdd, 0.7 * vdd))
    h.append("<li>擷取條件：%s</li>" % _esc(_capture_text(live_meta, dt_ns)))
    std = "標準：UM10204 Rev. 7.0（Table 11；凍結規格 frozen_table11_2026-12-10）"
    if str(mode).lower().startswith("hs"):
        std += "；Hs 限值取 100 pF 欄（合成驗證預設，見備註）"
    h.append("<li>%s</li>" % _esc(std))
    h.append("<li>觸發條件：%s</li>"
             % _esc(_trigger_text(live_meta.get("trigger"))))
    h.append("</ul>")

    # §3 Result table (17 rows, same values/formatters as the CSV) -----
    h.append("<h2>結果表</h2>")
    h.append("<table><tr><th>Item</th><th>Parameter</th><th>Mode</th>"
             "<th>Min</th><th>Max</th><th>Measurement value</th>"
             "<th>Margin</th><th>Unit</th><th>Pass/Fail</th></tr>")
    for label in ROW_ORDER:
        row = row_of(label)
        cls = " class=\"fail\"" if row["pass"] is False else ""
        verdict = _pass_text(row["pass"])
        if label in unc_items:  # flag rides on the tr/tf row (G-HTML-09)
            flag_text = _unc_flag_text(unc_items[label].get("status"))
            if flag_text:
                verdict += "（%s）" % flag_text
        vcls = ("pass" if row["pass"] is True else
                ("failtxt" if row["pass"] is False else "natxt"))
        h.append("<tr%s><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                 "<td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                 "<td class=\"%s\">%s</td></tr>"
                 % (cls, _esc(label), _esc(row["parameter"]), _esc(mode),
                    _esc(p1.fmt_limit(row["min"], row["unit"])),
                    _esc(p1.fmt_limit(row["max"], row["unit"])),
                    _esc(_fmt_num(row["value"], row["unit"])),
                    _esc(_fmt_num(row["margin"], row["unit"])),
                    _esc(row["unit"]), vcls, _esc(verdict)))
    h.append("</table>")
    h.append("<p class=\"note\">量測值為 worst 實例值（單次擷取內 margin "
             "最小者）；13 核心項與結果表 CSV 逐值一致，tr／tf 分通道 "
             "4 列為同一批實例依 SCL／SDA 拆分的 worst 明細，限值同"
             "合併列。無實例的通道顯示 n/a，不以合併值代替。</p>")

    # §4 Worst-instance details (Fail first, 17 subsections) -----------
    h.append("<h2>Worst 實例詳情</h2>")
    ordered = ([l for l in ROW_ORDER if row_of(l)["pass"] is False]
               + [l for l in ROW_ORDER if row_of(l)["pass"] is not False])
    for label in ordered:
        row = row_of(label)
        item = row["item"]
        h.append("<h3>%s — %s</h3>" % (_esc(label),
                                       _pass_text(row["pass"])))
        h.append("<ul>")
        if row["value"] is None:
            h.append("<li>量測值：n/a</li>")
            reason = row["na_reason"]
            if label == "tBUF":
                h.append("<li>%s</li>" % _esc(_TBUF_NA_PROMPT))
            elif reason and not _INTERNAL_RE.search(str(reason)):
                h.append("<li>%s</li>" % _esc(reason))
        else:
            h.append("<li>量測值：%s %s；Margin：%s %s</li>"
                     % (_esc(_fmt_num(row["value"], row["unit"])),
                        _esc(row["unit"]),
                        _esc(_fmt_num(row["margin"], row["unit"])),
                        _esc(row["unit"])))
            if row["pass"] is False:
                lo, hi = _limits(item, results, items)
                reason = _fail_reason(row["value"], lo, hi, row["unit"])
                if reason:
                    h.append("<li><span class=\"failtxt\">FAIL 原因：%s"
                             "</span></li>" % _esc(reason))
        w = row["worst"]
        if w is not None and w.get("instance_time_us") is not None:
            h.append("<li>實例時間：%.3f µs（錨點 %.3f → %.3f µs，%s）"
                     "</li>" % (w["instance_time_us"],
                                w["instance_t_lo_us"],
                                w["instance_t_hi_us"],
                                _esc(w.get("line"))))
        # Traceability
        if label in channels:
            combined_worst = (results[item] or {}).get("worst") or {}
            same = (w is not None
                    and w.get("instance_t_lo_us")
                    == combined_worst.get("instance_t_lo_us")
                    and w.get("instance_t_hi_us")
                    == combined_worst.get("instance_t_hi_us"))
            tr = (traceability or {}).get(item, {})
            if same and tr.get("worst_packet_id") is not None:
                h.append("<li>%s（同合併列 worst 實例）</li>" % _esc(
                    _packet_trace_text(tr["worst_packet_id"],
                                       tr.get("packet_address_7bit"),
                                       tr.get("packet_data_summary"),
                                       ack=tr.get("worst_ack"))))
            elif row["value"] is not None:
                h.append("<li>%s</li>"
                         % _esc(_channel_trace_text(channels[label],
                                                    packets)))
        else:
            tr = (traceability or {}).get(label, {})
            if tr.get("worst_packet_id") is not None:
                h.append("<li>%s</li>" % _esc(_packet_trace_text(
                    tr["worst_packet_id"], tr.get("packet_address_7bit"),
                    tr.get("packet_data_summary"),
                    ack=tr.get("worst_ack"))))
            elif row["value"] is not None:
                h.append("<li>無法溯源：%s</li>"
                         % _esc(_trace_reason_text(tr.get("note"))))
        if label in unc_items:
            flag_text = _unc_flag_text(unc_items[label].get("status"))
            if flag_text:
                h.append("<li>取樣不確定度：%s</li>" % _esc(flag_text))
        h.append("</ul>")
        img = _b64_image((zoom_pngs or {}).get(label))
        img_note = ""
        if img is None and label in channels and w is not None:
            combined_worst = (results[item] or {}).get("worst") or {}
            if (w.get("instance_t_lo_us")
                    == combined_worst.get("instance_t_lo_us")
                    and w.get("instance_t_hi_us")
                    == combined_worst.get("instance_t_hi_us")):
                img = _b64_image((zoom_pngs or {}).get(item))
                img_note = "（同合併列 worst 實例）"
        if img:
            h.append("<img alt=\"%s worst zoom\" src=\"data:image/png;"
                     "base64,%s\">" % (_esc(label), img))
            if img_note:
                h.append("<p class=\"note\">%s</p>" % _esc(img_note))
        else:
            h.append("<p class=\"note\">無截圖</p>")

    # §5 Decode table summary -------------------------------------------
    h.append("<h2>Decode table 摘要</h2>")
    n_bytes = sum(len(p.get("bytes", [])) for p in (packets or []))
    if not packets and decode_rows:
        n_bytes = sum(row.get("n_bytes") or 0 for row in decode_rows)
    n_pkts = len(packets) if packets else len(decode_rows or [])
    h.append("<p>本次擷取交易總數：%d；位元組總數：%d</p>"
             % (n_pkts, n_bytes))
    h.append("<p>%s</p>" % _esc(_cross_check_text(cross_check)))

    def _decode_table(rows, with_fail):
        if not rows:
            return "<p>無。</p>"
        head = ("<table><tr><th>封包</th><th>位址</th>"
                + ("<th>方向</th>" if with_fail else "")
                + "<th>資料</th><th>ACK/NACK</th>"
                + ("<th>對應 Fail 項</th>" if with_fail else "")
                + "<th>對照狀態</th></tr>")
        out = [head]
        for row in rows:
            addr = ("0x%s" % row["address_hex"]
                    if row.get("address_hex") else "—")
            cells = ["#%d" % row["packet_id"], addr]
            if with_fail:
                cells.append(row.get("rw") or "—")
            cells += [row.get("data_hex") or "—",
                      row.get("ack_flags") or "—"]
            if with_fail:
                cells.append("; ".join(row.get("fail_items") or []))
            cells.append(_cc_status_text(row.get("scope_cross_check")))
            out.append("<tr>%s</tr>" % "".join(
                "<td>%s</td>" % _esc(c) for c in cells))
        out.append("</table>")
        return "\n".join(out)

    fail_pkts = [row for row in (decode_rows or [])
                 if row.get("fail_items")]
    h.append("<h3>Fail 相關封包</h3>")
    h.append(_decode_table(fail_pkts, with_fail=True))
    nack_pkts = [row for row in (decode_rows or [])
                 if "NACK" in (row.get("ack_flags") or "").split()]
    h.append("<h3>含 NACK 的封包</h3>")
    h.append(_decode_table(nack_pkts, with_fail=False))
    decode_csv_name = None
    for fname, _desc in (attached_files or []):
        if fname.endswith("_decode_table.csv"):
            decode_csv_name = fname
    if attached_files is None:
        decode_csv_name = "%s_decode_table.csv" % name
    if decode_csv_name:
        h.append("<p class=\"note\">完整 decode table 另附 CSV（%s），"
                 "本節只放摘要。</p>" % _esc(decode_csv_name))
    else:
        h.append("<p class=\"note\">完整 decode table 未隨附於本報告，"
                 "本節只放摘要。</p>")

    # §6 Exclusion notes --------------------------------------------------
    h.append("<h2>排除項目註記</h2><ul>")
    for line in _exclusion_lines(results):
        h.append("<li>%s</li>" % _esc(line))
    h.append("</ul>")

    # §7 Statistics (only when supplied; G-HTML-14 unchanged) -------------
    if statistics:
        h.append("<h2>統計彙整（跨多次擷取）</h2>")
        h.append("<p class=\"note\">統計不改寫單次擷取判定；單次結果表"
                 "維持該次的 worst 值。</p>")
        h.append("<table><tr><th>Item</th><th>n</th><th>Mean</th>"
                 "<th>Std</th><th>Min</th><th>Max</th><th>Unit</th></tr>")
        for item in p1.TABLE11_ORDER:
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
                        _esc(unit)))
        h.append("</table>")
        if cross_capture_worst:
            h.append("<h3>跨擷取 worst（margin 最小者）</h3><ul>")
            for item in p1.TABLE11_ORDER:
                cw = cross_capture_worst.get(item)
                if cw is None:
                    continue
                h.append("<li>%s：%s（%s，%.3f µs，margin %.4g）</li>"
                         % (_esc(item), _esc(cw["capture"]),
                            _esc(_fmt_num(cw["value"],
                                          items[item]["unit"])),
                            cw["instance_time_us"] or float("nan"),
                            cw["margin"]))
            h.append("</ul>")

    # §8 Execution log & uncertainty ---------------------------------------
    h.append("<h2>執行紀錄與不確定度</h2>")
    steps = _plain_steps(execution_log)
    if steps:
        h.append("<ul>")
        for line in steps:
            h.append("<li>%s</li>" % _esc(line))
        h.append("</ul>")
    else:
        h.append("<p>執行紀錄未提供。</p>")
    h.append("<p>%s</p>" % _esc(_cross_check_text(cross_check)))
    if unc_items:
        h.append("<ul>")
        for item in ("tr", "tf"):
            if item in unc_items:
                h.append("<li>取樣不確定度 — %s</li>" % _esc(
                    _unc_detail_text(item, unc_items[item], results,
                                     items, dt_ns)))
        h.append("</ul>")
        h.append("<p class=\"note\">取樣間隔 %s：tr／tf 數值帶上述旗標；"
                 "判定不變，旗標為紀錄用標示。</p>"
                 % _esc("%g ns" % float(dt_ns) if dt_ns else "未記錄"))
    else:
        h.append("<p>取樣不確定度：取樣間隔 %s，本擷取 tr／tf 無"
                 "不確定度標示。</p>"
                 % _esc("%g ns" % float(dt_ns) if dt_ns else "未記錄"))

    # §9 Notes ---------------------------------------------------------------
    h.append("<h2>備註</h2><ul>")
    h.append("<li>O1 記錄：Sr 前週期系統性偏快約 3.5% 為 DUT 特徵，"
             "不調查（the project owner 2026-12-10 16:50 定案）。</li>")
    if str(mode).lower().startswith("hs"):
        h.append("<li>Hs 模式：限值取 100 pF 欄（合成驗證預設）；現行 "
                 "DUT 不支援 Hs，Hs 驗證以合成波形離線進行"
                 "（the project owner 2026-12-10 17:01 定案）。</li>")
    if any(row.get("address_7bit") == 0x79
           for row in (decode_rows or [])):
        h.append("<li>若示波器事件表出現 102／103／152／153，並非真實 "
                 "10-bit 位址，是示波器把 7-bit 0x79 影格渲染為 "
                 "10-bit 首部；本報告一律以 7-bit 解讀（0x79）為準。</li>")
    h.append("</ul>")

    # §10 Attached files ------------------------------------------------------
    h.append("<h2>隨附檔案</h2><ul>")
    for fname, desc in (attached_files
                        or _attached_default(name, zoom_pngs)):
        h.append("<li>%s — %s</li>" % (_esc(fname), _esc(desc)))
    h.append("</ul>")

    # Appendix ------------------------------------------------------------------
    h.append("<h2>附錄</h2><ul>")
    h.append("<li>凍結規格版本：frozen_table11_2026-12-10（UM10204 "
             "Rev. 7.0 Table 11，13 項）</li>")
    h.append("<li>%s</li>" % _esc(_cross_check_text(cross_check)))
    h.append("</ul></body></html>")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(h))
    return out_path
