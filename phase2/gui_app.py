#!/usr/bin/env python3
"""Desktop GUI wired to the Phase 2 backend (2026-12-14).

Tech choice: tkinter (Python standard library). No GUI framework
was settled in the Phase 2 design; tkinter is the lightest option
that ships with Python on Maintainer' Windows PC, needs no new
dependency, and packages cleanly into the D-9 minimum installer
(PyInstaller). PySide/PyQt would add tens of MB and a licence
question for no functional gain at this scope.

Layout/behaviour follow the dark instrument reskin (Maintainer
2026-12-21): header with page tabs + connection status, footer
status bar; settings page three step cards (1 waveform
source, 2 spec, 3 capture; advanced folds at each card's
bottom, v37.11) + bottom summary bar with Start (F5);
results page verdict
banner, Figure 38 waveform, full-width instance-nav strip
(prev/next/worst, arrow keys), electrical table (13 core rows,
tr/tf nested collapsed) and Bus Decode Results side by side
(v33 scope style: one row per transaction, Address 50:Write
(A0), Ack/Error "--" when normal), FAIL
reason on selection, CSV/PNG/HTML export, n/a prompts,
no internal
judgement detail.

All logic lives in gui_model.py (headless-tested); this module is
widgets + threading. Live work (discovery, S1 flow) runs on a
worker thread; the UI polls a queue and never freezes. The GUI
writes no SCPI itself — discovery / Stage1Flow / finish_live_run
own the instrument.
"""
import os
import queue
import sys
import threading
import time

_PROCESS_T0 = time.perf_counter()  # v37.5 startup timing

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE1 = os.path.join(os.path.dirname(_HERE), "phase1")
for _p in (_HERE, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gui_model  # noqa: E402
import i18n  # noqa: E402
import timing_log  # noqa: E402
from i18n import t  # noqa: E402
from gui_model import MeasurementSettings  # noqa: E402

OUT_DIR = os.path.join(_HERE, "output")
SETTINGS_PATH = os.path.join(_HERE, "settings.json")

# Instrument themes (dark = Maintainer-approved reskin 2026-12-21,
# the default; light added Maintainer 2026-12-23, switchable in the
# header and persisted in settings.json). SDA yellow / SCL cyan
# channel colours and Pass green / Fail red / n/a grey keep the
# same meaning in both; on the light background SDA uses a dark
# amber (#A66A00) and SCL a deep teal (#007A78) so the traces
# stay legible on white (the dark theme's #FFC828 yellow would
# wash out). THEME is the live palette: apply_theme swaps its
# contents in place so every closure reading THEME[...] at draw
# time follows the switch.
THEMES = {
    "dark": {
        "bg": "#171B22", "panel": "#202630", "panel2": "#262D39",
        "line": "#3A4352", "text": "#E8ECF2", "muted": "#96A0AF",
        "accent": "#00AEEF", "on_accent": "#08141C",
        "sda": "#FFC828", "scl": "#40E0D0",
        "pass": "#3DD68C", "fail": "#FF6B6B", "amber": "#FFB020",
        "wave_bg": "#0A0D12", "grid": "#1E242E",
        "fail_bg": "#3A2020", "pass_bg": "#17352A",
        "button_active": "#2E3747", "accent_active": "#33C2F5",
        "selected_bg": "#14425C",
        "banner_fail_bg": "#341E1E", "banner_pass_bg": "#17352A",
        "banner_indet_bg": "#3A2E14",
        "decode_band": "#2A2438", "decode_addr": "#14425C",
    },
    "light": {
        "bg": "#EEF1F5", "panel": "#FFFFFF", "panel2": "#E6EBF1",
        "line": "#B9C2CE", "text": "#16202C", "muted": "#52606F",
        "accent": "#0072BC", "on_accent": "#FFFFFF",
        "sda": "#A66A00", "scl": "#007A78",
        "pass": "#0B7A43", "fail": "#C1272D", "amber": "#96600A",
        "wave_bg": "#FFFFFF", "grid": "#D7DEE7",
        "fail_bg": "#FBE3E3", "pass_bg": "#DFF2E5",
        "button_active": "#D8E0E9", "accent_active": "#0090D4",
        "selected_bg": "#CFE6F5",
        "banner_fail_bg": "#FBE3E3", "banner_pass_bg": "#DFF2E5",
        "banner_indet_bg": "#FFF3CD",
        "decode_band": "#E9E2F5", "decode_addr": "#CFE6F5",
    },
}
THEME = dict(THEMES["dark"])
_theme_name = "dark"


def current_theme_name():
    return _theme_name
FONT = "Microsoft JhengHei"
MONO = "Consolas"


def apply_theme(root, name="dark"):
    """clam-based theme (dark default / light); returns the Style.

    Swaps THEME in place and reconfigures every ttk style, so a
    runtime switch recolours settings + results pages. Widgets
    with explicit colours (canvas, tree tags, banner labels) are
    refreshed by the caller's refresh_theme_widgets."""
    global _theme_name
    from tkinter import ttk
    if name not in THEMES:
        name = "dark"
    _theme_name = name
    THEME.clear()
    THEME.update(THEMES[name])
    c = THEME
    root.configure(bg=c["bg"])
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure(".", background=c["bg"], foreground=c["text"],
                    font=(FONT, 10), bordercolor=c["line"],
                    focuscolor=c["accent"])
    style.configure("TFrame", background=c["bg"])
    style.configure("Card.TFrame", background=c["panel"],
                    borderwidth=1, relief="solid")
    style.configure("Flat.TFrame", background=c["panel"],
                    borderwidth=0, relief="flat")
    style.configure("TLabelframe", background=c["panel"],
                    bordercolor=c["line"], relief="solid",
                    borderwidth=1)
    style.configure("TLabelframe.Label", background=c["panel"],
                    foreground=c["text"], font=(FONT, 12, "bold"))
    style.configure("TLabel", background=c["bg"],
                    foreground=c["text"])
    style.configure("Card.TLabel", background=c["panel"],
                    foreground=c["text"])
    style.configure("Muted.TLabel", background=c["panel"],
                    foreground=c["muted"], font=(FONT, 9))
    style.configure("TButton", background=c["panel2"],
                    foreground=c["text"], bordercolor=c["line"],
                    padding=(12, 6), relief="solid")
    style.map("TButton",
              background=[("active", c["button_active"]),
                          ("disabled", c["panel"])],
              foreground=[("disabled", c["muted"])])
    style.configure("Accent.TButton", background=c["accent"],
                    foreground=c["on_accent"],
                    font=(FONT, 11, "bold"), padding=(16, 8))
    style.map("Accent.TButton",
              background=[("active", c["accent_active"]),
                          ("disabled", c["panel2"])],
              foreground=[("disabled", c["muted"])])
    style.layout("Seg.TRadiobutton",
                 [("Radiobutton.padding",
                   {"sticky": "nswe", "children":
                    [("Radiobutton.label",
                      {"sticky": "nswe"})]})])
    style.configure("Seg.TRadiobutton", background=c["panel2"],
                    foreground=c["muted"], indicatoron=0,
                    padding=(12, 6), borderwidth=1, relief="solid",
                    bordercolor=c["line"])
    style.map("Seg.TRadiobutton",
              background=[("selected", c["accent"]),
                          ("active", c["button_active"]),
                          ("disabled", c["panel"])],
              foreground=[("selected", c["on_accent"]),
                          ("disabled", c["muted"])])
    style.configure("TCheckbutton", background=c["panel"],
                    foreground=c["text"])
    style.map("TCheckbutton",
              background=[("active", c["panel2"]),
                          ("disabled", c["panel"])],
              foreground=[("disabled", c["muted"])])
    style.configure("TEntry", fieldbackground=c["wave_bg"],
                    foreground=c["text"], insertcolor=c["text"],
                    bordercolor=c["line"], padding=(6, 5))
    style.map("TEntry", fieldbackground=[("disabled", c["panel"])],
              foreground=[("disabled", c["muted"])])
    style.configure("TCombobox", fieldbackground=c["wave_bg"],
                    foreground=c["text"], background=c["panel2"],
                    arrowcolor=c["muted"], bordercolor=c["line"],
                    padding=(6, 5))
    style.map("TCombobox",
              fieldbackground=[("readonly", c["wave_bg"]),
                               ("disabled", c["panel"])],
              foreground=[("disabled", c["muted"])])
    root.option_add("*TCombobox*Listbox.background", c["panel"])
    root.option_add("*TCombobox*Listbox.foreground", c["text"])
    root.option_add("*TCombobox*Listbox.selectBackground",
                    c["accent"])
    style.configure("Treeview", background=c["panel"],
                    fieldbackground=c["panel"],
                    foreground=c["text"], rowheight=17,
                    bordercolor=c["line"], font=(MONO, 10))
    style.configure("Treeview.Heading", background=c["panel2"],
                    foreground=c["muted"], font=(FONT, 9, "bold"),
                    relief="flat", padding=(6, 5))
    style.map("Treeview",
              background=[("selected", c["selected_bg"])],
              foreground=[("selected", c["text"])])
    style.configure("TScrollbar", background=c["panel2"],
                    troughcolor=c["panel"], bordercolor=c["line"],
                    arrowcolor=c["muted"])
    style.configure("Horizontal.TScale", background=c["panel"],
                    troughcolor=c["panel2"])
    style.configure("TPanedwindow", background=c["bg"])
    style.configure("BannerFail.TFrame",
                    background=c["banner_fail_bg"],
                    borderwidth=1, relief="solid")
    style.configure("BannerPass.TFrame",
                    background=c["banner_pass_bg"],
                    borderwidth=1, relief="solid")
    style.configure("BannerNa.TFrame", background=c["panel"],
                    borderwidth=1, relief="solid")
    style.configure("BannerIndeterminate.TFrame",
                    background=c["banner_indet_bg"],
                    borderwidth=1, relief="solid")
    return style


# ------------------------------------------------------------------ runners
class DecodeTableBuildError(RuntimeError):
    """Decode-table build failed AFTER the measurement outputs
    were written. Distinct type so the GUI dialog can say the
    measurement CSV/JSON are saved and only the Decode 建表
    failed, instead of the misleading plain 「量測失敗」."""


def _build_decode_rows(results, detail, scope_cross_check,
                       protocol="i2c"):
    """Stage 3 decode rows for the Decode 搜尋 drawer (proposal
    A): packetize -> stamp scope_cross_check -> traceability ->
    build_decode_table, mirroring acquisition.run_full. Callers
    run this AFTER the measurement CSV/JSON are written and let
    any failure surface (GUI error dialog) rather than swallowing
    it into an empty table that would mislead — the saved
    measurement outputs are never lost to a drawer-build error.

    Each row also carries the packet's full address/address_bits
    (presentation only, for the drawer): build_decode_table rows
    only have the 7-bit address_7bit/address_hex, which are None
    for a 10-bit packet, so without this the drawer showed 「—」
    for 10-bit rows (Maintainer 2026-12-14 10-bit display ruling).
    The backend CSV schema and search judgement are untouched —
    search still matches the header/low bytes in data_hex
    (e.g. F2/A5), not the combined 10-bit address (1A5)."""
    import decode_table
    import i2c_phase1 as p1
    from packetizer import build_packets
    from traceability import build_traceability
    try:
        packets = build_packets(detail)["packets"]
        for p in packets:
            p["scope_cross_check"] = scope_cross_check
        traceability = build_traceability(results, detail, packets)
        rows = decode_table.build_decode_table(
            packets, traceability, results,
            p1.decode_declaration(), protocol=protocol)
    except Exception as e:
        raise DecodeTableBuildError(
            t('gui_app.measurement_completed_and_outputs_csv_json_saved') % e) from e
    by_id = {p["packet_id"]: p for p in packets}
    for row in rows:
        # v33 rows are single transactions: address/address_bits
        # already carry the segment's own values from
        # build_decode_table (do NOT overwrite with the
        # packet's first-segment address). Presentation only:
        # exact address-byte positions relative to this row
        # (10-bit pair) so format_decode_row can strip them
        # from Data/Ack. Backend data_hex/search unchanged.
        pkt = by_id.get(row["packet_id"], {})
        segs = pkt.get("segments", [])
        si = row.get("segment_index") or 0
        if si < len(segs):
            seg = segs[si]
            base = seg.get("byte_index_start") or 0
            row["address_byte_indexes"] = sorted(
                i - base
                for i in (seg.get("address_byte_indexes")
                          or []))
    return rows


def _live_decode_table(out, protocol="i2c"):
    """Decode rows for a live run: pass through finish_live_run's
    "decode_table" when it provides one; the current
    run_live.finish_live_run does not build it (only
    acquisition.run_full does), so build it here from the same
    results/detail. The GUI live flow fetches no scope event
    table, so packets are "not_checked" (packetizer rule: live
    without an event table), never "match"."""
    rows = out.get("decode_table")
    if rows is not None:
        return rows
    return _build_decode_rows(out["results"], out["detail"],
                              "not_checked", protocol=protocol)


def _smbus_pack_registry(settings):
    """(pack, registry, order) for SMBus settings, with the
    legacy VIH version applied to the registry copy."""
    from smbus_pack import SMBusProtocolPack, registry_with_vih
    import registry_loader
    pack = SMBusProtocolPack()
    reg = pack.registry()
    if settings.smbus_vih == "legacy":
        reg = registry_with_vih(reg, 2.1)
    return pack, reg, registry_loader.item_order(reg)


def _result_order_registry(protocol, vih_version="current"):
    """(order, registry) for a frozen result protocol; I2C
    returns (None, None) so every I2C path stays byte-identical."""
    if protocol != "smbus":
        return None, None
    from smbus_pack import SMBusProtocolPack, registry_with_vih
    import registry_loader
    reg = SMBusProtocolPack().registry()
    if vih_version == "legacy":
        reg = registry_with_vih(reg, 2.1)
    return registry_loader.item_order(reg), reg


def run_offline_measurement(settings, outdir=OUT_DIR):
    """Offline file -> measure -> outputs. Returns result dict
    with waveform arrays for the preview."""
    import i2c_phase1 as p1
    from live_measure import (measure_live, write_live_outputs,
                              worst_traceability_stub)
    from wfm_isf import load_offline_any
    timing = timing_log.TimingRecorder()
    with timing.segment("file_load"):
        t, ch = load_offline_any(settings.file_path,
                                 settings.file_path2 or None)
    # v37.2: level assessment. A reference WFM can store a
    # clean two-wire signal offset/scale-shifted so its levels
    # never cross VIL/VIH (Tek000_ref1/ref2: -0.57/+0.57 V vs
    # VIL 0.8 V) -- previously that read as 0 packets / all
    # n/a with no explanation. Now: warn with the detected
    # levels, and normalize only when the user opted in.
    from offline_levels import assess_pair, normalize_pair
    _lvl_t0 = time.perf_counter()
    assessment = assess_pair(ch[1], ch[2],
                             settings.vil, settings.vih)
    level_warning = None
    normalization = None
    if not assessment["crosses"]:
        if getattr(settings, "offline_normalize_levels", False) \
                and assessment["normalizable"]:
            rail_v = (3.3 if settings.protocol == "smbus"
                      else settings.vdd)
            ch = dict(ch)
            ch[1], ch[2], normalization = normalize_pair(
                ch[1], ch[2], assessment, rail_v)
        elif assessment["normalizable"]:
            level_warning = i18n.t(
                'gui_app.levels_do_not_cross_thresholds') % (
                    assessment["scl"]["low_v"],
                    assessment["scl"]["high_v"],
                    assessment["sda"]["low_v"],
                    assessment["sda"]["high_v"],
                    assessment["vil_v"], assessment["vih_v"])
    timing.add("level_normalize",
               time.perf_counter() - _lvl_t0)
    pack = None
    if settings.protocol == "smbus":
        pack, _reg, _order = _smbus_pack_registry(settings)
        items = pack.load_items(settings.vdd, settings.smbus_speed)
        with timing.segment("measure_core"):
            results, detail = measure_live(
                t, ch[1], ch[2], settings.vdd,
                settings.smbus_speed, items, pack=pack,
                vih_v=settings.vih_v,
                attribution_premise=bool(getattr(
                    settings, "smbus_attribution_premise",
                    False)))
    else:
        items = p1.load_profile(p1.REGISTRY_PATH, settings.vdd,
                                settings.mode)
        with timing.segment("measure_core"):
            results, detail = measure_live(
                t, ch[1], ch[2], settings.vdd, settings.mode,
                items)
    name = os.path.splitext(
        os.path.basename(settings.file_path))[0]
    # i18n.t: local t is the time array in this function.
    meta = {"source": i18n.t(
                'gui_app.offline_test_double_offline_file_s')
                % " + ".join(
                    os.path.basename(p) for p in
                    (settings.file_path, settings.file_path2) if p),
            "vdd": settings.vdd, "mode": settings.measure_mode,
            "protocol": settings.protocol,
            "smbus_speed": settings.smbus_speed,
            "smbus_vih": settings.smbus_vih,
            "smbus_attribution_premise": bool(getattr(
                settings, "smbus_attribution_premise", False)),
            "licence_status": "unknown",
            "include_rw_bit": bool(
                getattr(settings, "include_rw_bit", False)),
            "channel_bandwidth": {"requested": "offline"}}
    if normalization is not None:
        meta["level_normalization"] = normalization
    if level_warning is not None:
        meta["level_warning"] = level_warning
        meta["detected_levels"] = {
            name: {"low_v": assessment[name]["low_v"],
                   "high_v": assessment[name]["high_v"]}
            for name in ("scl", "sda")}
    # v37.3: offline meta carries dt so the sampling-
    # uncertainty flags (JSON + HTML appendix) work for
    # coarse offline files too (dt=1 us WFM: tr/tf and
    # near-limit us items cannot be confirmed).
    try:
        import numpy as _np
        if len(t) > 1:
            _dt = float(_np.median(_np.diff(t)))
            if _dt > 0:
                meta["dt_ns"] = _dt * 1e9
                meta["record_length"] = int(len(t))
    except Exception:
        pass
    with timing.segment("write_outputs"):
        csv_out, json_out = write_live_outputs(
            "gui_" + name, outdir, results, detail, items,
            settings.measure_mode, meta, [],
            worst_traceability_stub(results, detail), pack=pack)
    # Offline has no scope event table: scope_cross_check is
    # always "no_scope_decode" (overrides the packetizer default
    # "not_checked"), data-layer only — never shown in the GUI.
    with timing.segment("decode_build"):
        decode_rows = _build_decode_rows(
            results, detail, "no_scope_decode",
            protocol=settings.protocol)
    timing_path = timing_log.record_measurement(
        outdir, "offline", timing, protocol=settings.protocol,
        points=int(len(t)), packets=len(decode_rows),
        mode=settings.measure_mode)
    return {"results": results, "detail": detail, "items": items,
            "timing_segments": timing.segments,
            "timing_file": timing_path,
            "t": t, "scl": ch[1], "sda": ch[2], "meta": meta,
            "csv": csv_out, "json": json_out, "name": name,
            "log": None, "decode_table": decode_rows,
            "level_warning": level_warning,
            "level_normalization": normalization}


def run_live_measurement(settings, outdir=OUT_DIR, backend=None,
                         session=None):
    """Live S1 flow with the GUI trigger condition/window, then
    finish_live_run (measure + outputs). With session given (the
    GUI's 連線-held VISA session) the flow runs on it and leaves
    it open; 中斷 force-closes it, which aborts the flow."""
    from acquisition import Stage1Flow
    from capability import CapabilityProfile
    from live_session import connect_with_fallback
    from run_live import finish_live_run, live_run_stem
    from settings import remember_resource
    timing = timing_log.TimingRecorder()
    trig = settings.trigger()
    resource = settings.resource
    cap = CapabilityProfile()
    stem = live_run_stem()

    is_smbus = settings.protocol == "smbus"

    def _run(sess):
        # SMBus capture borrows the I2C bus trigger/decode
        # (no SRSMBUS licence dependency); thresholds and the
        # decode level follow the fixed SMBus levels.
        flow = Stage1Flow(
            sess, cap, vdd=settings.vdd,
            mode=settings.measure_mode,
            trigger="bus", timeout_s=60.0,
            trigger_condition=trig["condition"],
            bus_address7=trig["address7"],
            bus_address10=trig["address10"],
            bus_address_pattern=trig.get("address_pattern"),
            include_rw_bit=bool(
                getattr(settings, "include_rw_bit", False)),
            bus_data=(tuple(trig["data"]) if trig["data"] else None),
            fetch_mode="curve", window_us=settings.window_us,
            channel_bandwidth=settings.channel_bandwidth,
            thresholds_v=((settings.vil, settings.vih)
                          if is_smbus else None),
            decode_threshold_v=((settings.vil + settings.vih) / 2.0
                                if is_smbus else None))
        try:
            t, ch = flow.run()
        finally:
            if session is None:
                flow.step13_disconnect()
        return flow, t, ch
    if session is not None:
        flow, t, ch = _run(session)
        conn_info = getattr(session, "connection_info", None)
        if conn_info:
            resource = conn_info["actual_resource"]
    else:
        # No held session: HiSLIP-first for a LAN target/manual
        # IP, explicit interface respected (discovery.
        # connect_candidates); fallback is recorded, not silent.
        import discovery
        candidates, explicit = discovery.connect_candidates(
            resource=resource,
            manual_host=settings.manual_host,
            hislip_enabled=bool(
                getattr(settings, "hislip2_enabled", False)))
        with timing.segment("connect"):
            sess, _idn, conn_info = connect_with_fallback(
                candidates, explicit=explicit,
                visa_backend=backend)
        resource = conn_info["actual_resource"]
        try:
            flow, t, ch = _run(sess)
        finally:
            sess.close()
    if conn_info and hasattr(flow, "live_meta"):
        flow.live_meta["connection"] = conn_info
    pack = _smbus_pack_registry(settings)[0] if is_smbus else None
    finish_kwargs = ({"pack": pack, "vih_v": settings.vih_v,
                      "protocol": settings.protocol,
                      "attribution_premise": bool(getattr(
                          settings,
                          "smbus_attribution_premise", False))}
                     if is_smbus else {})
    timing.extend(getattr(flow, "timing", None).segments
                  if getattr(flow, "timing", None) else [])
    finish_kwargs["write_waveform_csv_file"] = bool(
        getattr(settings, "save_waveform_csv", False))
    out = finish_live_run(flow, t, ch, settings.vdd,
                          settings.measure_mode,
                          outdir,
                          source_label="LIVE (VISA %s)" % resource,
                          cap=cap, stem=stem, **finish_kwargs)
    remember_resource(SETTINGS_PATH, resource)
    # v37.2: freeze the setup-line parameters into meta so the
    # results page never relabels from current settings.
    out["live_meta"]["window_us"] = settings.window_us
    out["live_meta"]["include_rw_bit"] = bool(
        getattr(settings, "include_rw_bit", False))
    out["live_meta"]["trigger_summary"] = \
        settings.trigger()["summary"]
    if is_smbus:
        items = pack.load_items(settings.vdd, settings.smbus_speed)
        out["live_meta"]["smbus_speed"] = settings.smbus_speed
        out["live_meta"]["smbus_vih"] = settings.smbus_vih
        out["live_meta"]["smbus_attribution_premise"] = bool(
            getattr(settings, "smbus_attribution_premise",
                    False))
    else:
        items = __import__("i2c_phase1").load_profile(
            __import__("i2c_phase1").REGISTRY_PATH, settings.vdd,
            settings.mode)
    timing.extend(out.get("timing_segments"))
    with timing.segment("decode_build"):
        decode_rows = _live_decode_table(
            out, protocol=settings.protocol)
    timing_path = timing_log.record_measurement(
        outdir, "live", timing, protocol=settings.protocol,
        points=int(len(t)), packets=len(decode_rows),
        mode=settings.measure_mode,
        fetch_timing_s=(out["live_meta"].get("fetch") or {})
        .get("timing_s"))
    return {"results": out["results"], "detail": out["detail"],
            "items": items, "t": t, "scl": ch[1], "sda": ch[2],
            "meta": out["live_meta"], "csv": out["csv"],
            "json": out["json"], "name": stem,
            "log": out.get("log"),
            "timing_segments": timing.segments,
            "timing_file": timing_path,
            "decode_table": decode_rows}


def render_overview_png(result, vdd, out_path, thresholds=None,
                        protocol="i2c", include_rw=False):
    """Full-capture waveform overview PNG in Figure 38 order
    (Maintainer 2026-12-15/23): SDA top, SCL next, protocol-decode
    band at the BOTTOM. Display-decimated for rendering only
    (measurement always uses full data; noted in the title when
    decimated, same convention as phase1.plot_waveform)."""
    import math

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    t, scl, sda = result["t"], result["scl"], result["sda"]
    tus = t * 1e6
    stride = 1
    if len(t) > 20_000:
        stride = int(math.ceil(len(t) / 20_000))
    note = (" (display-decimated 1:%d; measurement uses full data)"
            % stride if stride > 1 else "")
    fig, axes = plt.subplots(
        3, 1, sharex=True, figsize=(13, 7),
        gridspec_kw={"height_ratios": [3, 3, 1]})
    data_label = "SMBDAT" if protocol == "smbus" else "SDA"
    clock_label = "SMBCLK" if protocol == "smbus" else "SCL"
    axes[0].set_title("Waveform overview — %s / %s / decode%s"
                      % (data_label, clock_label, note))
    import numpy as np
    thr = thresholds if thresholds is not None else \
        (0.3 * vdd, 0.7 * vdd)
    for ax, data, label, color in (
            (axes[0], sda, "%s (V)" % data_label, "#A66A00"),
            (axes[1], scl, "%s (V)" % clock_label, "#007A78")):
        ax.plot(tus[::stride], data[::stride], color=color, lw=0.9)
        for level in thr:
            ax.axhline(level, color="gray", ls="--", lw=0.8)
        ax.set_ylabel(label)
        # Data-driven axis (v31, Maintainer 2026-12-23): the old
        # fixed -0.5..vdd*1.15 clipped an MSO24 SDA trace at
        # -0.45..5.7 V over screen. Limits from the FULL data,
        # not the display-decimated stride.
        ax.set_ylim(*gui_model.voltage_axis_limits(
            float(np.min(data)), float(np.max(data)), vdd=vdd,
            thresholds=thr))
        ax.grid(True, alpha=0.25)
    band = axes[2]
    band.set_ylabel("decode")
    band.set_ylim(0, 1)
    band.set_yticks([])
    band.set_xlabel("Time (µs)")
    marks = gui_model.decode_marks(
        result["detail"], float(tus[0]), float(tus[-1]), 1400,
        include_rw=include_rw)
    if len(marks) > 900:
        # Dense capture (311 packets): thousands of per-byte
        # patches/texts are unreadable at overview scale and
        # dominated HTML export. Aggregate: broken_barh for
        # addr/data spans, vlines for START/STOP, no labels.
        for kind, color in (("addr", "#CFE6F5"),
                            ("data", "#E6EBF1")):
            spans = [(m["t_us"],
                      max(m["t_end_us"] - m["t_us"], 1e-9))
                     for m in marks if m["kind"] == kind]
            if spans:
                band.broken_barh(spans, (0.2, 0.6),
                                 facecolors=color,
                                 edgecolors="#52606F", lw=0.4)
        for kinds, color in ((("start", "sr"), "#0B7A43"),
                             (("stop",), "#C1272D")):
            xs = [m["t_us"] for m in marks
                  if m["kind"] in kinds]
            if xs:
                band.vlines(xs, 0, 1, color=color, ls=":",
                            lw=0.8)
        marks = []
    for m in marks:
        x = m["t_us"]
        if m["kind"] in ("addr", "data"):
            x1 = max(m["t_end_us"], x)
            band.add_patch(Rectangle(
                (x, 0.2), max(x1 - x, 1e-9), 0.6,
                facecolor="#CFE6F5" if m["kind"] == "addr"
                else "#E6EBF1", edgecolor="#52606F", lw=0.6))
            if m.get("show_label"):
                band.text((x + x1) / 2, 0.5, m["label"],
                          ha="center", va="center", fontsize=8,
                          fontweight="bold"
                          if m["kind"] == "addr" else "normal")
        elif m["kind"] in ("start", "sr", "stop"):
            color = "#C1272D" if m["kind"] == "stop" else "#0B7A43"
            band.axvline(x, color=color, ls=":", lw=1.0)
            band.text(x, 0.85,
                      {"start": "S", "sr": "Sr",
                       "stop": "P"}[m["kind"]],
                      ha="center", va="center", fontsize=9,
                      fontweight="bold", color=color)
        elif m["kind"] in ("ack", "nack"):
            band.text(x, 0.5, "A" if m["kind"] == "ack" else "N",
                      ha="center", va="center", fontsize=8,
                      fontweight="bold",
                      color="#0B7A43" if m["kind"] == "ack"
                      else "#C1272D")
    fig.subplots_adjust(left=0.06, right=0.99, top=0.93,
                        bottom=0.08, hspace=0.35)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def _signal_quality_for(result, protocol, smbus_vih, vdd):
    """v37.12 non-required observations for a result dict,
    computed once from the captured arrays and cached on the
    result. Thresholds follow the result's protocol (SMBus
    fixed VIL/VIH, I2C 0.3/0.7 x VDD). Never feeds judgement."""
    rows = result.get("signal_quality")
    if rows is None:
        import signal_quality
        if protocol == "smbus":
            vil_v, vih_v = 0.8, (2.1 if smbus_vih == "legacy"
                                 else 1.35)
        else:
            vil_v, vih_v = 0.3 * vdd, 0.7 * vdd
        rows = signal_quality.analyze(
            result["t"], result["scl"], result["sda"],
            vil_v, vih_v)
        result["signal_quality"] = rows
    return rows


def _sq_export_rows(result, included, protocol, smbus_vih, vdd):
    """SQ rows ticked in the export selection; default (no
    selection / unticked) exports none."""
    if not included:
        return None
    chosen = [r for r in _signal_quality_for(
        result, protocol, smbus_vih, vdd)
        if r["item"] in set(included)]
    return chosen or None


def export_html_report(result, settings, out_path,
                       included=None, spec=None):
    """GUI result dict -> single-file HTML report (Maintainer
    2026-12-23). Minimal adapter over html_report.
    generate_html_report: packets/traceability are rebuilt from
    the result detail exactly as the decode drawer builds them,
    zoom + overview PNGs are rendered to a temp dir and embedded
    base64 (single file, nothing left beside the HTML), and the
    live_meta setting detail (incl. channel bandwidth actuals)
    rides through unchanged. Offline results are labelled
    OFFLINE TEST DOUBLE; measurement/judgement untouched."""
    import tempfile

    import cursors
    import html_report
    from live_measure import sampling_uncertainty
    from packetizer import build_packets
    from traceability import build_traceability

    meta = dict(result.get("meta") or {})
    is_live = str(meta.get("source") or "").upper().startswith(
        "LIVE")
    if not is_live:
        # Never let an offline report pose as live (G-HTML-02).
        meta["source"] = ("OFFLINE TEST DOUBLE (GUI offline file)"
                          " — NOT a live measurement")
        meta.setdefault("channel_bandwidth",
                        {"requested": "offline"})
    meta.setdefault("licence_status", "unknown")
    # v37.10: report address form follows the current
    # Include R/W toggle, same as the drawer on screen.
    meta["include_rw_bit"] = bool(
        getattr(settings, "include_rw_bit", False))
    # Capture actuals from the waveform array itself (v35
    # conditions row): record length / dt / sample rate /
    # capture length, live and offline alike, when the flow
    # did not already record them.
    try:
        _t = result.get("t")
        if _t is not None and len(_t) > 1:
            import numpy as _np
            _dt = float(_np.median(_np.diff(_t)))
            if _dt > 0:
                meta.setdefault("dt_ns", _dt * 1e9)
                meta.setdefault("samplerate_hz", 1.0 / _dt)
            meta.setdefault("record_length", int(len(_t)))
            meta.setdefault(
                "capture_duration_us",
                float(_t[-1] - _t[0]) * 1e6)
    except Exception:
        pass
    packets = build_packets(result["detail"])["packets"]
    cc_value = "not_checked" if is_live else "no_scope_decode"
    for p in packets:
        p["scope_cross_check"] = cc_value
    traceability = build_traceability(
        result["results"], result["detail"], packets)
    # Rebuilt from the current (possibly custom-spec re-judged)
    # results so Fail-related packets follow the active spec,
    # never the measure-time original verdicts.
    decode_rows = _build_decode_rows(
        result["results"], result["detail"], cc_value,
        protocol=(meta.get("protocol")
                  or settings.protocol))
    name = result.get("name") or "gui_report"
    # v37.2: the report follows the *result's* protocol (meta),
    # not the currently selected one -- switching protocol
    # after measuring must not retitle the report.
    protocol = meta.get("protocol") or settings.protocol
    smbus_vih = meta.get("smbus_vih") or settings.smbus_vih
    is_smbus = protocol == "smbus"
    order, registry = _result_order_registry(protocol, smbus_vih)
    with tempfile.TemporaryDirectory() as tmp:
        zoom_pngs = cursors.worst_zoom_pngs(
            result["t"], result["scl"], result["sda"],
            settings.vdd, result["results"], result["detail"],
            tmp, name, order=order, registry=registry)
        overview = render_overview_png(
            result, settings.vdd,
            os.path.join(tmp, "%s_overview.png" % name),
            thresholds=((0.8, 2.1 if smbus_vih == "legacy"
                         else 1.35) if is_smbus else None),
            protocol=protocol,
            include_rw=bool(getattr(
                settings, "include_rw_bit", False)))
        unc = sampling_uncertainty(meta.get("dt_ns"),
                                   result["results"])
        # F1 (Verifier, 2026-12-23): result["csv"]/["json"] are the
        # measure-time original-spec files (13 items); HTML
        # export does not regenerate them, so after a spec edit
        # / item selection they may differ from this report.
        # Describe them as such instead of claiming consistency
        # (a consistent CSV is the separate 匯出 CSV, which
        # regenerates from the current re-judged results +
        # selection). No companion file is written beside the
        # HTML: that could silently overwrite a user's file.
        n_total = len(order) if order is not None else 13
        # Core count only: ticked non-required items (v37.12)
        # never inflate the included X/13 line.
        n_included = (n_total if included is None else len(
            [i for i in included
             if order is None or i in order]))
        may_differ = (n_included < n_total
                      or bool((spec or {}).get("modified")))
        attached = [
            (os.path.basename(out_path),
             t('gui_app.customer_report_this_file')),
            (os.path.basename(result["csv"]),
             html_report.ATTACHED_CSV_MAY_DIFFER if may_differ
             else (t('gui_app.result_table_13_core_items_value_for')
                   if n_total == 13 else
                   t('gui_app.result_table_d_core_items') % n_total)),
            (os.path.basename(result["json"]),
             html_report.ATTACHED_JSON_MAY_DIFFER if may_differ
             else t('gui_app.complete_measurement_data_all_instances_traceability_execution')),
        ]
        return html_report.generate_html_report(
            out_path, name, result["results"], result["detail"],
            result["items"],
            meta.get("mode") or settings.measure_mode,
            settings.vdd,
            meta, traceability, packets, decode_rows, zoom_pngs,
            execution_log=result.get("log"),
            sampling_uncertainty=unc,
            attached_files=attached,
            overview_png=overview,
            spec_info=spec, included_items=included,
            signal_quality=_sq_export_rows(
                result, included, protocol, smbus_vih,
                settings.vdd),
            protocol=protocol, registry=registry,
            vih_v=(2.1 if smbus_vih == "legacy" else 1.35)
            if is_smbus else None)


def discover_gui_rows(manual_host="", backend=None,
                      hislip_enabled=False, use_cache=False):
    """Discovery -> GUI rows; remembered resource + manual IP are
    extra candidates (fallback when enumeration misses LAN).
    HiSLIP batch (Maintainer 2026-12-23): LAN candidates expand to
    both protocols (hislip0 + inst0 listed side by side as
    LAN-HiSLIP / LAN rows), and a manual IP probes both.

    A malformed manual host (Verifier L1) adds no candidates and
    raises nothing: enumeration still runs, and the caller
    states the format problem via classify_manual_host —
    the raw ValueError text never reaches the status line."""
    import discovery
    from settings import load_settings
    extras = []
    remembered, _w = load_settings(SETTINGS_PATH)
    if remembered.get("last_resource"):
        extras.append(remembered["last_resource"])
    if manual_host.strip():
        try:
            if hislip_enabled:
                extras.extend(discovery.host_candidates(
                    manual_host.strip()))
            else:
                extras.append(discovery.tcpip_resource(
                    manual_host.strip()))
        except ValueError:
            pass  # invalid host: classify_manual_host reports it
    entries = discovery.discover_instruments(
        backend=backend, extra_resources=extras or None,
        expand_lan_protocols=hislip_enabled,
        hislip_enabled=hislip_enabled, use_cache=use_cache)
    return gui_model.instrument_rows(entries), entries


# ------------------------------------------------------------------ app
def main(root=None):
    """Build the GUI. With no root, runs mainloop (normal use).
    A caller-supplied root (Xvfb screenshot verification) skips
    mainloop/discovery and gets handles back."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    own_root = root is None
    if own_root:
        root = tk.Tk()
    # Persisted choices (Maintainer 2026-12-23): theme (default dark),
    # channel bandwidth and language (v34, default zh for
    # existing users) survive GUI restarts via settings.json.
    from settings import load_settings, update_settings
    persisted, _w = load_settings(SETTINGS_PATH)
    i18n.set_language(persisted.get("language") or "zh")
    root.title(t(gui_model.title_key(
        persisted.get("protocol") or "i2c")))
    apply_theme(root, persisted.get("theme") or "dark")
    # v37.11: 1920x1080 baseline, near-fullscreen on first run;
    # remembered size/position (settings.json window_*) after
    # that. Minimum stays 1100x700 -- the scroll pages keep
    # every control reachable there, nothing is clipped.
    root.minsize(1100, 700)
    _gw, _gh, _gx, _gy = gui_model.initial_window_geometry(
        root.winfo_screenwidth(), root.winfo_screenheight(),
        persisted)
    root.geometry("%dx%d+%d+%d" % (_gw, _gh, _gx, _gy))
    if own_root:
        _geom_after = {"id": None}

        def _persist_geometry(_event=None):
            if str(_event.widget) != str(root):
                return
            if _geom_after["id"] is not None:
                root.after_cancel(_geom_after["id"])

            def _save():
                _geom_after["id"] = None
                if root.state() == "normal":
                    update_settings(
                        SETTINGS_PATH,
                        window_width=root.winfo_width(),
                        window_height=root.winfo_height(),
                        window_x=root.winfo_x(),
                        window_y=root.winfo_y())
            _geom_after["id"] = root.after(600, _save)
        root.bind("<Configure>", _persist_geometry, add="+")

    settings = MeasurementSettings()
    settings.channel_bandwidth = (
        persisted.get("channel_bandwidth") or "full")
    settings.protocol = persisted.get("protocol") or "i2c"
    settings.smbus_speed = persisted.get("smbus_speed") or "400k"
    settings.smbus_vih = persisted.get("smbus_vih") or "current"
    settings.offline_normalize_levels = bool(
        persisted.get("offline_normalize_levels"))
    settings.save_waveform_csv = bool(
        persisted.get("save_waveform_csv"))
    settings.hislip2_enabled = bool(
        persisted.get("hislip2_enabled"))
    settings.decode_tree_legacy = bool(
        persisted.get("decode_tree_legacy"))
    settings.include_rw_bit = bool(
        persisted.get("include_rw_bit"))
    settings.window_us = int(
        persisted.get("capture_window_us") or 400)
    import spec_profiles
    spec_store = spec_profiles.ProfileStore()
    try:
        active_spec = spec_store.load(persisted.get("spec_profile"))
    except (OSError, ValueError):
        # Stored custom spec missing/invalid: fall back to the
        # original loudly in the status line, never half-apply.
        active_spec = spec_store.original()
        persisted["spec_profile"] = None
    state = {"rows": [], "result": None, "selected": None,
             "spec_store": spec_store, "spec": active_spec,
             "edit_limits": False, "export_included": None,
             "result_mode": None, "result_vdd": None,
             "result_protocol": "i2c", "result_smbus_vih": "current",
             "instance_idx": 0, "instruments": [],
             "instrument_entries": [], "zoom": False,
             "view": None, "us_per_div": None,
             "decode_rows": [], "decode_hits": [],
             "decode_expanded": False, "decode_selected": None,
             "decode_radix": "hex",  # v37.14, never persisted
             "machine": gui_model.ConnectionMachine(),
             "probe_reminder_dismissed": bool(
                 persisted.get("probe_reminder_dismissed")),
             "session": None, "force_disconnected": False,
             "fail_only": False, "locate_idx": -1}
    work_q = queue.Queue()

    def run_async(fn, on_done):
        def worker():
            try:
                work_q.put((on_done, fn(), None))
            except Exception as e:  # surfaced in UI, never swallowed
                work_q.put((on_done, None, e))
        threading.Thread(target=worker, daemon=True).start()

    def poll():
        try:
            while True:
                on_done, value, error = work_q.get_nowait()
                on_done(value, error)
        except queue.Empty:
            pass
        root.after(100, poll)

    # ---------- spec profiles (v28, Maintainer 2026-12-23) ----------
    # Original UM10204 is read-only; editing copies it to a
    # named custom profile (schema v2 JSON in spec_profiles/).
    # Measurement always runs on the original registry; the
    # active spec re-judges the extracted instance pools
    # (spec_profiles.rejudge), so edits/switches update the
    # verdict on the existing capture without re-measuring and
    # the measurement core stays untouched. VIL/VIH ratios are
    # not editable (rejected on profile load).
    def spec_mode_vdd():
        if state["result"] is not None:
            return state["result_mode"], state["result_vdd"]
        return settings.measure_mode, settings.vdd

    def result_is_smbus():
        return state.get("result_protocol") == "smbus"

    def active_spec_info():
        mode, vdd = spec_mode_vdd()
        if result_is_smbus() and state["result"] is not None:
            # SMBus custom-spec editing is not offered (v37):
            # the SMBus original is the only spec, so an I2C
            # custom profile can never re-judge SMBus results.
            _order, registry = _result_order_registry(
                "smbus", state["result_smbus_vih"])
            return spec_profiles.spec_info(
                "SMBus 3.3.1", False, registry, mode, vdd,
                orig=registry)
        profile = state["spec"]
        return spec_profiles.spec_info(
            profile.name, profile.is_custom, profile.registry,
            mode, vdd)

    def apply_active_spec(result):
        """Re-judge the measured record under the active spec.
        Always starts from the original measured results/detail
        kept on the result dict, so repeated edits/switches
        never compound."""
        mode, vdd = state["result_mode"], state["result_vdd"]
        if result_is_smbus():
            order, registry = _result_order_registry(
                "smbus", state["result_smbus_vih"])
        else:
            order, registry = None, state["spec"].registry
        results, detail = spec_profiles.rejudge(
            result["_orig_results"], result["_orig_detail"],
            registry, mode, vdd, order=order)
        result["results"] = results
        result["detail"] = detail
        result["items"] = spec_profiles.items_for(
            registry, vdd, mode)
        return result

    def refresh_spec_widgets():
        # v37.2: the spec row follows the protocol. SMBus has
        # only the 3.3.1 original (read-only; custom editing
        # not offered this batch), so the dropdown shows that
        # label disabled and the custom buttons are disabled;
        # I2C restores UM10204 + custom profiles. With a
        # result present the result's protocol governs.
        smbus_spec = (result_is_smbus()
                      if state["result"] is not None
                      else settings.protocol == "smbus")
        if smbus_spec:
            label = t('gui_app.smbus_spec_original_label')
            for var, box in state.get("spec_boxes", []):
                box["values"] = [label]
                var.set(label)
                box.config(state="disabled")
            for btn in state.get("spec_buttons", []):
                btn.config(state="disabled")
        else:
            labels = [p.label for p in spec_store.list_all()]
            for var, box in state.get("spec_boxes", []):
                box["values"] = labels
                var.set(state["spec"].label)
                box.config(state="readonly")
            for btn in state.get("spec_buttons", []):
                btn.config(state="normal")
        edit_var = state.get("edit_limits_var")
        if edit_var is not None:
            edit_var.set(bool(state["edit_limits"]))
        status = state.get("spec_status_label")
        if status is not None and smbus_spec:
            status.config(
                text=t('gui_app.spec_smbus_original_read_only'))
        elif status is not None:
            mode, vdd = spec_mode_vdd()
            banner = state["spec"].banner_text(mode, vdd)
            if state["edit_limits"]:
                hint = (t('gui_app.edit_limits_on_double_click_min_max'))
                status.config(text=(banner + t('sep.semicolon') if banner
                                    else "") + hint)
            else:
                status.config(
                    text=banner or t('gui_app.spec_um10204_original_read_only'))
        # v37.11: delete buttons live on both pages (settings
        # advanced fold + results spec row); keep both in sync.
        for delete_btn in state.get("spec_delete_btns", []):
            delete_btn.config(
                state="normal" if state["spec"].is_custom
                and not smbus_spec
                else "disabled")

    def set_active_spec(profile, persist=True):
        state["spec"] = profile
        if not profile.is_custom:
            state["edit_limits"] = False
        if persist:
            update_settings(
                SETTINGS_PATH,
                spec_profile=(profile.name if profile.is_custom
                              else None))
        if state["result"] is not None:
            apply_active_spec(state["result"])
            render = state.get("render_results")
            if render is not None:
                render()
        refresh_spec_widgets()

    def on_spec_pick(var):
        label = var.get()
        if label == state["spec"].label:
            return
        try:
            profile = spec_store.load(
                None if spec_profiles.is_original_label(label)
                else label)
        except (OSError, ValueError) as e:
            messagebox.showerror(t('gui_app.spec_load_failed'), i18n.translate_text(str(e)))
            refresh_spec_widgets()
            return
        set_active_spec(profile)

    def create_custom_spec(name=None):
        """複製成自訂: copy the active spec (original or custom)
        to a new named profile and switch to it."""
        if name is None:
            existing = {p.name for p in spec_store.list_custom()}
            n = 1
            while t('gui_app.custom_spec_d') % n in existing:
                n += 1
            name = simpledialog.askstring(
                t('gui_app.copy_to_custom_spec'), t('gui_app.custom_spec_name'),
                initialvalue=t('gui_app.custom_spec_d') % n, parent=root)
            if name is None:
                return None
        try:
            profile = spec_store.create_custom(
                name, from_registry=state["spec"].registry)
        except (OSError, ValueError) as e:
            messagebox.showerror(t('gui_app.cannot_create_custom_spec'), i18n.translate_text(str(e)))
            return None
        set_active_spec(profile)
        return profile

    def delete_custom_spec():
        profile = state["spec"]
        if not profile.is_custom:
            return
        if not messagebox.askyesno(
                t('gui_app.delete_custom_spec'),
                t('gui_app.delete_custom_spec_s_this_cannot_be') % profile.name):
            return
        try:
            spec_store.delete(profile.name)
        except (OSError, ValueError) as e:
            messagebox.showerror(t('gui_app.delete_failed'), i18n.translate_text(str(e)))
            return
        set_active_spec(spec_store.original())

    def restore_original_spec():
        """一鍵還原原版: switch back (custom files are kept)."""
        set_active_spec(spec_store.original())

    def set_edit_limits(on):
        """編輯限值開關 (防誤觸): normally read-only. Turning it
        on under the original spec first copies to a custom
        profile -- the original is never edited."""
        if on and result_is_smbus() and state["result"] is not None:
            state["edit_limits"] = False
            refresh_spec_widgets()
            return False
        if on and not state["spec"].is_custom:
            if not messagebox.askyesno(
                    t('gui_app.edit_limits'),
                    t('gui_app.the_um10204_original_is_read_only_copy_2')):
                state["edit_limits"] = False
                refresh_spec_widgets()
                return False
            if create_custom_spec() is None:
                state["edit_limits"] = False
                refresh_spec_widgets()
                return False
        state["edit_limits"] = bool(on)
        refresh_spec_widgets()
        return state["edit_limits"]

    def edit_limit(item, side, text):
        """Commit one Min/Max edit (inline editor + tests):
        parse + Min<=Max validation, save the custom profile,
        re-judge the existing capture, refresh the table.
        Raises ValueError with a user-facing message and
        changes nothing on invalid input."""
        profile = state["spec"]
        if not profile.is_custom:
            raise ValueError(
                t('gui_app.the_um10204_original_is_read_only_copy_3'))
        mode, vdd = spec_mode_vdd()
        lo, hi = spec_profiles.judge_limits(
            profile.registry, item, mode, vdd)
        unit = profile.registry["items"][
            [e["id"] for e in profile.registry["items"]]
            .index(item)]["unit"]
        value = spec_profiles.parse_limit_text(
            text, item, "Min" if side == "min" else "Max", unit)
        if side == "min":
            lo = value
        else:
            hi = value
        new_registry = spec_profiles.apply_limit_edit(
            profile.registry, item, mode, lo, hi, vdd)
        profile.registry = new_registry
        spec_store.save(profile)
        if state["result"] is not None:
            apply_active_spec(state["result"])
            render = state.get("render_results")
            if render is not None:
                render()
        refresh_spec_widgets()
        return lo, hi

    # ---------- header / footer (proposal chrome) ----------
    header = ttk.Frame(root, padding=(16, 10))
    header.pack(fill="x")
    # Single title only (Maintainer 2026-12-23): no repeated I2C badge,
    # no UM10204 Table 11 in the GUI header (the HTML report's
    # limits-source line keeps it). Window title matches.
    title_label = ttk.Label(
        header, text=t(gui_model.title_key(settings.protocol)),
        font=(FONT, 15, "bold"))
    title_label.pack(side="left")
    state["title_label"] = title_label
    header_conn = ttk.Label(header, text=t('gui_app.not_connected'),
                            foreground=THEME["muted"],
                            font=(FONT, 10))
    header_conn.pack(side="right")
    # v37.11 header: title (follows protocol) | ① 設定 ② 結果 |
    # connection status | language | theme (mockup order).
    tab_results_btn = ttk.Button(
        header, text="② " + t('gui_app.results'))
    tab_settings_btn = ttk.Button(
        header, text="① " + t('gui_app.settings'))
    state["tab_buttons"] = (tab_settings_btn, tab_results_btn)
    # Theme switch (Maintainer 2026-12-23): dark default / light,
    # persisted; refresh_theme_widgets is bound late (below,
    # once every widget exists) via state.
    theme_var = tk.StringVar(value=current_theme_name())

    def set_theme(name):
        apply_theme(root, name)
        theme_var.set(current_theme_name())
        update_settings(SETTINGS_PATH, theme=current_theme_name())
        refresh = state.get("refresh_theme_widgets")
        if refresh is not None:
            refresh()
    theme_row = ttk.Frame(header)
    theme_row.pack(side="right", padx=(0, 16))
    for _val, _txt in (("dark", t('gui_app.dark')), ("light", t('gui_app.light'))):
        ttk.Radiobutton(
            theme_row, text=_txt, value=_val, variable=theme_var,
            style="Seg.TRadiobutton",
            command=lambda v=_val: set_theme(v)).pack(
                side="left", padx=(0, 4))
    # Language switch (v34, Maintainer 2026-12-23): zh/en, header
    # beside the theme switch, persisted, takes effect
    # immediately (refresh_language_widgets is bound late, once
    # every widget exists, via state -- same pattern as theme).
    language_var = tk.StringVar(value=i18n.get_language())

    def set_language(name):
        i18n.set_language(name)
        language_var.set(i18n.get_language())
        update_settings(SETTINGS_PATH,
                        language=i18n.get_language())
        refresh = state.get("refresh_language_widgets")
        if refresh is not None:
            refresh()
    language_row = ttk.Frame(header)
    language_row.pack(side="right", padx=(0, 16))
    for _val, _txt in (("zh", t('gui.language_zh')),
                       ("en", t('gui.language_en'))):
        ttk.Radiobutton(
            language_row, text=_txt, value=_val,
            variable=language_var, style="Seg.TRadiobutton",
            command=lambda v=_val: set_language(v)).pack(
                side="left", padx=(0, 4))

    # Right-pack in reverse visual order (see header note).
    for _w in (header_conn, tab_results_btn, tab_settings_btn,
               theme_row, language_row):
        _w.pack_forget()
    theme_row.pack(side="right")
    language_row.pack(side="right", padx=(0, 12))
    header_conn.pack(side="right", padx=(0, 16))
    tab_results_btn.pack(side="right", padx=(0, 8))
    tab_settings_btn.pack(side="right", padx=(0, 8))

    footer = ttk.Frame(root, padding=(16, 6))
    footer.pack(side="bottom", fill="x")
    footer_right = ttk.Label(footer, text="",
                             foreground=THEME["muted"],
                             font=(FONT, 9))
    footer_right.pack(side="right")

    # ---------- settings page ----------
    # v37.9 (Claude review P1): both pages live in a vertical
    # scroll container. At 1100x700 the results tables and at
    # 1440x900 the settings cards were clipped with no way to
    # reach them; now the page scrolls (scrollbar + wheel)
    # while the inner layout is unchanged. Inner frames keep
    # the page_settings/page_results names for all children.
    def _scrollable_page(min_content_h):
        outer = ttk.Frame(root)
        canvas = tk.Canvas(outer, highlightthickness=0,
                           bg=THEME["bg"])
        vbar = ttk.Scrollbar(outer, orient="vertical",
                             command=canvas.yview)
        canvas.config(yscrollcommand=vbar.set)
        vbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas, padding=12)
        win = canvas.create_window((0, 0), window=inner,
                                   anchor="nw")

        def _sync(_event=None):
            cw = canvas.winfo_width()
            ch = canvas.winfo_height()
            canvas.itemconfig(
                win, width=cw,
                height=max(ch, min_content_h))
            canvas.config(scrollregion=canvas.bbox("all"))
        inner.bind("<Configure>", _sync)
        canvas.bind("<Configure>", _sync)

        def _wheel(event):
            # Decode table keeps its own wheel scrolling.
            skip = state.get("decode_canvas_path")
            if skip and str(event.widget).startswith(skip):
                return
            if canvas.yview() == (0.0, 1.0):
                return
            delta = -1 if event.delta > 0 else 1
            canvas.yview_scroll(delta, "units")
        outer.bind("<Enter>", lambda _e: root.bind_all(
            "<MouseWheel>", _wheel))
        outer.bind("<Leave>", lambda _e: root.unbind_all(
            "<MouseWheel>"))
        return outer, inner

    page_settings_outer, page_settings = _scrollable_page(780)
    page_results_outer, page_results = _scrollable_page(920)
    state["page_scroll"] = {
        "settings": page_settings_outer,
        "results": page_results_outer}
    page_settings_outer.pack(fill="both", expand=True)

    def show_page(which):
        if which == "results" and not state["result"]:
            return
        state["page"] = which
        page_settings_outer.pack_forget()
        page_results_outer.pack_forget()
        (page_results_outer if which == "results"
         else page_settings_outer).pack(fill="both",
                                        expand=True)
        # v37.2: title follows the page context -- the
        # result's protocol on the results page, the selected
        # protocol on the settings page.
        proto = (state.get("result_protocol")
                 if which == "results" else settings.protocol)
        root.title(t(gui_model.title_key(proto or "i2c")))
        if state.get("title_label") is not None:
            state["title_label"].config(
                text=t(gui_model.title_key(proto or "i2c")))
    tab_settings_btn.config(command=lambda: show_page("settings"))
    tab_results_btn.config(command=lambda: show_page("results"))
    # Equal halves regardless of content (v31): without
    # uniform, a long unwrapped status line in the left card
    # (the LAN HiSLIP->VXI-11 fallback message, Maintainer
    # 2026-12-23 screenshot) inflated column 0's requested
    # width and crushed the right column -- 波形來源/觸發設定
    # were squeezed off screen, looking greyed out, while
    # their controls were in fact enabled. Long labels also
    # wrap to their card width via wrap_label below; the
    # fallback text itself stays fully shown, never truncated.
    # v37.11 three-step settings page (Maintainer 2026-12-30, clean
    # mockup): three equal-height cards in one row + bottom
    # summary bar. Layout move only -- every existing control,
    # variable, trace and callback is reparented unchanged
    # below (holders are pre-created in visual order because
    # the construction order follows the old four cards).
    # Advanced folds sit at each card's bottom (body row
    # expands, advanced row is last), collapsed by default.
    for _col in range(3):
        page_settings.columnconfigure(
            _col, weight=1, uniform="settings")
    page_settings.rowconfigure(0, weight=1)
    state["adv_toggles"] = []

    def _step_card(col, title_key, adv_key):
        card = ttk.LabelFrame(
            page_settings, text=t(title_key), padding=12)
        card.grid(row=0, column=col, sticky="nsew",
                  padx=(0 if col == 0 else 6,
                        0 if col == 2 else 6))
        card.columnconfigure(0, weight=1)
        card.rowconfigure(0, weight=1)
        body = ttk.Frame(card, style="Flat.TFrame")
        body.grid(row=0, column=0, sticky="nsew")
        adv = ttk.Frame(card, style="Flat.TFrame")
        adv.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        ttk.Separator(adv, orient="horizontal").pack(
            fill="x", pady=(0, 6))
        adv_body = ttk.Frame(adv, style="Flat.TFrame")
        opened = {"on": False}
        toggle = ttk.Button(adv, text="▸ " + t(adv_key))

        def _toggle():
            opened["on"] = not opened["on"]
            toggle.config(
                text=("▾ " if opened["on"] else "▸ ")
                + t(adv_key))
            if opened["on"]:
                adv_body.pack(fill="x", pady=(6, 0))
            else:
                adv_body.pack_forget()
        toggle.config(command=_toggle)
        toggle.pack(fill="x")
        state["adv_toggles"].append(
            (toggle, adv_key, adv_body, opened))
        return card, body, adv_body

    def _holder(parent):
        frame = ttk.Frame(parent, style="Flat.TFrame")
        frame.pack(fill="x")
        return frame

    step1_card, step1_body, adv1_body = _step_card(
        0, 'gui_app.step1_title', 'gui_app.adv_conn_title')
    step2_card, step2_body, adv2_body = _step_card(
        1, 'gui_app.step2_title', 'gui_app.adv_spec_title')
    step3_card, step3_body, adv3_body = _step_card(
        2, 'gui_app.step3_title', 'gui_app.adv_acq_title')
    state["step_cards"] = (step1_card, step2_card, step3_card)
    # Step 1 holders in visual order: source switch, live box,
    # file box; advanced: manual IP, then HiSLIP.
    src_holder = _holder(step1_body)
    live_box = _holder(step1_body)
    file_box = _holder(step1_body)
    adv1_manual = _holder(adv1_body)
    adv1_hislip = _holder(adv1_body)
    # Step 2 advanced: limit editing/custom spec, Include R/W.
    adv2_edit = _holder(adv2_body)
    adv2_include = _holder(adv2_body)
    # Step 3 holders: trigger, then capture window; advanced:
    # bandwidth, save CSV, probe reminder, normalization.
    trig_holder = _holder(step3_body)
    window_holder = _holder(step3_body)
    adv3_bw = _holder(adv3_body)
    adv3_csv = _holder(adv3_body)
    adv3_probe = _holder(adv3_body)
    adv3_norm = _holder(adv3_body)
    # Bottom summary bar: summary + missing hint + Start (F5,
    # gridded later once start_measurement exists).
    summary_bar = ttk.Frame(page_settings, style="Card.TFrame",
                            padding=(14, 10))
    summary_bar.grid(row=1, column=0, columnspan=3,
                     sticky="ew", pady=(12, 0))
    summary_bar.columnconfigure(0, weight=1)
    summary_label = ttk.Label(
        summary_bar, text="", style="Card.TLabel",
        font=(FONT, 11, "bold"))
    summary_label.grid(row=0, column=0, sticky="w")
    missing_label = ttk.Label(
        summary_bar, text="", style="Card.TLabel",
        foreground=THEME["amber"], font=(FONT, 10))
    missing_label.grid(row=1, column=0, sticky="w", pady=(4, 0))
    state["summary_label"] = summary_label
    state["missing_label"] = missing_label

    def _refresh_summary_safe():
        refresh = state.get("refresh_summary")
        if refresh is not None:
            refresh()

    def wrap_label(label, container, pad=24):
        """Wrap a label to its card's width so long text can
        never inflate the card's requested width (v31)."""
        label.config(wraplength=640)

        def _on_configure(event):
            wrap = max(event.width - pad, 160)
            if abs(int(label.cget("wraplength")) - wrap) > 2:
                label.config(wraplength=wrap)
        container.bind("<Configure>", _on_configure, add="+")

    # Step 1 live box: instrument connection (v37.11; the old
    # 儀器連線 card title is now the step-1 card title).
    conn = live_box
    ttk.Label(conn, text=t('gui_app.target_instrument_connectable_only'),
              style="Muted.TLabel").pack(anchor="w", pady=(0, 4))
    inst_var = tk.StringVar()
    inst_box = ttk.Combobox(conn, textvariable=inst_var,
                            state="readonly", width=52)
    inst_box.pack(fill="x")
    conn_status = ttk.Label(conn, text=t('gui_app.instruments_not_searched_yet'),
                            style="Card.TLabel")
    conn_status.pack(anchor="w", pady=(6, 0))
    wrap_label(conn_status, step1_card)
    # Manual IP lives in step 1's advanced fold (v37.11).
    manual_var = tk.StringVar()
    row = ttk.Frame(adv1_manual, style="Flat.TFrame")
    row.pack(fill="x", pady=(2, 0))
    row.columnconfigure(0, weight=1)
    ttk.Label(row, text=t('gui_app.manual_ip_fallback'),
              style="Muted.TLabel").grid(
                  row=0, column=0, columnspan=2, sticky="w",
                  pady=(0, 4))
    manual_entry = ttk.Entry(row, textvariable=manual_var, width=14)
    manual_entry.grid(row=1, column=0, sticky="ew")
    manual_btn = ttk.Button(row, text=t('gui_app.add_to_list'))
    manual_btn.grid(row=1, column=1, padx=(8, 0))
    # v37.6 HiSLIP 2.0 (LAN) switch: default OFF, user decides
    # (Maintainer 2026-12-30). Off = LAN VXI-11, no HiSLIP probing.
    hislip_var = tk.BooleanVar(
        value=bool(settings.hislip2_enabled))
    ttk.Checkbutton(
        adv1_hislip, text=t('gui_app.hislip2_enabled'),
        variable=hislip_var).pack(anchor="w", pady=(10, 0))
    hislip_hint = ttk.Label(
        adv1_hislip, style="Muted.TLabel",
        text=t('gui_app.hislip2_hint'))
    hislip_hint.pack(anchor="w", pady=(2, 0))
    wrap_label(hislip_hint, step1_card)

    def _persist_hislip(*_a):
        settings.hislip2_enabled = bool(hislip_var.get())
        update_settings(
            SETTINGS_PATH,
            hislip2_enabled=bool(hislip_var.get()))
        import discovery as _disc
        _disc.clear_discovery_cache()
    hislip_var.trace_add("write", _persist_hislip)

    def refresh_instruments(force=False):
        conn_status.config(text=t('gui_app.searching_for_instruments'))
        host = manual_var.get()

        def done(value, error):
            if error is not None:
                # No raw exception text in the status line
                # (Verifier L2): plain Chinese, retry guidance.
                conn_status.config(
                    text=t('gui_app.search_failed_could_not_enumerate_instruments_check'))
                return
            rows, entries = value
            state["instruments"] = rows
            state["instrument_entries"] = entries
            # Manual IP typed before 搜尋儀器 (v30): its probe
            # outcome is always stated -- added / unreachable /
            # not Tektronix / unsupported -- never silent, and
            # a supported manual scope is the selected row.
            manual = (gui_model.classify_manual_host(host, entries)
                      if host.strip() else None)
            inst_box["values"] = [
                t('fmt.label_resource') % (r["label"], r["resource"]) for r in rows]
            # A poll started before 連線 can finish after it
            # (v30): while connected, discovery refreshes the
            # list ONLY — never re-select (select() would raise
            # out of this Tkinter callback) and never touch the
            # connected resource/status.
            # Refresh path (Verifier M1): a manual row classified
            # non-ok (non-Tektronix / unsupported / unreachable
            # / invalid) stays listed but is never the
            # auto-selected row — the first other supported
            # row is picked, or none. Supported manual rows
            # keep preferred selection via preferred_resource.
            decision = gui_model.apply_discovery_rows(
                state["machine"], rows,
                preferred_resource=(manual or {}).get(
                    "preferred_resource"),
                exclude_resources=(
                    manual.get("manual_resources")
                    if manual and manual["status"] != "ok"
                    else None))
            if decision["action"] == "keep_connected":
                if decision["index"] is not None:
                    inst_box.current(decision["index"])
                else:
                    inst_box.set("")
                if manual:
                    conn_status.config(
                        text=manual["message"]
                        + t('gui_app.current_connection_unchanged'))
                return
            if decision["action"] == "select_first":
                # Selection only — NOT connected until 連線 is
                # pressed (Maintainer ruling 2026-12-14 16:10).
                inst_box.current(decision["index"])
                try:
                    state["machine"].select(decision["resource"])
                except ValueError as e:
                    conn_status.config(
                        text=i18n.translate_text(str(e)))
                    return
                settings.resource = decision["resource"]
                picked = rows[decision["index"]]["label"]
                if manual and manual["status"] != "ok":
                    conn_status.config(
                        text=manual["message"]
                        + t('gui_app.selected_s_not_connected_yet_press_connect_2') % picked)
                elif manual:
                    conn_status.config(
                        text=manual["message"]
                        + t('gui_app.selected_not_connected_yet_press_connect'))
                else:
                    conn_status.config(
                        text=t('gui_app.selected_s_not_connected_yet_press_connect') % picked)
            else:
                settings.resource = None
                inst_box.set("")
                conn_status.config(
                    text=manual["message"] if manual else
                    t('gui_app.no_connectable_instrument_found_check_instrument_power'))
        def _discover():
            _t0 = time.perf_counter()
            try:
                return discover_gui_rows(
                    host,
                    hislip_enabled=bool(settings.hislip2_enabled),
                    use_cache=not force)
            finally:
                timing_log.record_event(
                    OUT_DIR, "discovery",
                    time.perf_counter() - _t0)
        run_async(_discover, done)

    def probe_manual_ip(_event=None):
        """Manual IP -> probe HiSLIP + VXI-11 -> merge into the
        connectable list (v30, Maintainer 2026-12-23: typing an IP
        alone changed nothing). Enter in the entry or the
        加入清單 button runs it; 搜尋儀器 with a typed IP
        reports the same outcome via classify_manual_host.
        While connected the list still updates but the current
        connection/selection never switch (Bug 2 guard)."""
        host = manual_var.get().strip()
        if not host:
            conn_status.config(
                text=t('gui_app.enter_a_manual_ip_address_first'))
            return
        import discovery
        try:
            discovery.host_candidates(host)
        except ValueError:
            conn_status.config(
                text=gui_model.classify_manual_host(
                    host, [])["message"])
            return
        conn_status.config(
            text=t('gui_app.probing_manual_ip_s_hislip_and_vxi')
                 % host)

        def done(value, error):
            if error is not None:
                # No raw exception text (Verifier L2).
                conn_status.config(
                    text=t('gui_app.manual_ip_s_probe_failed_could_not') % host)
                return
            entries = discovery.merge_discovery_entries(
                state["instrument_entries"], value)
            state["instrument_entries"] = entries
            rows = gui_model.instrument_rows(entries)
            state["instruments"] = rows
            inst_box["values"] = [
                t('fmt.label_resource') % (r["label"], r["resource"])
                for r in rows]
            manual = gui_model.classify_manual_host(host, entries)
            decision = gui_model.apply_discovery_rows(
                state["machine"], rows,
                preferred_resource=manual["preferred_resource"])
            if decision["action"] == "keep_connected":
                if decision["index"] is not None:
                    inst_box.current(decision["index"])
                else:
                    inst_box.set("")
                conn_status.config(
                    text=manual["message"]
                    + t('gui_app.current_connection_unchanged'))
                return
            if manual["status"] == "ok" and \
                    decision["action"] == "select_first":
                inst_box.current(decision["index"])
                try:
                    state["machine"].select(decision["resource"])
                except ValueError as e:
                    conn_status.config(
                        text=i18n.translate_text(str(e)))
                    return
                settings.resource = decision["resource"]
                conn_status.config(
                    text=manual["message"]
                    + t('gui_app.selected_not_connected_yet_press_connect'))
            else:
                # Failure is stated; the previous selection (if
                # any) is left exactly as it was.
                conn_status.config(text=manual["message"])
        # v33: if this host is already known (discovery rows)
        # as a model without HiSLIP, probe VXI-11 only.
        known_model = None
        for entry in state["instrument_entries"]:
            parts = discovery._tcpip_parts(
                entry.get("resource") or "")
            if parts and parts[0] == host and entry.get("model"):
                known_model = entry["model"]
                break
        def _probe():
            _t0 = time.perf_counter()
            try:
                return discovery.probe_manual_host(
                    host, model=known_model,
                    hislip_enabled=bool(
                        settings.hislip2_enabled))
            finally:
                timing_log.record_event(
                    OUT_DIR, "manual_probe",
                    time.perf_counter() - _t0)
        run_async(_probe, done)

    manual_btn.config(command=probe_manual_ip)
    manual_entry.bind("<Return>", probe_manual_ip)

    def on_instrument_pick(_event=None):
        idx = inst_box.current()
        if 0 <= idx < len(state["instruments"]):
            picked = state["instruments"][idx]
            try:
                state["machine"].select(picked["resource"])
            except ValueError as e:
                conn_status.config(
                        text=i18n.translate_text(str(e)))
                return
            settings.resource = picked["resource"]
            conn_status.config(
                text=t('gui_app.selected_s_not_connected_yet_press_connect')
                     % picked["label"])

    inst_box.bind("<<ComboboxSelected>>", on_instrument_pick)
    btn_row = ttk.Frame(conn, style="Flat.TFrame")
    btn_row.pack(fill="x", pady=(10, 0))
    for _bc in range(3):
        btn_row.columnconfigure(_bc, weight=1, uniform="connbtn")
    search_btn = ttk.Button(
        btn_row, text=t('gui_app.search_instruments'),
        command=lambda: refresh_instruments())  # v37.17 TTL cache
    search_btn.grid(row=0, column=0, sticky="ew")
    connect_btn = ttk.Button(btn_row, text=t('gui_app.connect'),
                             style="Accent.TButton")
    connect_btn.grid(row=0, column=1, sticky="ew", padx=(8, 0))
    disconnect_btn = ttk.Button(btn_row, text=t('gui_app.disconnect'),
                                state="disabled")
    disconnect_btn.grid(row=0, column=2, sticky="ew", padx=(8, 0))
    conn_hint = ttk.Label(
        conn, style="Muted.TLabel",
        text=t('gui_app.step1_conn_hint'))
    conn_hint.pack(anchor="w", pady=(8, 0))
    wrap_label(conn_hint, step1_card)

    def refresh_conn_widgets():
        machine = state["machine"]
        connected = machine.state != "disconnected"
        inst_box.config(state="disabled" if connected
                        else "readonly")
        search_btn.config(state="disabled" if connected
                          else "normal")
        manual_entry.config(state="disabled" if connected
                            else "normal")
        manual_btn.config(state="disabled" if connected
                          else "normal")
        connect_btn.config(state="disabled" if connected
                           else "normal")
        disconnect_btn.config(state="normal" if connected
                              else "disabled")
        settings.connected = connected
        if connected:
            # Unsupported model: still 已連線 (session open) but
            # never plain success green (Verifier F1-UX).
            warning = gui_model.unsupported_model_warning(
                state["machine"].model)
            unverified = gui_model.unverified_model_notice(
                state["machine"].model)
            if warning:
                header_conn.config(
                    text=t('gui_app.s_connected_not_supported')
                         % (state["machine"].model or t('gui_app.instrument')),
                    foreground=THEME["amber"])
            elif unverified:
                header_conn.config(
                    text=t('gui_app.s_connected_not_yet_verified_on_real')
                         % (state["machine"].model or t('gui_app.instrument')),
                    foreground=THEME["amber"])
            else:
                header_conn.config(
                    text=t('gui_app.s_connected')
                         % (state["machine"].model or t('gui_app.instrument')),
                    foreground=THEME["pass"])
        else:
            header_conn.config(text=t('gui_app.not_connected'),
                               foreground=THEME["muted"])
        try:
            refresh_start_btn()
        except NameError:
            pass
        _refresh_summary_safe()

    def do_connect():
        # HiSLIP batch (Maintainer 2026-12-23): a LAN (VXI-11) row or
        # a manual IP is a LAN target -- HiSLIP first, then
        # VXI-11, then same-serial USB, fallback shown in the
        # status line and recorded in live_meta. A LAN-HiSLIP /
        # USB row is an explicit interface choice, respected
        # exactly (discovery.connect_candidates).
        import discovery
        candidates, explicit = discovery.connect_candidates(
            resource=settings.resource,
            rows=state["instruments"],
            manual_host=manual_var.get(),
            hislip_enabled=bool(settings.hislip2_enabled))
        if not candidates:
            conn_status.config(
                text=t('gui_app.select_an_instrument_from_the_drop_down'))
            return
        # v33: known model without HiSLIP (non-B 4/5, MDO3)
        # already skipped the HiSLIP candidate above; also
        # suppress the HiSLIP hint text for that target.
        hislip_expected = discovery.hislip_expected_for(
            resource=settings.resource,
            rows=state["instruments"],
            manual_host=manual_var.get())
        conn_status.config(text=t('gui_app.connecting'))
        connect_btn.config(state="disabled")

        def open_session():
            from live_session import connect_with_fallback
            _t0 = time.perf_counter()
            try:
                return connect_with_fallback(
                    candidates, explicit=explicit,
                    hislip_expected=hislip_expected)
            finally:
                timing_log.record_event(
                    OUT_DIR, "connect",
                    time.perf_counter() - _t0)

        def done(value, error):
            if error is not None:
                conn_status.config(text=t('gui_app.connection_failed_s') % error)
                refresh_conn_widgets()
                return
            sess, idn, conn_info = value
            parts = [p.strip() for p in idn.split(",")]
            model = parts[1] if len(parts) > 1 else idn
            state["session"] = sess
            settings.resource = conn_info["actual_resource"]
            state["machine"].connect(
                conn_info["actual_resource"], model)
            via = t('fmt.paren_pair') % (model, conn_info["interface"])
            if conn_info["fallback"]:
                # v37.6: one short line; detail in live_meta.
                via += t('gui_app.fell_back_s') % (
                    t('gui_app.hislip_fallback_short')
                    if "HiSLIP" in (
                        conn_info["fallback_reason"] or "")
                    else conn_info["fallback_reason"])
            warning = gui_model.unsupported_model_warning(model)
            unverified = gui_model.unverified_model_notice(model)
            if warning:
                conn_status.config(
                    text=t('gui_app.connected_s_s_cannot_measure_disconnect_and') % (via, warning))
            elif unverified:
                conn_status.config(
                    text=t('gui_app.connected_s_s_measurement_proceeds_and_results') % (via, unverified))
            else:
                conn_status.config(text=t('gui_app.connected_s') % via)
            refresh_conn_widgets()
        run_async(open_session, done)

    def do_disconnect():
        """中斷 = forced disconnect: close the session now, even
        mid-measurement (the worker aborts on the closed
        session; its error is suppressed as user-forced)."""
        forced = state["machine"].disconnect()
        state["force_disconnected"] = forced
        sess, state["session"] = state["session"], None
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass
        conn_status.config(
            text=t('gui_app.disconnected_measurement_forcibly_aborted') if forced
            else t('gui_app.not_connected_2'))
        refresh_conn_widgets()
    connect_btn.config(command=do_connect)
    disconnect_btn.config(command=do_disconnect)

    # Step 1 source switch + file box; capture window moves to
    # step 3, bandwidth/CSV/normalization to step 3's advanced
    # fold (v37.11). imp keeps naming the file box.
    imp = file_box
    source_var = tk.StringVar(value="live")
    ttk.Label(src_holder, text=t('gui_app.source'),
              style="Muted.TLabel").pack(anchor="w", pady=(0, 4))
    src_row = ttk.Frame(src_holder, style="Flat.TFrame")
    src_row.pack(anchor="w", pady=(0, 12))
    for _val, _txt in (("live", t('gui_app.live_capture')),
                       ("offline", t('gui_app.import_file'))):
        ttk.Radiobutton(src_row, text=_txt, value=_val,
                        variable=source_var,
                        style="Seg.TRadiobutton").pack(
                            side="left", padx=(0, 6))
    file_var = tk.StringVar()
    file_pair = {"ch1": "", "ch2": ""}
    frow = ttk.Frame(imp, style="Flat.TFrame")
    frow.pack(fill="x", pady=(8, 0))
    file_entry = ttk.Entry(frow, textvariable=file_var)
    file_entry.pack(side="left", fill="x", expand=True)
    imp_hint = ttk.Label(
        imp, style="Muted.TLabel",
        text=t('gui_app.for_a_merged_csv_time_ch1_ch2'))
    imp_hint.pack(anchor="w", pady=(6, 0))
    wrap_label(imp_hint, step1_card)
    # v37.2: opt-in level normalization for offset-shifted
    # offline files (levels never cross VIL/VIH).
    normalize_var = tk.BooleanVar(
        value=bool(settings.offline_normalize_levels))
    ttk.Checkbutton(
        adv3_norm, text=t('gui_app.offline_normalize_levels'),
        variable=normalize_var).pack(anchor="w", pady=(10, 0))
    normalize_hint = ttk.Label(
        adv3_norm, style="Muted.TLabel",
        text=t('gui_app.offline_normalize_levels_hint'))
    normalize_hint.pack(anchor="w", pady=(2, 0))
    wrap_label(normalize_hint, step3_card)

    def _persist_normalize(*_a):
        settings.offline_normalize_levels = bool(
            normalize_var.get())
        from settings import update_settings
        update_settings(
            SETTINGS_PATH,
            offline_normalize_levels=bool(normalize_var.get()))
    normalize_var.trace_add("write", _persist_normalize)

    def _set_offline_files(ch1, ch2=""):
        file_pair["ch1"], file_pair["ch2"] = ch1, ch2
        file_var.set(" + ".join(os.path.basename(p)
                                 for p in (ch1, ch2) if p))
        _refresh_summary_safe()

    def _pick_mate(have_path, have_channel):
        """No auto-pair found: ask for the other channel file;
        never fail silently."""
        missing = 3 - have_channel
        messagebox.showinfo(
            t('gui_app.paired_file_needed'),
            t('gui_app.s_is_ch_d_s_no_matching')
            % (os.path.basename(have_path), have_channel,
               "SCL" if have_channel == 1 else "SDA", missing,
               missing, "SCL" if missing == 1 else "SDA"))
        mate = filedialog.askopenfilename(
            title=t('gui_app.select_the_ch_d_s_waveform_file')
                  % (missing, "SCL" if missing == 1 else "SDA"),
            filetypes=[(t('gui_app.waveform_files'), "*.csv *.wfm *.WFM *.isf"),
                       (t('gui_app.all_files'), "*.*")])
        if not mate:
            return
        files = ([have_path, mate] if have_channel == 1
                 else [mate, have_path])
        _set_offline_files(*files)

    def pick_file():
        from wfm_isf import (resolve_offline_files,
                             confirm_offline_pair)
        path = filedialog.askopenfilename(
            title=t('gui_app.select_waveform_file'),
            filetypes=[(t('gui_app.waveform_files'), "*.csv *.wfm *.WFM *.isf"),
                       ("CSV", "*.csv"), ("WFM", "*.wfm *.WFM"),
                       (t('gui_app.all_files'), "*.*")])
        if not path:
            return
        try:
            resolved = resolve_offline_files(path)
        except Exception as e:
            messagebox.showerror(t('gui_app.cannot_import'), i18n.translate_text(str(e)))
            return
        status = resolved["status"]
        if status == "merged":
            _set_offline_files(path)
        elif status == "pair":
            _set_offline_files(*resolved["files"])
        elif status == "needs_pair":
            _pick_mate(path, resolved["have_channel"])
        else:  # needs_channel_confirm: filename says nothing
            _clk, _dat = (("SMBCLK", "SMBDAT")
                          if settings.protocol == "smbus"
                          else ("SCL", "SDA"))
            yes = messagebox.askyesnocancel(
                t('gui_app.confirm_channel'),
                t('gui_app.cannot_tell_from_the_file_name_which')
                % (os.path.basename(path), _clk, _dat))
            if yes is None:
                return
            channel = 1 if yes else 2
            resolved = confirm_offline_pair(path, channel)
            if resolved["status"] == "pair":
                _set_offline_files(*resolved["files"])
            else:
                _pick_mate(path, channel)
    file_btn = ttk.Button(frow, text=t('gui_app.select_file'), command=pick_file)
    file_btn.pack(side="left", padx=(8, 0))
    ttk.Label(window_holder, text=t('gui_app.capture_window'),
              style="Muted.TLabel").pack(anchor="w", pady=(14, 4))
    window_var = tk.IntVar(value=int(settings.window_us))
    window_btns = []
    long_window_btns = []
    wrow = ttk.Frame(window_holder, style="Flat.TFrame")
    wrow.pack(anchor="w")
    # 50/100 ms long windows are SMBus-only (tTIMEOUT
    # 25-35 ms judgement); disabled under I2C (v37).
    for _wi, (us, label) in enumerate(
            ((400, "400 µs"), (1000, "1 ms"), (2000, "2 ms"),
             (50000, "50 ms"), (100000, "100 ms"))):
        b = ttk.Radiobutton(wrow, text=label, value=us,
                            variable=window_var,
                            style="Seg.TRadiobutton")
        b.grid(row=_wi // 3, column=_wi % 3, sticky="w",
               padx=(0, 6), pady=(0, 6))
        window_btns.append(b)
        if us >= 50000:
            long_window_btns.append(b)
    # v37.6 custom capture window (us), applied as typed.
    crow = ttk.Frame(window_holder, style="Flat.TFrame")
    crow.pack(anchor="w", pady=(6, 0))
    ttk.Label(crow, text=t('gui_app.custom_capture_window'),
              style="Muted.TLabel").pack(side="left")
    _fixed_windows = (400, 1000, 2000, 50000, 100000)
    custom_window_var = tk.StringVar(
        value=("" if int(settings.window_us) in _fixed_windows
               else str(int(settings.window_us))))
    custom_window_entry = ttk.Entry(
        crow, textvariable=custom_window_var, width=10)
    custom_window_entry.pack(side="left", padx=(6, 4))
    ttk.Label(crow, text="µs", style="Muted.TLabel").pack(
        side="left")
    custom_window_hint = ttk.Label(
        window_holder, style="Muted.TLabel",
        text=t('gui_app.custom_capture_window_hint_i2c'))
    custom_window_hint.pack(anchor="w", pady=(2, 0))
    wrap_label(custom_window_hint, step3_card)
    _window_sync = {"busy": False}

    def _on_custom_window(*_a):
        if _window_sync["busy"]:
            return
        text = custom_window_var.get().strip()
        if not text:
            return
        try:
            value = int(text)
        except ValueError:
            return  # collect/validate reports it, no silent fix
        _window_sync["busy"] = True
        try:
            window_var.set(value)
        finally:
            _window_sync["busy"] = False
        settings.window_us = value
        update_settings(SETTINGS_PATH,
                        capture_window_us=value)
    custom_window_var.trace_add("write", _on_custom_window)

    def _on_window_var(*_a):
        value = int(window_var.get())
        settings.window_us = value
        update_settings(SETTINGS_PATH,
                        capture_window_us=value)
        if (not _window_sync["busy"]
                and value in _fixed_windows
                and custom_window_var.get().strip()):
            _window_sync["busy"] = True
            try:
                custom_window_var.set("")
            finally:
                _window_sync["busy"] = False
    window_var.trace_add("write", _on_window_var)

    # Channel bandwidth (Maintainer 2026-12-23): 不限制 (default) /
    # 20 MHz, both channels alike, live only (offline greys out,
    # same convention as trigger/window), persisted.
    ttk.Label(adv3_bw, text=t('gui_app.channel_bandwidth'),
              style="Muted.TLabel").pack(anchor="w", pady=(2, 4))
    bandwidth_var = tk.StringVar(value=settings.channel_bandwidth)
    bandwidth_btns = []
    brow = ttk.Frame(adv3_bw, style="Flat.TFrame")
    brow.pack(anchor="w")
    for _val, _txt in gui_model.CHANNEL_BANDWIDTHS:
        _b = ttk.Radiobutton(brow, text=_txt, value=_val,
                             variable=bandwidth_var,
                             style="Seg.TRadiobutton")
        _b.pack(side="left", padx=(0, 6))
        bandwidth_btns.append(_b)

    def _persist_bandwidth(*_a):
        settings.channel_bandwidth = bandwidth_var.get()
        from settings import update_settings
        update_settings(SETTINGS_PATH,
                        channel_bandwidth=bandwidth_var.get())
    bandwidth_var.trace_add("write", _persist_bandwidth)
    # v37.6 waveform CSV retention opt-in (default off).
    save_csv_var = tk.BooleanVar(
        value=bool(settings.save_waveform_csv))
    ttk.Checkbutton(
        adv3_csv, text=t('gui_app.save_waveform_csv'),
        variable=save_csv_var).pack(anchor="w", pady=(10, 0))
    save_csv_hint = ttk.Label(
        adv3_csv, style="Muted.TLabel",
        text=t('gui_app.save_waveform_csv_hint'))
    save_csv_hint.pack(anchor="w", pady=(2, 0))
    wrap_label(save_csv_hint, step3_card)

    def _persist_save_csv(*_a):
        settings.save_waveform_csv = bool(save_csv_var.get())
        update_settings(
            SETTINGS_PATH,
            save_waveform_csv=bool(save_csv_var.get()))
    save_csv_var.trace_add("write", _persist_save_csv)
    channels_label = ttk.Label(
        imp, text=t('gui_app.channels_scl_ch1_sda_ch2'),
        style="Muted.TLabel")
    channels_label.pack(anchor="w", pady=(12, 0))
    # v37.11 probe-reminder setting (step 3 advanced): mirrors
    # the reminder dialog's "do not show again" persisted flag,
    # so it can be turned back on from settings.
    probe_reminder_var = tk.BooleanVar(
        value=not state["probe_reminder_dismissed"])
    ttk.Checkbutton(
        adv3_probe, text=t('gui_app.probe_reminder_setting'),
        variable=probe_reminder_var).pack(
            anchor="w", pady=(10, 0))

    def _persist_probe_reminder(*_a):
        state["probe_reminder_dismissed"] = (
            not probe_reminder_var.get())
        update_settings(
            SETTINGS_PATH,
            probe_reminder_dismissed=bool(
                state["probe_reminder_dismissed"]))
    probe_reminder_var.trace_add(
        "write", _persist_probe_reminder)
    state["probe_reminder_var"] = probe_reminder_var

    # Step 2: protocol + mode/speed + spec (v37.11). Holders
    # keep visual order: protocol, mode frame, spec selector.
    proto = step2_body
    ttk.Label(proto, text=t('gui_app.protocol'), style="Muted.TLabel").pack(
        anchor="w", pady=(0, 4))
    # Protocol selection (v37): I2C / SMBus segmented; the
    # settings below swap per protocol (I2C mode+VDD+spec, or
    # SMBus speed class + VIH version) -- one page, no scroll.
    protocol_var = tk.StringVar(value=settings.protocol)
    prow = ttk.Frame(proto, style="Flat.TFrame")
    prow.pack(anchor="w")
    for _val, _txt in gui_model.PROTOCOLS:
        ttk.Radiobutton(prow, text=_txt, value=_val,
                        variable=protocol_var,
                        style="Seg.TRadiobutton").pack(
                            side="left", padx=(0, 6))
    mode_holder = _holder(proto)
    spec_holder = _holder(proto)
    i2c_frame = ttk.Frame(mode_holder, style="Flat.TFrame")
    smbus_frame = ttk.Frame(mode_holder, style="Flat.TFrame")
    mode_var = tk.StringVar(value="Fm")
    ttk.Label(i2c_frame, text=t('gui_app.mode'),
              style="Muted.TLabel").pack(anchor="w", pady=(12, 4))
    mrow = ttk.Frame(i2c_frame, style="Flat.TFrame")
    mrow.pack(anchor="w")
    for mode in gui_model.MODES:
        ttk.Radiobutton(mrow, text=mode, value=mode,
                        variable=mode_var,
                        style="Seg.TRadiobutton").pack(
                            side="left", padx=(0, 6))
    ttk.Label(i2c_frame,
              text=t('gui_app.hs_requires_a_supporting_device'),
              style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
    vdd_var = tk.StringVar(value="5.0")
    vrow = ttk.Frame(i2c_frame, style="Flat.TFrame")
    vrow.pack(anchor="w", pady=(10, 0))
    ttk.Label(vrow, text=t('gui_app.vdd_label'),
              style="Muted.TLabel").pack(side="left")
    ttk.Entry(vrow, textvariable=vdd_var, width=8).pack(side="left")
    # SMBus settings: speed class + VIH version (fixed
    # thresholds; legacy VIH 2.1 V for pre-3.0 devices).
    smbus_speed_var = tk.StringVar(value=settings.smbus_speed)
    ttk.Label(smbus_frame, text=t('gui_app.smbus_speed_class'),
              style="Muted.TLabel").pack(anchor="w", pady=(12, 4))
    srow = ttk.Frame(smbus_frame, style="Flat.TFrame")
    srow.pack(anchor="w")
    for _val, _txt in gui_model.SMBUS_SPEEDS:
        ttk.Radiobutton(srow, text=_txt, value=_val,
                        variable=smbus_speed_var,
                        style="Seg.TRadiobutton").pack(
                            side="left", padx=(0, 6))
    smbus_vih_var = tk.StringVar(value=settings.smbus_vih)
    ttk.Label(smbus_frame, text=t('gui_app.smbus_vih_version'),
              style="Muted.TLabel").pack(anchor="w", pady=(12, 4))
    vihrow = ttk.Frame(smbus_frame, style="Flat.TFrame")
    vihrow.pack(anchor="w")
    for _val, _key in (("current", 'gui_app.smbus_vih_current'),
                       ("legacy", 'gui_app.smbus_vih_legacy')):
        ttk.Radiobutton(vihrow, text=t(_key), value=_val,
                        variable=smbus_vih_var,
                        style="Seg.TRadiobutton").pack(
                            anchor="w", pady=(0, 6))
    # v37.15 attribution premise declaration: session-only
    # (never persisted), default undeclared.
    smbus_premise_var = tk.BooleanVar(
        value=bool(settings.smbus_attribution_premise))
    ttk.Checkbutton(
        smbus_frame,
        text=t('gui_app.smbus_attribution_premise'),
        variable=smbus_premise_var).pack(
            anchor="w", pady=(12, 0))
    premise_hint = ttk.Label(
        smbus_frame, style="Muted.TLabel",
        text=t('gui_app.smbus_attribution_premise_hint'))
    premise_hint.pack(anchor="w", pady=(2, 0))
    wrap_label(premise_hint, step2_card)

    def _sync_premise(*_a):
        settings.smbus_attribution_premise = bool(
            smbus_premise_var.get())
        _refresh_summary_safe()
    smbus_premise_var.trace_add("write", _sync_premise)
    speed_hint = ttk.Label(
        smbus_frame, style="Muted.TLabel",
        text=t('gui_app.smbus_speed_class_hint'))
    speed_hint.pack(anchor="w", pady=(6, 0))
    wrap_label(speed_hint, step2_card)
    smbus_note = ttk.Label(
        smbus_frame, style="Muted.TLabel",
        text=t('gui_app.smbus_capture_note'))
    smbus_note.pack(anchor="w", pady=(10, 0))
    wrap_label(smbus_note, step2_card)
    thresh_label = ttk.Label(mode_holder, text="",
                             style="Card.TLabel")
    thresh_label.pack(anchor="w", pady=(6, 0))

    def refresh_thresholds(*_a):
        if protocol_var.get() == "smbus":
            vih = 2.1 if smbus_vih_var.get() == "legacy" else 1.35
            thresh_label.config(
                text=t('gui_app.thresholds_label_smbus') % vih)
            return
        try:
            vdd = float(vdd_var.get())
            thresh_label.config(
                text=t('gui_app.thresholds_label')
                     % (0.3 * vdd, 0.7 * vdd))
        except ValueError:
            thresh_label.config(text=t('gui_app.vdd_must_be_a_number'))
    vdd_var.trace_add("write", refresh_thresholds)
    vdd_var.trace_add(
        "write", lambda *_a: _refresh_summary_safe())
    mode_var.trace_add(
        "write", lambda *_a: _refresh_summary_safe())

    def refresh_protocol(*_a):
        is_smbus = protocol_var.get() == "smbus"
        settings.protocol = protocol_var.get()
        settings.smbus_speed = smbus_speed_var.get()
        settings.smbus_vih = smbus_vih_var.get()
        settings.smbus_attribution_premise = bool(
            smbus_premise_var.get())
        i2c_frame.pack_forget()
        smbus_frame.pack_forget()
        (smbus_frame if is_smbus else i2c_frame).pack(
            anchor="w", fill="x", before=thresh_label)
        channels_label.config(
            text=t('gui_app.channels_smbclk_ch1_smbdat_ch2'
                   if is_smbus else
                   'gui_app.channels_scl_ch1_sda_ch2'))
        live = source_var.get() == "live"
        for b in long_window_btns:
            b.config(state="normal" if live and is_smbus
                     else "disabled")
        if not is_smbus and int(window_var.get()) in (
                50000, 100000):
            window_var.set(400)
        custom_window_hint.config(text=t(
            'gui_app.custom_capture_window_hint_smbus'
            if is_smbus else
            'gui_app.custom_capture_window_hint_i2c'))
        refresh_thresholds()
        # v37.2: title + spec row follow the protocol -- SMBus
        # mode must not read I2C / UM10204. On the results
        # page the title stays with the result's protocol.
        if state.get("page") != "results":
            root.title(t(gui_model.title_key(settings.protocol)))
            if state.get("title_label") is not None:
                state["title_label"].config(
                    text=t(gui_model.title_key(settings.protocol)))
        refresh_spec_widgets()
        update_settings(SETTINGS_PATH,
                        protocol=settings.protocol,
                        smbus_speed=settings.smbus_speed,
                        smbus_vih=settings.smbus_vih)
        _refresh_summary_safe()
    protocol_var.trace_add("write", refresh_protocol)
    smbus_speed_var.trace_add("write", refresh_protocol)
    smbus_vih_var.trace_add("write", refresh_protocol)
    refresh_protocol()
    # Spec selector (v28): original read-only, custom copies
    # editable on the results page. Switching here applies to
    # the next measurement's judgment (re-judged after capture)
    # and to an existing result immediately.
    ttk.Label(spec_holder, text=t('gui_app.spec'),
              style="Muted.TLabel").pack(anchor="w", pady=(14, 4))
    spec_var_settings = tk.StringVar(value=state["spec"].label)
    spec_box_settings = ttk.Combobox(
        spec_holder, textvariable=spec_var_settings,
        state="readonly", width=32)
    spec_box_settings.pack(anchor="w", fill="x")
    spec_box_settings.bind(
        "<<ComboboxSelected>>",
        lambda _e: on_spec_pick(spec_var_settings))
    # Limit-editing guardrails in step 2's advanced fold
    # (v37.11): same edit-limits switch + custom-spec buttons
    # as the results spec row, sharing one variable/state.
    edit_limits_var = tk.BooleanVar(value=False)
    state["edit_limits_var"] = edit_limits_var
    spec_edit_check_settings = ttk.Checkbutton(
        adv2_edit, text=t('gui_app.edit_limits'),
        variable=edit_limits_var,
        command=lambda: set_edit_limits(
            edit_limits_var.get()))
    spec_edit_check_settings.pack(anchor="w", pady=(2, 0))
    spec_btn_row = ttk.Frame(adv2_edit, style="Flat.TFrame")
    spec_btn_row.pack(fill="x", pady=(8, 0))
    for _sc in range(3):
        spec_btn_row.columnconfigure(
            _sc, weight=1, uniform="specbtn")
    spec_copy_btn_settings = ttk.Button(
        spec_btn_row, text=t('gui_app.copy_to_custom'),
        command=lambda: create_custom_spec())
    spec_copy_btn_settings.grid(row=0, column=0, sticky="ew")
    spec_delete_btn_settings = ttk.Button(
        spec_btn_row, text=t('gui_app.delete_custom'),
        command=delete_custom_spec)
    spec_delete_btn_settings.grid(
        row=0, column=1, sticky="ew", padx=(8, 0))
    spec_restore_btn_settings = ttk.Button(
        spec_btn_row, text=t('gui_app.restore_original'),
        command=restore_original_spec)
    spec_restore_btn_settings.grid(
        row=0, column=2, sticky="ew", padx=(8, 0))
    state.setdefault("spec_buttons", []).extend(
        [spec_copy_btn_settings, spec_delete_btn_settings,
         spec_restore_btn_settings, spec_edit_check_settings])
    state.setdefault("spec_delete_btns", []).append(
        spec_delete_btn_settings)
    proto_hint = ttk.Label(
        adv2_edit, style="Muted.TLabel",
        text=t('gui_app.the_um10204_original_is_read_only_copy'))
    proto_hint.pack(anchor="w", pady=(6, 0))
    wrap_label(proto_hint, step2_card)
    # v37.10 Include R/W bit (app note p.4): decode address
    # display 50:Write <-> A0/A1, persisted, judgement
    # unchanged; toggling re-renders the decode drawer.
    include_rw_var = tk.BooleanVar(
        value=bool(settings.include_rw_bit))
    ttk.Checkbutton(
        adv2_include, text=t('gui_app.include_rw_bit'),
        variable=include_rw_var).pack(anchor="w", pady=(10, 0))
    include_rw_hint = ttk.Label(
        adv2_include, style="Muted.TLabel",
        text=t('gui_app.include_rw_bit_hint'))
    include_rw_hint.pack(anchor="w", pady=(2, 0))
    wrap_label(include_rw_hint, step2_card)

    def _persist_include_rw(*_a):
        settings.include_rw_bit = bool(include_rw_var.get())
        update_settings(
            SETTINGS_PATH,
            include_rw_bit=bool(include_rw_var.get()))
        try:
            refresh_decode_drawer()
        except NameError:
            pass
    include_rw_var.trace_add("write", _persist_include_rw)
    state.setdefault("spec_boxes", []).append(
        (spec_var_settings, spec_box_settings))

    # Step 3: trigger settings (v37.11; capture window holder
    # below it was filled earlier from the old source card).
    trig_frame = trig_holder
    # cond_var stores the SCPI condition code (v34): display
    # labels follow the language, the selection never breaks.
    cond_var = tk.StringVar(
        value=gui_model.TRIGGER_CONDITIONS[0][1])
    ttk.Label(trig_frame, text=t('gui_app.condition_enabled_for_live_capture'),
              style="Muted.TLabel").pack(anchor="w", pady=(0, 4))
    cond_btns = []
    _short = {"STARt": "START", "STOP": "STOP",
              "REPEATstart": "Repeated START",
              "ACKMISS": "Missing ACK", "ADDRess": "Address",
              "DATa": "Data", "ADDRANDDATA": "Addr+Data"}
    _crow = ttk.Frame(trig_frame, style="Flat.TFrame")
    _crow.pack(anchor="w")
    for _i, _row in enumerate(gui_model.TRIGGER_CONDITIONS):
        _b = ttk.Radiobutton(
            _crow, text=_short.get(_row[1], _row[1]),
            value=_row[1], variable=cond_var,
            style="Seg.TRadiobutton")
        _b.grid(row=_i // 2, column=_i % 2, sticky="w",
                padx=(0, 6), pady=(0, 6))
        cond_btns.append(_b)
    addr_var = tk.StringVar()
    data_var = tk.StringVar()
    arow = ttk.Frame(trig_frame, style="Flat.TFrame")
    arow.pack(fill="x", pady=(8, 0))
    addr_label = ttk.Label(
        arow, text=t('gui_app.address_blank_not_written_7f_is_10'),
        style="Muted.TLabel")
    addr_label.pack(anchor="w")
    wrap_label(addr_label, step3_card)
    addr_entry = ttk.Entry(arow, textvariable=addr_var, width=14)
    addr_entry.pack(anchor="w", pady=(4, 0))
    drow = ttk.Frame(trig_frame, style="Flat.TFrame")
    drow.pack(fill="x", pady=(8, 0))
    data_label = ttk.Label(
        drow,
        text=t('gui_app.data_blank_not_written_bytes_separated_by'),
        style="Muted.TLabel")
    data_label.pack(anchor="w")
    wrap_label(data_label, step3_card)
    data_entry = ttk.Entry(drow, textvariable=data_var, width=22)
    data_entry.pack(anchor="w", pady=(4, 0))
    trig_summary = ttk.Label(trig_frame, text="",
                             foreground=THEME["scl"],
                             background=THEME["panel"],
                             font=(MONO, 10))
    trig_summary.pack(anchor="w", pady=(4, 0))
    wrap_label(trig_summary, step3_card)
    trig_widgets = cond_btns + [addr_entry, data_entry]

    def refresh_trigger(*_a):
        _label, _cond, uses_addr, uses_data = \
            gui_model.condition_by_label(cond_var.get())
        live = source_var.get() == "live"
        addr_entry.config(
            state="normal" if live and uses_addr else "disabled")
        data_entry.config(
            state="normal" if live and uses_data else "disabled")
        for _b in cond_btns:
            _b.config(state="normal" if live else "disabled")
        footer_right.config(
            text=t('gui_app.capture_s_bandwidth_s_curve')
            % (gui_model.window_label(int(window_var.get())),
               gui_model.bandwidth_label(bandwidth_var.get()))
            if live else t('gui_app.offline_file'))
        try:
            summary = gui_model.resolve_trigger(
                cond_var.get(), addr_var.get(),
                data_var.get())["summary"]
            trig_summary.config(text=t('gui_app.effective_s_trigger') % summary)
        except ValueError as e:
            trig_summary.config(text=str(e))
        _refresh_summary_safe()

    def refresh_source(*_a):
        live = source_var.get() == "live"
        # Step 1 shows only the chosen source's box (v37.11);
        # hidden widgets keep their variables/callbacks.
        live_box.pack_forget()
        file_box.pack_forget()
        (live_box if live else file_box).pack(
            fill="x", after=src_holder)
        file_entry.config(state="disabled" if live else "readonly")
        file_btn.config(state="disabled" if live else "normal")
        for b in window_btns:
            b.config(state="normal" if live else "disabled")
        if live and protocol_var.get() != "smbus":
            for b in long_window_btns:
                b.config(state="disabled")
        for b in bandwidth_btns:
            b.config(state="normal" if live else "disabled")
        custom_window_entry.config(
            state="normal" if live else "disabled")
        refresh_trigger()
        try:
            refresh_start_btn()
        except NameError:
            pass

    window_var.trace_add("write", refresh_trigger)
    bandwidth_var.trace_add("write", refresh_trigger)
    source_var.trace_add("write", refresh_source)
    cond_var.trace_add("write", refresh_trigger)
    addr_var.trace_add("write", refresh_trigger)
    data_var.trace_add("write", refresh_trigger)
    refresh_source()

    status_label = ttk.Label(footer, text=t('gui_app.ready'),
                             foreground=THEME["muted"])
    status_label.pack(side="left")

    def collect_settings():
        settings.source = source_var.get()
        settings.manual_host = manual_var.get()
        settings.file_path = file_pair["ch1"]
        settings.file_path2 = file_pair["ch2"]
        settings.offline_normalize_levels = bool(
            normalize_var.get())
        _custom = custom_window_var.get().strip()
        if _custom:
            try:
                settings.window_us = int(_custom)
            except ValueError:
                settings.window_us = -1  # validate() reports
        else:
            settings.window_us = int(window_var.get())
        settings.save_waveform_csv = bool(save_csv_var.get())
        settings.include_rw_bit = bool(include_rw_var.get())
        settings.hislip2_enabled = bool(hislip_var.get())
        settings.channel_bandwidth = bandwidth_var.get()
        settings.protocol = protocol_var.get()
        settings.smbus_speed = smbus_speed_var.get()
        settings.smbus_vih = smbus_vih_var.get()
        settings.smbus_attribution_premise = bool(
            smbus_premise_var.get())
        settings.mode = mode_var.get()
        try:
            settings.vdd = float(vdd_var.get())
        except ValueError:
            settings.vdd = -1
        settings.trigger_label = cond_var.get()
        settings.address_text = addr_var.get()
        settings.data_text = data_var.get()
        return settings

    def refresh_summary():
        """Bottom summary bar follows every choice (v37.11):
        source / protocol+mode or speed+VIH / spec / trigger /
        capture window / connection, plus the missing hint."""
        try:
            trig = gui_model.resolve_trigger(
                cond_var.get(), addr_var.get(),
                data_var.get())["summary"]
            trig_error = ""
        except ValueError as e:
            trig, trig_error = "", str(e)
        _custom = custom_window_var.get().strip()
        window_us = _custom or int(window_var.get())
        spec_label = (
            t('gui_app.smbus_spec_original_label')
            if protocol_var.get() == "smbus"
            else state["spec"].label)
        summary, missing = gui_model.build_settings_summary(
            source_var.get(), protocol_var.get(), mode_var.get(),
            vdd_var.get(), smbus_speed_var.get(),
            smbus_vih_var.get(), trig, window_us,
            state["machine"].state != "disconnected",
            model=state["machine"].model,
            file_name=file_var.get(), spec_label=spec_label,
            trigger_error=trig_error)
        summary_label.config(text=summary)
        missing_label.config(
            text=missing or t('gui_app.summary_ready'),
            foreground=THEME["amber"] if missing
            else THEME["pass"])
    state["refresh_summary"] = refresh_summary

    def refresh_start_btn():
        """Live capture needs 連線 first; offline always runnable."""
        live = source_var.get() == "live"
        ok = (not live) or state["machine"].can_measure("live")
        start_btn.config(state="normal" if ok else "disabled")
        if live and not ok:
            status_label.config(
                text=t('gui_app.before_live_capture_select_an_instrument_and'))
        elif status_label.cget("text").startswith(t('gui_app.before_live_capture')):
            status_label.config(text=t('gui_app.ready'))

    def show_probe_reminder():
        """Probe-check reminder before live acquisition (v34,
        Maintainer 2026-12-23): one quick-confirm dialog, never a
        hard block -- Continue (Enter) proceeds, Cancel returns
        to the settings page. "Do not show again" persists in
        settings.json. Returns True to proceed."""
        dialog = tk.Toplevel(root)
        dialog.title(t('gui.probe_reminder_title'))
        dialog.transient(root)
        dialog.grab_set()
        dialog.resizable(False, False)
        ttk.Label(dialog, padding=(16, 12), wraplength=540,
                  justify="left",
                  text=t('gui.probe_reminder_body')).pack(
                      anchor="w")
        dont_show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            dialog, text=t('gui.probe_reminder_dont_show'),
            variable=dont_show_var).pack(anchor="w",
                                          padx=(16, 0))
        chosen = {"proceed": False}
        btn_row = ttk.Frame(dialog, padding=(16, 12))
        btn_row.pack(fill="x")

        def confirm():
            chosen["proceed"] = True
            if dont_show_var.get():
                state["probe_reminder_dismissed"] = True
                update_settings(
                    SETTINGS_PATH, probe_reminder_dismissed=True)
                probe_reminder_var.set(False)
            dialog.destroy()
        continue_btn = ttk.Button(
            btn_row, text=t('gui.probe_reminder_continue'),
            style="Accent.TButton", command=confirm)
        continue_btn.pack(side="right")
        ttk.Button(btn_row, text=t('gui_app.cancel'),
                   command=dialog.destroy).pack(
                       side="right", padx=(0, 8))
        dialog.bind("<Return>", lambda _e: confirm())
        dialog.bind("<Escape>",
                    lambda _e: dialog.destroy())
        continue_btn.focus_set()
        root.wait_window(dialog)
        return chosen["proceed"]

    def start_measurement():
        collect_settings()
        errors = settings.validate()
        if errors:
            messagebox.showerror(t('gui_app.cannot_start_measurement'), "\n".join(errors))
            return
        if gui_model.probe_reminder_needed(
                settings.source,
                state.get("probe_reminder_dismissed")):
            if not show_probe_reminder():
                return
        try:
            state["machine"].begin_measure(settings.source)
        except ValueError as e:
            messagebox.showerror(t('gui_app.cannot_start_measurement'), i18n.translate_text(str(e)))
            return
        state["force_disconnected"] = False
        status_label.config(text=t('gui_app.measuring'))
        start_btn.config(state="disabled")

        def done(value, error):
            state["machine"].end_measure()
            refresh_conn_widgets()
            refresh_start_btn()
            if error is not None:
                status_label.config(text=t('gui_app.ready'))
                if state["force_disconnected"]:
                    state["force_disconnected"] = False
                    return  # user-forced 中斷, not a failure
                # Decode 建表失敗 happens after the measurement
                # outputs are saved — title must not claim the
                # measurement itself failed.
                title = (t('gui_app.decode_table_build_failed')
                         if isinstance(error,
                                       DecodeTableBuildError)
                         else t('gui_app.measurement_failed'))
                messagebox.showerror(title, i18n.translate_text(str(error)))
                return
            status_label.config(text=t('gui_app.ready'))
            show_results(value)
        # v37.2: snapshot the settings for the worker. The
        # settings object is shared with the settings page;
        # switching protocol during a long offline measure
        # must not flip the running measurement's protocol
        # (SMBus selected, I2C 13-item result).
        import copy as _copy
        snapshot = _copy.copy(settings)
        if snapshot.source == "live":
            sess = state["session"]
            run_async(lambda: run_live_measurement(
                snapshot, session=sess), done)
        else:
            run_async(lambda: run_offline_measurement(snapshot),
                      done)

    start_btn = ttk.Button(
        summary_bar,
        text=t('gui_app.start_measurement') + " F5",
        style="Accent.TButton", command=start_measurement)
    start_btn.grid(row=0, column=1, rowspan=2, sticky="e",
                   padx=(16, 0))

    def _f5_start(_event=None):
        if (state.get("page") != "results"
                and str(start_btn.cget("state")) == "normal"):
            start_measurement()
    root.bind("<F5>", _f5_start, add="+")
    refresh_start_btn()
    refresh_summary()

    # ---------- results page ----------
    # v37.12 clean layout (mockup): verdict banner (locate fail /
    # measure again / export menu) / spec row / left measurement
    # table + right waveform (Figure 38) / decode table below.
    # Electrical verdict, waveform+instance nav and decode stay
    # visible together; the scroll page (min content height)
    # keeps 1100x700 reachable without clipping.
    page_results.columnconfigure(0, weight=1)
    page_results.rowconfigure(2, weight=5)
    page_results.rowconfigure(3, weight=2)
    banner = ttk.Frame(page_results, style="BannerNa.TFrame",
                       padding=(16, 6))
    banner.grid(row=0, column=0, sticky="ew", pady=(0, 8))
    verdict_label = ttk.Label(banner, text="—",
                              font=(FONT, 16, "bold"),
                              background=THEME["panel"])
    verdict_label.pack(side="left")
    counts_label = ttk.Label(banner, text="",
                             font=(FONT, 12, "bold"),
                             background=THEME["panel"])
    counts_label.pack(side="left", padx=(24, 0))
    setup_label = ttk.Label(banner, text="", justify="right",
                            wraplength=420,
                            foreground=THEME["muted"],
                            background=THEME["panel"],
                            font=(FONT, 9))
    setup_label.pack(side="right")
    # Banner actions (mockup): locate cycles Fail rows and zooms
    # to the worst instance; measure again re-runs with the
    # current settings (or returns to settings when it cannot);
    # export is one menu (populated where the export functions
    # are defined, below). Callbacks resolve at click time.
    locate_fail_btn = ttk.Button(
        banner, text=t('gui_app.locate_fail'),
        command=lambda: locate_fail())
    locate_fail_btn.pack(side="left", padx=(24, 0))
    remeasure_btn = ttk.Button(
        banner, text=t('gui_app.remeasure'),
        command=lambda: remeasure())
    remeasure_btn.pack(side="left", padx=(8, 0))
    export_menu_btn = ttk.Menubutton(
        banner, text=t('gui_app.export_menu'))
    export_menu_btn.pack(side="left", padx=(8, 0))
    export_menu = tk.Menu(export_menu_btn, tearoff=0)
    export_menu_btn.config(menu=export_menu)
    spec_row = ttk.Frame(page_results, style="Card.TFrame",
                         padding=(12, 6))
    spec_row.grid(row=1, column=0, sticky="ew", pady=(0, 8))
    ttk.Label(spec_row, text=t('gui_app.spec'), style="Card.TLabel",
              font=(FONT, 11, "bold")).pack(side="left",
                                            padx=(0, 8))
    spec_var_results = tk.StringVar(value=state["spec"].label)
    spec_box_results = ttk.Combobox(
        spec_row, textvariable=spec_var_results,
        state="readonly", width=28)
    spec_box_results.pack(side="left")
    spec_box_results.bind(
        "<<ComboboxSelected>>",
        lambda _e: on_spec_pick(spec_var_results))
    state.setdefault("spec_boxes", []).append(
        (spec_var_results, spec_box_results))
    spec_copy_btn = ttk.Button(
        spec_row, text=t('gui_app.copy_to_custom'),
        command=lambda: create_custom_spec())
    spec_copy_btn.pack(side="left", padx=(8, 0))
    spec_delete_btn = ttk.Button(
        spec_row, text=t('gui_app.delete_custom'), command=delete_custom_spec)
    spec_delete_btn.pack(side="left", padx=(8, 0))
    state.setdefault("spec_delete_btns", []).append(
        spec_delete_btn)
    spec_restore_btn = ttk.Button(
        spec_row, text=t('gui_app.restore_original'),
        command=restore_original_spec)
    spec_restore_btn.pack(side="left", padx=(8, 0))
    # edit_limits_var was created in step 2's advanced fold
    # (v37.11); both pages share the one switch.
    spec_edit_check = ttk.Checkbutton(
        spec_row, text=t('gui_app.edit_limits'), variable=edit_limits_var,
        command=lambda: set_edit_limits(edit_limits_var.get()))
    spec_edit_check.pack(side="left", padx=(16, 0))
    # v37.2: SMBus mode disables the whole custom-spec row
    # (original-only, read-only) -- refresh_spec_widgets.
    state.setdefault("spec_buttons", []).extend(
        [spec_copy_btn, spec_delete_btn, spec_restore_btn,
         spec_edit_check])
    spec_status_label = ttk.Label(
        spec_row, text="", style="Card.TLabel",
        foreground=THEME["amber"], wraplength=640,
        justify="left")
    spec_status_label.pack(side="left", padx=(16, 0))
    state["spec_status_label"] = spec_status_label
    right = ttk.Frame(page_results)
    right.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
    right.columnconfigure(0, weight=5)
    right.columnconfigure(1, weight=7)
    right.rowconfigure(0, weight=1)
    wave_card = ttk.LabelFrame(
        right, text=t('gui_app.waveform_preview'), padding=8)
    wave_card.grid(row=0, column=1, sticky="nsew")
    zoom_row = ttk.Frame(wave_card)
    zoom_row.pack(fill="x")
    ttk.Button(zoom_row, text=t('gui_app.back_to_settings'),
               command=lambda: show_page("settings")
               ).pack(side="left")
    nav_row = ttk.Frame(wave_card, style="Card.TFrame",
                        padding=(12, 6))
    # packed after the canvas (below) via pack order anchor
    ttk.Label(nav_row, text=t('gui_app.instance_navigation'), style="Card.TLabel",
              font=(FONT, 11, "bold")).pack(side="left",
                                            padx=(0, 12))
    inst_label = ttk.Label(nav_row, text="—",
                           style="Card.TLabel", font=(MONO, 10))
    elec_card = ttk.LabelFrame(right, text=t('gui_app.electrical_measurement_results'),
                               padding=8)
    elec_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
    decode_card = ttk.LabelFrame(page_results,
                                 text="Bus Decode Results",
                                 padding=8)
    decode_card.grid(row=3, column=0, sticky="nsew")
    # 全部 / 只看 Fail filter (presentation only).
    filter_row = ttk.Frame(elec_card)
    filter_row.pack(fill="x", pady=(0, 4))
    fail_filter_var = tk.StringVar(value="all")
    ttk.Radiobutton(
        filter_row, text=t('gui_app.filter_all'),
        value="all", variable=fail_filter_var,
        command=lambda: set_fail_filter(False)).pack(side="left")
    ttk.Radiobutton(
        filter_row, text=t('gui_app.filter_fail_only'),
        value="fail", variable=fail_filter_var,
        command=lambda: set_fail_filter(True)).pack(
            side="left", padx=(8, 0))
    detail_label = ttk.Label(elec_card, text="", justify="left",
                             style="Muted.TLabel", wraplength=560)
    detail_label.pack(side="bottom", anchor="w", fill="x",
                      pady=(6, 0))
    sq_note_label = ttk.Label(
        elec_card, text=t('gui_app.sq_note'), justify="left",
        style="Muted.TLabel", wraplength=560)
    sq_note_label.pack(side="bottom", anchor="w", fill="x",
                       pady=(6, 0))
    tree_frame = ttk.Frame(elec_card)
    tree_frame.pack(fill="both", expand=True)

    def current_inst():
        row = state["selected"]
        if row and row["instances"]:
            return row["instances"][
                state["instance_idx"] % len(row["instances"])]
        return None

    def full_span():
        t_all = state["result"]["t"]
        return float(t_all[0]) * 1e6, float(t_all[-1]) * 1e6

    def apply_view(center_us, us_per_div):
        """Horizontal-scale view: centre + us/div, clamped to the
        capture; slider/label stay in sync. Callers choose the
        centre explicitly (instance zoom, scale step around the
        current centre, decode-hit jump), so the instance nav
        must NOT re-centre on the selected instance here — that
        would undo a decode jump / drag-pan (same reason pan_move
        redraws directly)."""
        if not state["result"]:
            return
        steps = gui_model.scale_steps_us_per_div()
        us_per_div = min(steps, key=lambda s: abs(s - us_per_div))
        full_lo, full_hi = full_span()
        state["view"] = gui_model.view_window(
            center_us, us_per_div, full_lo, full_hi)
        state["us_per_div"] = us_per_div
        scale_var.set(steps.index(us_per_div))
        scale_label.config(
            text=gui_model.scale_label(us_per_div))
        update_instance_nav(follow_instance=False)

    def view_center():
        if state["view"]:
            return sum(state["view"]) / 2.0
        inst = current_inst()
        if inst:
            return inst["t_us"]
        lo, hi = full_span()
        return (lo + hi) / 2.0

    def set_zoom(on):
        """Instance zoom: jump to the selected instance (window
        logic shared with HTML zoom figures); 全視窗/重設 clears
        back to the full capture. Horizontal scale then fine-
        tunes the window width around the same centre."""
        state["zoom"] = on
        inst = current_inst()
        row = state["selected"]
        if on and inst is not None and row and state["result"]:
            full_lo, full_hi = full_span()
            lo, hi = gui_model.zoom_window(
                row["item"], inst, full_lo, full_hi,
                registry=_result_order_registry(
                    state["result_protocol"],
                    state["result_smbus_vih"])[1])
            apply_view((lo + hi) / 2.0,
                       gui_model.fit_us_per_div(hi - lo))
        else:
            state["view"] = None
            state["us_per_div"] = None
            if state["result"]:
                full_lo, full_hi = full_span()
                fit = gui_model.fit_us_per_div(full_hi - full_lo)
                steps = gui_model.scale_steps_us_per_div()
                scale_var.set(steps.index(fit))
                scale_label.config(
                    text=gui_model.scale_label(fit))
            update_instance_nav()

    def step_scale(delta):
        steps = gui_model.scale_steps_us_per_div()
        if state["us_per_div"] is None:
            full_lo, full_hi = full_span()
            cur = gui_model.fit_us_per_div(full_hi - full_lo)
        else:
            cur = state["us_per_div"]
        idx = min(max(steps.index(cur) + delta, 0), len(steps) - 1)
        state["zoom"] = True
        apply_view(view_center(), steps[idx])

    ttk.Button(zoom_row, text=t('gui_app.zoom_in'),
               command=lambda: set_zoom(True)).pack(side="right")
    ttk.Button(zoom_row, text=t('gui_app.full_window'),
               command=lambda: set_zoom(False)).pack(
        side="right", padx=(0, 8))
    # Horizontal scale (Maintainer 2026-12-14: 比照網頁版右上
    # 「水平刻度 - 滑桿 + 2 µs/div 重設」).
    scale_steps = gui_model.scale_steps_us_per_div()
    scale_var = tk.IntVar(value=0)
    ttk.Button(zoom_row, text=t('gui_app.reset'),
               command=lambda: set_zoom(False)).pack(
        side="right", padx=(8, 0))
    scale_label = ttk.Label(zoom_row, text="—", width=10,
                            anchor="center")
    scale_label.pack(side="right")
    ttk.Button(zoom_row, text="+", width=3,
               command=lambda: step_scale(-1)).pack(side="right")
    scale_slider = ttk.Scale(
        zoom_row, from_=len(scale_steps) - 1, to=0,
        variable=scale_var, length=140,
        command=lambda _v: step_scale_to(int(round(
            float(scale_var.get())))))
    scale_slider.pack(side="right", padx=(4, 4))
    ttk.Button(zoom_row, text="−", width=3,
               command=lambda: step_scale(1)).pack(side="right")
    ttk.Label(zoom_row, text=t('gui_app.horizontal_scale')).pack(
        side="right", padx=(0, 6))

    def step_scale_to(idx):
        if not state["result"]:
            return
        steps = gui_model.scale_steps_us_per_div()
        idx = min(max(idx, 0), len(steps) - 1)
        if steps[idx] == state["us_per_div"]:
            return
        state["zoom"] = True
        apply_view(view_center(), steps[idx])

    # Draggable splitter (Maintainer 2026-12-14 17:40): waveform
    # preview vs results table share the right column; drag the
    # sash down/up to resize the preview.
    wave_pane = ttk.Frame(wave_card)
    wave_pane.pack(fill="both", expand=True, pady=(4, 8))
    canvas = tk.Canvas(wave_pane, height=168,
                       bg=THEME["wave_bg"],
                       highlightthickness=1,
                       highlightbackground=THEME["line"],
                       cursor="fleur")
    nav_row.pack(fill="x")
    # Decode 搜尋 drawer (proposal A, Maintainer 2026-12-16): directly
    # under the waveform preview, default COLLAPSED so the 30/70
    # one-page layout and Figure 38 order are unchanged; expanding
    # takes height from the preview pane only (drag the splitter
    # for more). Search is the existing backend decode_table.search
    # (D-5, AND over tokens, empty query = all rows), live on each
    # keystroke; clicking a hit jumps the preview to that packet.
    decode_drawer = ttk.Frame(decode_card, style="Flat.TFrame")
    decode_drawer.pack(fill="both", expand=True)
    canvas.pack(fill="both", expand=True)
    decode_bar = ttk.Frame(decode_drawer, style="Flat.TFrame")
    decode_bar.pack(fill="x")
    decode_toggle_btn = ttk.Button(decode_bar, text=t('gui_app.v_collapse'))
    decode_toggle_btn.pack(side="left")
    decode_count_label = ttk.Label(decode_bar, text="",
                                   style="Card.TLabel",
                                   foreground=THEME["accent"])
    decode_count_label.pack(side="left", padx=(8, 0))
    decode_body = ttk.Frame(decode_drawer, style="Flat.TFrame")
    # body packed only while expanded (set_decode_drawer)
    decode_search_row = ttk.Frame(decode_body,
                                  style="Flat.TFrame")
    decode_search_row.pack(fill="x", pady=(4, 4))
    ttk.Label(decode_search_row, text=t('gui_app.search'),
              style="Muted.TLabel").pack(side="left")
    decode_search_var = tk.StringVar()
    decode_search_entry = ttk.Entry(
        decode_search_row, textvariable=decode_search_var, width=18)
    decode_search_entry.pack(side="left")
    ttk.Button(decode_search_row, text=t('gui_app.clear'),
               command=lambda: decode_search_var.set("")
               ).pack(side="left", padx=(6, 0))
    ttk.Label(decode_search_row, style="Muted.TLabel",
              text=t('gui_app.e_g_50_r_a1_79_click')
              ).pack(side="left", padx=(10, 0))
    # v37.14 global radix switch (Maintainer ruling): one switch
    # for Address/Command/Data/PEC, ASCII adds a Data
    # segment; not persisted, every launch starts Hex.
    import decode_radix as _decode_radix
    ttk.Label(decode_search_row, text=t('gui_app.decode_radix'),
              style="Muted.TLabel").pack(side="left", padx=(14, 4))
    decode_radix_var = tk.StringVar(value="Hex")
    decode_radix_box = ttk.Combobox(
        decode_search_row, textvariable=decode_radix_var,
        values=[_decode_radix.RADIX_LABELS[r]
                for r in _decode_radix.RADIXES],
        state="readonly", width=9)
    decode_radix_box.pack(side="left")
    decode_radix_note = ttk.Label(
        decode_search_row, style="Muted.TLabel",
        text=t('gui_app.decode_radix_note') % "Hex")
    decode_radix_note.pack(side="left", padx=(8, 0))

    def on_decode_radix(_event=None):
        label = decode_radix_var.get()
        state["decode_radix"] = next(
            (r for r in _decode_radix.RADIXES
             if _decode_radix.RADIX_LABELS[r] == label), "hex")
        decode_radix_note.config(
            text=t('gui_app.decode_radix_note') % label)
        refresh_decode_drawer()

    decode_radix_box.bind("<<ComboboxSelected>>",
                          on_decode_radix)
    decode_chips_row = ttk.Frame(decode_body,
                                 style="Flat.TFrame")
    decode_chips_row.pack(fill="x", pady=(0, 4))
    decode_list_frame = ttk.Frame(decode_body,
                                  style="Flat.TFrame")
    decode_list_frame.pack(fill="both", expand=True)
    # v37.8 canvas color-code table (Maintainer: every row field
    # segment backgrounds). Legacy Treeview kept behind the
    # decode_tree_legacy settings flag for one release; both
    # consume the same display rows (shared view-model), only
    # the view layer switches. Flag on = no segment
    # backgrounds (presentation downgrade). Removal: after
    # one release with the canvas table accepted live.
    import decode_canvas as _decode_canvas_mod
    decode_canvas = _decode_canvas_mod.DecodeCanvasTable(
        decode_list_frame,
        on_select=lambda row: jump_to_decode_row(row),
        font_family=MONO)
    # v37.12: decode sits below the main row; cap its requested
    # height so the measurement table keeps its rows at 1920.
    decode_canvas.canvas.config(height=170)
    state["decode_canvas_path"] = str(decode_canvas)
    decode_canvas.set_theme(current_theme_name(), {
        "bg": THEME["panel"], "panel2": THEME["panel2"],
        "line": THEME["line"], "text": THEME["text"],
        "muted": THEME["muted"], "accent": THEME["accent"]})
    decode_columns = [c for c, _h in gui_model.DECODE_DRAWER_COLUMNS]
    decode_tree = ttk.Treeview(decode_list_frame,
                               columns=decode_columns,
                               show="headings", height=9)
    decode_widths = {"index": 48, "time": 130, "address": 170,
                     "data": 380, "ack": 180, "error": 270}
    for col, heading in gui_model.DECODE_DRAWER_COLUMNS:
        decode_tree.heading(col, text=heading)
        decode_tree.column(
            col, width=decode_widths[col],
            stretch=(col == "data"),
            anchor="w" if col in ("address", "data", "ack")
            else "center")
    decode_yscroll = ttk.Scrollbar(decode_list_frame,
                                   orient="vertical",
                                   command=decode_tree.yview)
    decode_xscroll = ttk.Scrollbar(decode_list_frame,
                                   orient="horizontal",
                                   command=decode_tree.xview)
    decode_tree.config(yscrollcommand=decode_yscroll.set,
                       xscrollcommand=decode_xscroll.set)
    if settings.decode_tree_legacy:
        decode_tree.grid(row=0, column=0, sticky="nsew")
        decode_yscroll.grid(row=0, column=1, sticky="ns")
        decode_xscroll.grid(row=1, column=0, sticky="ew")
    else:
        decode_canvas.grid(row=0, column=0, sticky="nsew")
    decode_list_frame.columnconfigure(0, weight=1)
    decode_list_frame.rowconfigure(0, weight=1)
    decode_row_by_iid = {}

    decode_drawer_smbus = [False]
    _err_cycle = {}

    def jump_error_category(cat):
        targets = state.get("decode_error_rows", {}).get(cat) or []
        if not targets:
            return
        pos = _err_cycle.get(cat, -1) + 1
        if pos >= len(targets):
            pos = 0
        _err_cycle[cat] = pos
        row = targets[pos]
        # Centre the row in the canvas table when it is in the
        # current display list; waveform jump always applies.
        for i, d in enumerate(state.get("decode_display") or []):
            if d["source"] is row:
                decode_canvas.select(i, center=True)
                break
        jump_to_decode_row(row)

    def refresh_decode_drawer():
        """Re-run the backend search and refill the hit list.
        All hits are inserted (Tek001: 311 rows — a Treeview
        refill of that size is well under a frame; no paging).
        v37.4: SMBus rows (carrying the semantic "smbus" dict)
        switch the drawer to the Tektronix SMBus columns;
        I2C rows keep the v33 columns."""
        import decode_table
        rows = state["decode_rows"]
        query = decode_search_var.get()
        hits = decode_table.search(rows, query,
                                   radix=state["decode_radix"])
        state["decode_hits"] = hits
        is_smbus_rows = any(r.get("smbus") for r in rows)
        if is_smbus_rows != decode_drawer_smbus[0]:
            decode_drawer_smbus[0] = is_smbus_rows
            cols = (gui_model.SMBUS_DECODE_COLUMNS
                    if is_smbus_rows
                    else gui_model.DECODE_DRAWER_COLUMNS)
            decode_tree.config(
                columns=[c for c, _h in cols])
            widths = {"start": 105, "protocol": 230,
                      "address": 150, "rdwr": 70,
                      "command": 190, "count": 95,
                      "data": 380, "ack": 180, "pec": 60,
                      "unframed": 90, "error": 270,
                      "stop": 105, "index": 48, "time": 110}
            for col, heading in cols:
                decode_tree.heading(col, text=heading)
                decode_tree.column(
                    col, width=widths.get(col, 110),
                    stretch=(col == "data"), anchor="w")
        cols = (gui_model.SMBUS_DECODE_COLUMNS
                if is_smbus_rows
                else gui_model.DECODE_DRAWER_COLUMNS)
        widths = {"start": 105, "protocol": 230,
                  "address": 150, "rdwr": 70,
                  "command": 190, "count": 95,
                  "data": 380, "ack": 180, "pec": 60,
                  "unframed": 90, "error": 270,
                  "stop": 105, "index": 48, "time": 110}
        # v37.14: Binary bytes are 8 chars; widen the numeric
        # columns and let the canvas/tree horizontal scroll
        # carry the rest instead of squeezing other columns.
        _radix = state["decode_radix"]
        if _radix == "bin":
            widths.update({"address": 240, "command": 270,
                           "data": 780, "pec": 115})
        elif _radix == "ascii":
            widths.update({"data": 560})
        elif _radix in ("dec", "oct"):
            widths.update({"address": 180, "data": 460,
                           "pec": 80})
        # Headings state the radix; Byte Count is Decimal in
        # every mode, Ack/Error/time never convert.
        _suffix = {"hex": "(h)", "dec": "(dec)",
                   "bin": "(bin)", "oct": "(oct)",
                   "ascii": "(h)"}[_radix]
        cols = tuple(
            (c, ("Byte Count (dec)" if c == "count" else
                 h.replace("(h)", _suffix).replace(
                     "(h)", _suffix)
                 if c in ("address", "command", "pec")
                 else ("Data_LSB_MSB (h+ASCII)"
                       if _radix == "ascii" and
                       h.startswith("Data_LSB")
                       else "Data (h+ASCII)"
                       if _radix == "ascii" and c == "data"
                       else h.replace("(h)", _suffix)
                       if c == "data" else h)))
            for c, h in cols)
        decode_canvas.set_columns(cols, widths)
        for col, heading in cols:
            decode_tree.heading(col, text=heading)
            decode_tree.column(
                col, width=widths.get(col, 110),
                stretch=(col == "data"), anchor="w")
        import decode_colors
        col_ids = [c for c, _h in cols]
        display = []
        for hit in hits:
            cells = (gui_model.format_smbus_decode_row(
                        hit, include_rw=settings.include_rw_bit,
                        radix=state["decode_radix"])
                     if hit.get("smbus")
                     else gui_model.format_decode_row(
                        hit, include_rw=settings.include_rw_bit,
                        radix=state["decode_radix"]))
            display.append({
                "cells": decode_colors.segment_cells(
                    cells, col_ids),
                "source": hit})
        state["decode_display"] = display
        decode_canvas.set_rows(display)
        if settings.decode_tree_legacy:
            decode_tree.delete(*decode_tree.get_children())
            decode_row_by_iid.clear()
            for hit in hits:
                cells = (gui_model.format_smbus_decode_row(
                        hit, include_rw=settings.include_rw_bit,
                        radix=state["decode_radix"])
                         if hit.get("smbus")
                         else gui_model.format_decode_row(
                        hit, include_rw=settings.include_rw_bit,
                        radix=state["decode_radix"]))
                iid = decode_tree.insert(
                    "", "end", values=cells,
                    tags=("nack",)
                    if gui_model.decode_row_is_error(hit) else ())
                decode_row_by_iid[iid] = hit
        # Error summary chips (v37.8 bonus): full-table counts,
        # never narrowed by search; click cycles through rows
        # of that category (jump + centre). No electrical
        # verdict is affected.
        for _w in decode_chips_row.winfo_children():
            _w.destroy()
        err_rows = {}
        for r in rows:
            cells = (gui_model.format_smbus_decode_row(
                    r, include_rw=settings.include_rw_bit,
                    radix=state["decode_radix"])
                     if r.get("smbus")
                     else gui_model.format_decode_row(
                    r, include_rw=settings.include_rw_bit,
                    radix=state["decode_radix"]))
            err_text = cells[-2] if r.get("smbus") else cells[-1]
            for cat in decode_colors.error_category(err_text):
                err_rows.setdefault(cat, []).append(r)
        state["decode_error_rows"] = err_rows
        if not err_rows:
            ttk.Label(decode_chips_row, style="Muted.TLabel",
                      text=t('gui_app.decode_no_errors')
                      % len(rows)).pack(side="left")
        else:
            _labels = {"pec_error": "PEC Error",
                       "missing_pec": "Missing PEC",
                       "framing": "Framing Error",
                       "unexpected_nack": "Unexpected NACK",
                       "stop": "STOP Error", "other": "Other"}
            for cat in decode_colors.ERROR_CATEGORIES:
                if cat not in err_rows:
                    continue
                ttk.Button(
                    decode_chips_row,
                    text="⚠ %s %d" % (_labels[cat],
                                       len(err_rows[cat])),
                    command=lambda c=cat: jump_error_category(c)
                ).pack(side="left", padx=(0, 6))
        decode_count_label.config(
            text=gui_model.decode_count_text(
                len(hits), len(rows), query))

    def set_decode_drawer(expanded):
        state["decode_expanded"] = bool(expanded)
        if expanded:
            decode_body.pack(fill="both", expand=True)
            decode_toggle_btn.config(text=t('gui_app.v_collapse'))
        else:
            decode_body.pack_forget()
            decode_toggle_btn.config(text=t('gui_app.expand_decode'))

    decode_toggle_btn.config(
        command=lambda: set_decode_drawer(
            not state["decode_expanded"]))
    # Live search: every keystroke re-queries (311 rows max in
    # the golden captures; backend search is a plain scan).
    decode_search_var.trace_add(
        "write", lambda *_a: refresh_decode_drawer())

    def jump_to_decode_row(row):
        """Hit click -> preview centred on the packet start via
        the existing apply_view/horizontal-scale mechanism;
        drag-pan and scale keep working afterwards."""
        if not state["result"] or row is None:
            return
        full_lo, full_hi = full_span()
        jump = gui_model.decode_jump_window(row, full_lo, full_hi)
        state["zoom"] = True
        state["decode_selected"] = row
        apply_view(jump["center_us"], jump["us_per_div"])

    def on_decode_select(_event=None):
        selection = decode_tree.selection()
        if selection and selection[0] in decode_row_by_iid:
            jump_to_decode_row(decode_row_by_iid[selection[0]])

    decode_tree.tag_configure("nack",
                              foreground=THEME["fail"])
    decode_tree.bind("<<TreeviewSelect>>", on_decode_select)
    # Double-click re-jumps even when the row is already selected
    # (selection event alone would not fire again after a pan).
    decode_tree.bind("<Double-1>", on_decode_select)
    # v37.12 columns (mockup): item / measured value (with unit)
    # / combined limit / margin % / verdict. Min/Max editing
    # stays on the limit cell (left half = Min, right = Max).
    columns = ("item", "value", "limit", "margin_pct", "pass")
    headings = {"item": t('gui_app.item'),
                "value": t('gui_app.measured_value'),
                "limit": t('gui_app.limit'),
                "margin_pct": t('gui_app.margin_pct'),
                "pass": t('gui_app.verdict')}
    tree = ttk.Treeview(tree_frame, columns=columns,
                        show="tree headings", height=17)
    tree.column("#0", width=28, stretch=False)
    widths = {"item": 170, "value": 110, "limit": 300,
              "margin_pct": 75, "pass": 115}
    for col in columns:
        tree.heading(col, text=headings[col])
        tree.column(col, width=widths[col],
                    stretch=False,
                    anchor="w" if col in ("item", "limit")
                    else "center")
    tree.tag_configure("fail", foreground=THEME["fail"],
                       background=THEME["fail_bg"])
    tree.tag_configure("pass", foreground=THEME["text"])
    # Modified-limit rows (v28): amber, ＊ on the edited cell.
    tree.tag_configure("modified", foreground=THEME["amber"])
    tree.tag_configure("indet", foreground=THEME["amber"],
                       background=THEME["banner_indet_bg"])
    # Non-required group/rows (v37.12): muted, never fail-red.
    tree.tag_configure("sq", foreground=THEME["muted"])
    tree_yscroll = ttk.Scrollbar(tree_frame, orient="vertical",
                                 command=tree.yview)
    tree_xscroll = ttk.Scrollbar(tree_frame, orient="horizontal",
                                 command=tree.xview)
    tree.config(yscrollcommand=tree_yscroll.set,
                xscrollcommand=tree_xscroll.set)
    tree.grid(row=0, column=0, sticky="nsew")
    tree_yscroll.grid(row=0, column=1, sticky="ns")
    tree_xscroll.grid(row=1, column=0, sticky="ew")
    tree_frame.columnconfigure(0, weight=1)
    tree_frame.rowconfigure(0, weight=1)

    def draw_preview(inst=None):
        _t0 = time.perf_counter()
        try:
            return _draw_preview_impl(inst)
        finally:
            state["last_preview_s"] = (
                time.perf_counter() - _t0)

    def _draw_preview_impl(inst=None):
        """Waveform preview, top to bottom (Maintainer 2026-12-15):
        SDA trace, SCL trace (UM10204 Figure 38 order), then the
        protocol-decode band at the BOTTOM (START/Sr/STOP flags,
        address+data byte boxes, ACK/NACK — density tiered in
        gui_model.decode_marks), with
        VIL/VIH lines, and the selected instance's Figure 38
        anchors marked ON the threshold crossing (dot + label,
        e.g. "SCL ↑ 0.3×VDD", Maintainer 2026-12-14). View window from
        instance zoom / horizontal scale; everything maps through
        x_of/y_of so anchors stay aligned at any scale."""
        canvas.delete("all")
        result = state["result"]
        if not result:
            return
        w = max(canvas.winfo_width(), 600)
        # Actual height (drawer expanded shrinks the canvas to
        # ~210 px at 1440x900; drawing at a forced 220 would clip
        # the decode band). Lanes compress, order unchanged.
        h = max(canvas.winfo_height(), 160)
        full_lo, full_hi = full_span()
        view_lo, view_hi = state["view"] or (full_lo, full_hi)
        row = state["selected"]
        preview = gui_model.decimate_preview(
            result["t"], result["scl"], result["sda"],
            max_points=w, t_lo_us=view_lo, t_hi_us=view_hi)
        if not preview:
            return
        vdd = settings.vdd if settings.vdd > 0 else 5.0
        is_smbus = result_is_smbus()
        vil_v, vih_v = ((0.8, 2.1 if state["result_smbus_vih"]
                         == "legacy" else 1.35) if is_smbus
                        else (0.3 * vdd, 0.7 * vdd))
        _order, _registry = _result_order_registry(
            state["result_protocol"], state["result_smbus_vih"])
        # Per-lane data-driven voltage scale (v31, Maintainer
        # 2026-12-23): the old fixed 0..vdd*1.15 mapping ran an
        # MSO24 SDA trace at -0.45..5.7 V over screen. Limits
        # come from the full capture (cached per result, so
        # pan/zoom redraws neither rescan nor rescale).
        if state.get("vlims_for") is not result or \
                state.get("vlims_vdd") != (vdd, vil_v, vih_v):
            state["vlims"] = gui_model.preview_voltage_limits(
                result["scl"], result["sda"], vdd,
                thresholds=(vil_v, vih_v))
            state["vlims_for"] = result
            state["vlims_vdd"] = (vdd, vil_v, vih_v)
        vlims = state["vlims"]
        band_h = 34                     # decode band (bottom)
        plot_top = 4
        band_top = h - 22 - band_h      # decode band below lanes
        lane_h = max((band_top - plot_top) / 2.0, 40)
        tops = {line: plot_top + i * lane_h
                for i, line in enumerate(gui_model.LANE_ORDER)}

        def x_of(t_us):
            return 46 + (w - 102) * (t_us - view_lo) / max(
                view_hi - view_lo, 1e-9)

        def y_of(v, line):
            lo, hi = vlims[line]
            return tops[line] + (lane_h - 14) * (
                1 - (v - lo) / max(hi - lo, 1e-9))

        # Graticule: 10 horizontal divisions.
        for i in range(gui_model.H_DIVS + 1):
            x = 46 + (w - 102) * i / gui_model.H_DIVS
            canvas.create_line(x, plot_top, x, band_top,
                               fill=THEME["grid"])
        # Measured interval shading behind the traces.
        anchors = (gui_model.anchor_points(
                       row["item"], inst, registry=_registry,
                       thresholds_v=((vil_v, vih_v)
                                     if is_smbus else None))
                   if inst is not None and row else [])
        anchor_ts = [a["t_us"] for a in anchors
                     if view_lo <= a["t_us"] <= view_hi]
        if len(anchor_ts) == 2 and anchor_ts[1] > anchor_ts[0]:
            canvas.create_rectangle(
                x_of(anchor_ts[0]), plot_top, x_of(anchor_ts[1]),
                band_top, fill=THEME["decode_band"], outline="")
        # Decode band at the bottom, below SDA/SCL (Maintainer
        # 2026-12-15 14:51).
        canvas.create_text(8, band_top + band_h / 2, text=t('gui_app.decode'),
                           anchor="w",
                           fill=THEME["muted"], font=(FONT, 9))
        marks = gui_model.decode_marks(
            result["detail"], view_lo, view_hi, w - 102,
            include_rw=settings.include_rw_bit)
        # v37.8: band segment backgrounds from the shared
        # decode_colors palette (same as table + HTML).
        import decode_colors as _dc
        _pal = _dc.PALETTE[current_theme_name()]
        for m in marks:
            x = x_of(m["t_us"])
            if m["kind"] in ("addr", "data"):
                x1 = x_of(m["t_end_us"])
                _bg, _fg = _pal[_dc.BAND_FIELD[m["kind"]]]
                canvas.create_rectangle(
                    x, band_top + 6, max(x1, x + 2),
                    band_top + band_h - 6,
                    fill=_bg, outline=THEME["line"])
                if m.get("show_label"):
                    canvas.create_text(
                        (x + x1) / 2, band_top + band_h / 2,
                        text=m["label"],
                        font=("", 9, "bold"
                              if m["kind"] == "addr" else "normal"),
                        fill=_fg)
            elif m["kind"] in ("start", "sr", "stop"):
                color = _pal["state"][0]
                canvas.create_line(x, plot_top, x,
                                   band_top + band_h,
                                   fill=color, dash=(2, 4))
                canvas.create_polygon(
                    x - 5, band_top + 2, x + 5, band_top + 2,
                    x, band_top + 10, fill=color, outline="")
                if m["label"]:
                    canvas.create_text(
                        x, band_top + 12, text=m["label"],
                        anchor="n",
                        fill=color, font=("", 8, "bold"))
            else:  # ack / nack flag under the byte box
                _bg, _fg = _pal[_dc.BAND_FIELD[m["kind"]]]
                canvas.create_rectangle(
                    x - 6, band_top + band_h - 14, x + 6,
                    band_top + band_h - 1, fill=_bg, outline="")
                canvas.create_text(
                    x, band_top + band_h - 2, text=m["label"],
                    anchor="s", fill=_fg, font=("", 8, "bold"))
        # Traces + threshold lines.
        # Figure 38 order: SDA lane above SCL (gui_model.LANE_ORDER).
        lane_spec = {"SDA": (3, 4, THEME["sda"]),
                     "SCL": (1, 2, THEME["scl"])}
        lane_names = ({"SDA": "SMBDAT", "SCL": "SMBCLK"}
                      if is_smbus else {})
        for line in gui_model.LANE_ORDER:
            lo_i, hi_i, color = lane_spec[line]
            top = tops[line]
            canvas.create_text(
                8, top + lane_h / 2,
                text=lane_names.get(line, line),
                anchor="w", fill=color, font=(FONT, 9, "bold"))
            for level, label in ((vih_v, "VIH"), (vil_v, "VIL")):
                y = y_of(level, line)
                canvas.create_line(46, y, w - 56, y, fill=THEME["line"],
                                   dash=(3, 3))
                # v37.9: label on a panel chip so traces /
                # anchor annotations never overprint it.
                canvas.create_rectangle(
                    w - 54, y - 7, w - 24, y + 7,
                    fill=THEME["panel"], outline="")
                canvas.create_text(w - 52, y, text=label,
                                   anchor="w", fill=THEME["muted"],
                                   font=("", 8))
            pts = []
            for bucket in preview:
                x = x_of(bucket[0])
                pts += [x, y_of(bucket[hi_i], line)]
                if bucket[lo_i] != bucket[hi_i]:
                    pts += [x, y_of(bucket[lo_i], line)]
            if len(pts) >= 4:
                canvas.create_line(*pts, fill=color, width=2)
        # Anchors ON the VIH/VIL crossing: dot + label.
        if inst is not None and anchors:
            import numpy as np
            t_arr = result["t"]
            for _ai, a in enumerate(anchors):
                # v37.9: stagger anchor labels vertically so
                # close pairs (tr/tf 0.3/0.7) never overprint.
                _dy = -11 if _ai % 2 == 0 else 11
                if not view_lo <= a["t_us"] <= view_hi:
                    continue
                frac = a["frac"]
                if a.get("volts") is not None:
                    y = y_of(a["volts"], a["line"])
                    x = x_of(a["t_us"])
                    canvas.create_line(x, plot_top, x, band_top,
                                       fill=THEME["amber"],
                                       dash=(2, 2))
                    canvas.create_oval(x - 4, y - 4, x + 4, y + 4,
                                       fill=THEME["amber"],
                                       outline=THEME["bg"])
                    anchor_side = "w" if x < w - 190 else "e"
                    canvas.create_text(
                        x + (8 if anchor_side == "w" else -8),
                        y + _dy,
                        text=a["label"], anchor=anchor_side,
                        fill=THEME["amber"],
                        font=(FONT, 9, "bold"))
                    continue
                if frac is None:
                    # tVD SDA-valid: falling @0.3 or rising @0.7 —
                    # sample SDA at the anchor and snap.
                    idx = int(np.searchsorted(
                        t_arr, a["t_us"] * 1e-6))
                    idx = min(max(idx, 0), len(t_arr) - 1)
                    frac = gui_model.snap_threshold(
                        float(result["sda"][idx]), vdd)
                    a = dict(a, frac=frac,
                             label="%s %.1f×VDD" % (a["line"], frac))
                x = x_of(a["t_us"])
                y = y_of(frac * vdd, a["line"])
                canvas.create_line(x, plot_top, x, band_top,
                                   fill=THEME["amber"], dash=(2, 2))
                canvas.create_oval(x - 4, y - 4, x + 4, y + 4,
                                   fill=THEME["amber"], outline=THEME["bg"])
                # Label beside the dot, kept inside the plot.
                anchor_side = "w" if x < w - 190 else "e"
                canvas.create_text(
                    x + (8 if anchor_side == "w" else -8), y + _dy,
                    text=a["label"], anchor=anchor_side,
                    fill=THEME["amber"], font=(FONT, 9, "bold"))
            if len(anchor_ts) == 2 and row:
                xm = (x_of(anchor_ts[0]) + x_of(anchor_ts[1])) / 2
                canvas.create_line(x_of(anchor_ts[0]), plot_top + 4,
                                   x_of(anchor_ts[1]), plot_top + 4,
                                   fill=THEME["amber"], arrow="both")
                _mtxt = "%s = %s %s" % (
                    row["label"],
                    gui_model._fmt(inst["value"], row["unit"]),
                    gui_model.display_unit(row["unit"]))
                _mw = 7 * len(_mtxt)
                canvas.create_rectangle(
                    xm - _mw / 2 - 4, plot_top + 6,
                    xm + _mw / 2 + 4, plot_top + 24,
                    fill=THEME["panel"], outline="")
                canvas.create_text(
                    xm, plot_top + 8, anchor="n", fill=THEME["amber"],
                    font=("", 10, "bold"), text=_mtxt)
        canvas.create_text(
            w - 20, h - 12, anchor="e",
            fill=THEME["muted"], font=(MONO, 9),
            text="%.3f – %.3f µs%s" % (
                view_lo, view_hi,
                t('gui_app.zoomed') if state["view"] else ""))

    # Drag-pan (Maintainer 2026-12-14 17:40): press-drag on the
    # waveform shifts the view window; anchors/decode/thresholds
    # redraw through draw_preview so everything stays aligned.
    pan_drag = {"x": None}

    def pan_start(event):
        pan_drag["x"] = event.x

    def pan_move(event):
        if pan_drag["x"] is None or not state["result"] \
                or state["view"] is None:
            return
        dx = event.x - pan_drag["x"]
        if dx == 0:
            return
        pan_drag["x"] = event.x
        full_lo, full_hi = full_span()
        plot_w = max(canvas.winfo_width() - 102, 1)
        state["view"] = gui_model.pan_view(
            state["view"], dx, plot_w, full_lo, full_hi)
        # Direct redraw: update_instance_nav would re-centre on
        # the selected instance and undo the pan.
        draw_preview(inst=current_inst())

    def pan_end(_event):
        pan_drag["x"] = None

    canvas.bind("<ButtonPress-1>", pan_start)
    canvas.bind("<B1-Motion>", pan_move)
    canvas.bind("<ButtonRelease-1>", pan_end)
    # Splitter/window resize: redraw at the new canvas size
    # (debounced via after_idle flag).
    resize_pending = {"id": None}

    def on_canvas_resize(_event):
        if resize_pending["id"] is not None:
            return
        def _redraw():
            resize_pending["id"] = None
            if state["result"]:
                draw_preview(inst=current_inst())
        resize_pending["id"] = canvas.after_idle(_redraw)

    canvas.bind("<Configure>", on_canvas_resize)

    def show_row_detail(row):
        if row.get("sq") is not None:
            state["selected"] = row
            state["instance_idx"] = 0
            sq = row["sq"]
            import signal_quality as _sq
            lines = [t('gui_app.sq_detail') % (
                row["label"], _sq.format_value(sq), sq["unit"]),
                {"overshoot": t('gui_app.sq_def_overshoot'),
                 "undershoot": t('gui_app.sq_def_undershoot'),
                 "spike_width": t('gui_app.sq_def_spike')
                 }[sq["kind"]]]
            if sq["kind"] == "spike_width":
                if sq["na_reason"] == "dt_too_coarse":
                    lines.append(t('gui_app.sq_na_dt')
                                 % (sq["dt_ns"] or 0.0))
                elif sq["n"]:
                    lines.append(t('gui_app.sq_spikes_found')
                                 % (sq["n"], sq["t_us"]))
                else:
                    lines.append(t('gui_app.sq_none'))
            elif sq["value"] is None:
                lines.append(t('gui_app.sq_na_level'))
            else:
                lines.append(t('gui_app.sq_peak') % (
                    "%.3f" % sq["peak_v"],
                    "%.3f" % sq["steady_v"], sq["t_us"]))
            detail_label.config(text="\n".join(lines))
            update_instance_nav()
            return
        state["selected"] = row
        state["instance_idx"] = 0
        instances = row["instances"]
        for i, inst in enumerate(instances):
            if inst.get("worst"):
                state["instance_idx"] = i
                break
        lines = [t('gui_app.s_s_measured_value_s_s_s') % (
            row["label"], row["parameter"], row["value"],
            gui_model.display_unit(row["unit"]),
            row["pass_text"],
            t('gui_app.d_instances') % row["n"] if row["n"] is not None
            else "")]
        if row["min_modified"] or row["max_modified"]:
            info = active_spec_info()
            mod = info["modified"].get(row["item"])
            if mod:
                lines.append(t('gui_app.s_custom_spec_s') % (
                    spec_profiles.modified_note(
                        row["item"], mod, row["unit"]),
                    info["name"]))
        formula = None
        if not result_is_smbus():
            formula = spec_profiles.limit_formula(
                spec_profiles.original_registry(), row["item"],
                state["result_mode"] or settings.mode, "min")
        if formula and not row["min_modified"]:
            lines.append(
                t('gui_app.s_min_original_formula_s_s_s')
                % (row["item"], formula, row["min"],
                   gui_model.display_unit(row["unit"])))
        if row["fail_reason"]:
            lines.append(t('gui_app.fail_reason_s') % row["fail_reason"])
        if row.get("verdict_note"):
            lines.append(row["verdict_note"])
        if row["na_prompt"]:
            lines.append(row["na_prompt"])
        detail_label.config(text="\n".join(lines))
        update_instance_nav()

    def update_instance_nav(follow_instance=True):
        row = state["selected"]
        if not row or not row["instances"]:
            inst_label.config(text="—")
            for _b in (prev_btn, next_btn, worst_btn):
                _b.config(state="disabled")
            draw_preview()
            return
        idx = state["instance_idx"] % len(row["instances"])
        state["instance_idx"] = idx
        inst = row["instances"][idx]
        nav_state = ("normal" if len(row["instances"]) > 1
                     else "disabled")
        for _b in (prev_btn, next_btn, worst_btn):
            _b.config(state=nav_state)
        inst_label.config(
            text=t('gui_app.s_instance_d_d_s_s_s') % (
                row["label"], idx + 1, len(row["instances"]),
                " · worst" if inst.get("worst") else "",
                gui_model._fmt(inst["value"], row["unit"]),
                gui_model.display_unit(row["unit"]),
                inst["t_us"]))
        if follow_instance and state["view"] is not None \
                and state["us_per_div"]:
            lo, hi = state["view"]
            if not lo <= inst["t_us"] <= hi:
                full_lo, full_hi = full_span()
                state["view"] = gui_model.view_window(
                    inst["t_us"], state["us_per_div"],
                    full_lo, full_hi)
        draw_preview(inst=inst)

    def step_instance(delta):
        if state["selected"] and state["selected"]["instances"]:
            state["instance_idx"] += delta
            update_instance_nav()

    prev_btn = ttk.Button(nav_row, text=t('gui_app.prev'),
                          command=lambda: step_instance(-1))
    prev_btn.pack(side="left")
    next_btn = ttk.Button(nav_row, text=t('gui_app.next'),
                          command=lambda: step_instance(1))
    next_btn.pack(side="left", padx=(6, 0))
    inst_label.pack(side="left", padx=(16, 0))
    ttk.Label(nav_row, text=t('gui_app.arrow_key_navigation'), style="Muted.TLabel"
              ).pack(side="right", padx=(12, 0))

    def jump_worst():
        row = state["selected"]
        if row:
            show_row_detail(row)  # defaults to worst instance
    worst_btn = ttk.Button(nav_row, text=t('gui_app.go_to_worst'),
                           style="Accent.TButton", width=16,
                           command=jump_worst)
    worst_btn.pack(side="right")

    def locate_fail():
        """Banner 定位到失敗點: cycle Fail / Timeout event /
        Indeterminate rows, select + zoom to each worst
        instance. None -> status line only."""
        fails = [r for r in state.get("rows") or []
                 if r.get("verdict") in (
                     "FAIL", "TIMEOUT_EVENT",
                     "INDETERMINATE")]
        if not fails:
            status_label.config(
                text=t('gui_app.no_fail_to_locate'))
            return
        state["locate_idx"] = (state["locate_idx"] + 1) % len(fails)
        row = fails[state["locate_idx"]]
        for iid, r in row_by_iid.items():
            if r is row:
                tree.selection_set(iid)
                tree.see(iid)
                break
        show_row_detail(row)
        set_zoom(True)

    def remeasure():
        """Banner 重新量測: re-run with current settings when
        possible; otherwise return to the settings page (the
        summary bar names what is missing)."""
        if str(start_btn.cget("state")) == "normal":
            start_measurement()
        else:
            show_page("settings")

    def set_fail_filter(fail_only):
        state["fail_only"] = bool(fail_only)
        if state["result"]:
            render_results()

    def _nav_key(delta):
        focus = root.focus_get()
        if focus is not None and focus.winfo_class() in (
                "TEntry", "Entry", "TCombobox"):
            return
        if page_results.winfo_ismapped():
            step_instance(delta)
    root.bind("<Left>", lambda _e: _nav_key(-1))
    root.bind("<Right>", lambda _e: _nav_key(1))

    row_by_iid = {}

    def on_tree_select(_event=None):
        selection = tree.selection()
        if selection and selection[0] in row_by_iid:
            show_row_detail(row_by_iid[selection[0]])
    tree.bind("<<TreeviewSelect>>", on_tree_select)

    def on_tree_double_click(event):
        """Direct Min/Max editing (v28): double-click a Min/Max
        cell with 編輯限值 on -> inline entry, Enter commits
        (validate + save + instant re-judge), Esc cancels.
        Read-only otherwise (防誤觸): the double-click only
        explains how to enable editing."""
        iid = tree.identify_row(event.y)
        column = tree.identify_column(event.x)
        if not iid or iid not in row_by_iid:
            return
        col_idx = int(column[1:]) - 1 if column.startswith("#") \
            else -1
        if col_idx != 2:  # combined limit column (v37.12)
            return
        row = row_by_iid[iid]
        if row.get("sq") is not None:
            return  # non-required: no limit to edit
        bbox0 = tree.bbox(iid, column)
        if row["min_raw"] is not None and row["max_raw"] is None:
            side = "min"
        elif row["max_raw"] is not None and \
                row["min_raw"] is None:
            side = "max"
        elif bbox0 and event.x > bbox0[0] + bbox0[2] / 2:
            side = "max"
        else:
            side = "min"
        if not state["edit_limits"]:
            status_label.config(
                text=t('gui_app.limits_are_read_only_enable_edit_limits'))
            return
        raw = row["min_raw"] if side == "min" else row["max_raw"]
        # v37.17: wide popup editor -- the inline cell entry was
        # too narrow to read the value being edited (Maintainer
        # screenshot). Full-precision prefill: committing the
        # rounded display unchanged must not mark it modified.
        dialog = tk.Toplevel(root)
        dialog.title(t('gui_app.edit_limit_title') % (
            row["label"], "Min" if side == "min" else "Max"))
        dialog.transient(root)
        dialog.grab_set()
        dialog.minsize(560, 0)
        body = ttk.Frame(dialog, padding=(16, 12))
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="%s  %s" % (
            row["label"], "Min" if side == "min" else "Max"),
            font=(FONT, 13, "bold")).pack(anchor="w")
        ttk.Label(body, style="Muted.TLabel",
                  text=t('gui_app.edit_limit_hint') % (
                      gui_model.display_unit(row["unit"]),
                      gui_model.limit_text(row))).pack(
            anchor="w", pady=(4, 10))
        entry = ttk.Entry(body, font=(FONT, 16), width=40)
        entry.insert(0, "" if raw is None else repr(float(raw)))
        entry.pack(fill="x")
        entry.focus_set()
        entry.select_range(0, "end")
        btn_row = ttk.Frame(body)
        btn_row.pack(fill="x", pady=(12, 0))

        def commit(_event=None):
            text = entry.get()
            dialog.destroy()
            try:
                edit_limit(row["item"], side, text)
            except ValueError as e:
                messagebox.showerror(t('gui_app.limit_not_applied'), i18n.translate_text(str(e)))
                return
            status_label.config(
                text=t('gui_app.s_s_updated_and_re_judged_immediately')
                     % (row["item"],
                        "Min" if side == "min" else "Max",
                        state["spec"].name))

        ttk.Button(btn_row, text=t('gui_app.cancel'),
                   command=dialog.destroy).pack(side="right")
        ttk.Button(btn_row, text=t('gui_app.apply'),
                   style="Accent.TButton",
                   command=commit).pack(side="right", padx=(0, 8))
        entry.bind("<Return>", commit)
        entry.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        # Centre over the results tree.
        dialog.update_idletasks()
        dx = root.winfo_rootx() + max(
            (root.winfo_width() - dialog.winfo_width()) // 2, 0)
        dy = root.winfo_rooty() + max(
            (root.winfo_height() - dialog.winfo_height()) // 3, 0)
        dialog.geometry("+%d+%d" % (dx, dy))
    tree.bind("<Double-1>", on_tree_double_click)

    def ask_export_included():
        """Export item selection (v28): 13 items, all checked by
        default (last selection remembered). Unchecked items
        leave the HTML/CSV report and its overall verdict; the
        results page always shows all 13. Returns the chosen
        item list, or None on cancel."""
        order, _registry = _result_order_registry(
            state["result_protocol"], state["result_smbus_vih"])
        if order is None:
            import i2c_phase1 as p1
            order = p1.item_order()
        previous = state["export_included"]
        chosen = {"value": None}
        dialog = tk.Toplevel(root)
        dialog.title(t('gui_app.export_item_selection'))
        dialog.transient(root)
        dialog.grab_set()
        ttk.Label(dialog, padding=(12, 8),
                  text=t('gui_app.select_items_to_export_all_selected_by')).pack(anchor="w")
        body = ttk.Frame(dialog, padding=(12, 4))
        body.pack(fill="both", expand=True)
        vars_ = {}
        for i, item in enumerate(order):
            var = tk.BooleanVar(
                value=previous is None or item in previous)
            vars_[item] = var
            ttk.Checkbutton(body, text=item, variable=var).grid(
                row=i % 7, column=i // 7, sticky="w",
                padx=(0, 24), pady=2)
        # v37.12 non-required items: unchecked by default (a
        # remembered selection wins), labelled so they are not
        # read as spec verdicts.
        import signal_quality as _sq
        ttk.Label(body, text=t('gui_app.export_sq_hint'),
                  style="Muted.TLabel").grid(
            row=7, column=0, columnspan=2, sticky="w",
            pady=(10, 2))
        _sq_labels = {r["item"]: r["label"] for r in
                      state.get("sq_rows") or []}
        for j, item in enumerate(_sq.ITEMS):
            var = tk.BooleanVar(
                value=bool(previous) and item in previous)
            vars_[item] = var
            ttk.Checkbutton(
                body,
                text=_sq_labels.get(item, item),
                variable=var).grid(
                row=8 + j % 3, column=j // 3, sticky="w",
                padx=(0, 24), pady=2)

        def select_all():
            # Core items only: 全選 must not silently pull the
            # non-required items into a customer report.
            for item in order:
                vars_[item].set(True)

        def confirm():
            picked = [item for item in order if vars_[item].get()]
            if picked:
                picked += [item for item in _sq.ITEMS
                           if vars_[item].get()]
            if not picked:
                messagebox.showerror(
                    t('gui_app.export_item_selection'), t('gui_app.select_at_least_one_item'),
                    parent=dialog)
                return
            chosen["value"] = picked
            dialog.destroy()
        btn_row = ttk.Frame(dialog, padding=(12, 8))
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text=t('gui_app.select_all'),
                   command=select_all).pack(side="left")
        ttk.Button(btn_row, text=t('gui_app.cancel'),
                   command=dialog.destroy).pack(side="right")
        ttk.Button(btn_row, text=t('gui_app.export'), style="Accent.TButton",
                   command=confirm).pack(side="right", padx=(0, 8))
        root.wait_window(dialog)
        if chosen["value"] is not None:
            state["export_included"] = chosen["value"]
        return chosen["value"]

    def export_csv_to(path, included=None):
        """Regenerate the result CSV from the CURRENT (possibly
        re-judged) results -- copying the measure-time file
        would export stale original-spec verdicts after an
        edit/switch. Custom-spec marking rides in Parameter
        (spec_profiles.write_result_csv)."""
        result = state["result"]
        order, _registry = _result_order_registry(
            state["result_protocol"], state["result_smbus_vih"])
        return spec_profiles.write_result_csv(
            path, result["results"], result["items"],
            state["result_mode"], result["name"],
            included=included, spec=active_spec_info(),
            order=order,
            signal_quality=_sq_export_rows(
                result, included, state["result_protocol"],
                state["result_smbus_vih"],
                state["result_vdd"]))

    def export_csv():
        result = state["result"]
        if not result:
            return
        included = ask_export_included()
        if included is None:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV", "*.csv")],
            initialfile=os.path.basename(result["csv"]))
        if path:
            _t0 = time.perf_counter()
            export_csv_to(path, included)
            timing_log.record_event(
                OUT_DIR, "export_csv",
                time.perf_counter() - _t0)

    def export_png():
        # PNG export is NOT affected by the item selection
        # (waveform zooms for every item). The zoom titles carry
        # limits/margin text from the re-judged results, so a
        # custom spec's limits show there; there is no Pass/Fail
        # verdict text in the PNGs to go stale.
        result = state["result"]
        if not result:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".png", filetypes=[("PNG", "*.png")],
            initialfile="%s_waveform.png" % result["name"])
        if not path:
            return
        import cursors
        _t0 = time.perf_counter()
        order, registry = _result_order_registry(
            state["result_protocol"], state["result_smbus_vih"])
        zooms = cursors.worst_zoom_pngs(
            result["t"], result["scl"], result["sda"],
            state["result_vdd"],
            result["results"], result["detail"],
            os.path.dirname(path) or ".",
            os.path.splitext(os.path.basename(path))[0]
            .replace("_waveform", ""),
            order=order, registry=registry)
        timing_log.record_event(
            OUT_DIR, "export_png", time.perf_counter() - _t0)
        messagebox.showinfo(
            t('gui_app.export_complete'), t('gui_app.waveform_images_exported_to_s_d_images')
            % (os.path.dirname(path) or ".", len(zooms)))

    def export_html_to(path, included=None):
        result = state["result"]
        # Report mode/VDD are the measurement's, not whatever
        # the settings page shows now.
        report_settings = MeasurementSettings()
        report_settings.protocol = state["result_protocol"]
        report_settings.smbus_vih = state["result_smbus_vih"]
        if state["result_protocol"] == "smbus":
            report_settings.smbus_speed = state["result_mode"]
        else:
            report_settings.mode = state["result_mode"]
        report_settings.vdd = state["result_vdd"]
        return export_html_report(
            result, report_settings, path, included=included,
            spec=active_spec_info())

    def export_html():
        result = state["result"]
        if not result:
            return
        included = ask_export_included()
        if included is None:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".html",
            filetypes=[("HTML", "*.html")],
            initialfile="%s_report.html" % result["name"])
        if not path:
            return
        _t0 = time.perf_counter()
        try:
            export_html_to(path, included)
        except Exception as e:
            messagebox.showerror(t('gui_app.html_report_export_failed'), i18n.translate_text(str(e)))
            return
        timing_log.record_event(
            OUT_DIR, "export_html", time.perf_counter() - _t0)
        messagebox.showinfo(t('gui_app.export_complete'),
                            t('gui_app.html_report_exported_to_s') % path)

    # v37.12 export menu (mockup 匯出…): HTML / CSV / PNG /
    # Decode CSV in one menu; labels re-set on language switch.
    export_menu.add_command(
        label=t('gui_app.export_html_report'),
        command=export_html)
    export_menu.add_command(label=t('gui_app.export_csv'),
                            command=export_csv)
    export_menu.add_command(
        label=t('gui_app.export_waveform_png'),
        command=export_png)
    export_menu.add_command(
        label="Decode CSV",
        command=lambda: export_decode_csv())

    def export_decode_csv():
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV", "*.csv")],
            initialfile="decode_table.csv")
        if not path:
            return
        import csv as _csv
        _t0 = time.perf_counter()
        with open(path, "w", newline="",
                  encoding="utf-8-sig") as fh:
            writer = _csv.writer(fh)
            writer.writerow([h for _c, h in
                             gui_model.DECODE_DRAWER_COLUMNS])
            for hit in state["decode_hits"]:
                # Decode CSV is always Hex (v37.14): no
                # radix argument, whatever the GUI shows.
                writer.writerow(gui_model.format_decode_row(
                        hit, include_rw=settings.include_rw_bit))
        timing_log.record_event(
            OUT_DIR, "export_decode_csv",
            time.perf_counter() - _t0)
    ttk.Button(decode_search_row, text=t('gui_app.export_csv'),
               command=export_decode_csv).pack(side="right")

    def render_results():
        """(Re)draw banner + electrical table from the current
        result under the active spec. All 13 items always show
        here; the export selection only affects exports.
        Selection is preserved by label across re-judges."""
        result = state["result"]
        if not result:
            return
        selected_label = (state["selected"]["label"]
                          if state.get("selected") else None)
        info = active_spec_info()
        order, registry = _result_order_registry(
            state["result_protocol"], state["result_smbus_vih"])
        rows = gui_model.result_rows(
            result["results"], result["items"],
            state["result_mode"], modified=info["modified"],
            order=order, registry=registry)
        state["rows"] = rows
        # v37.15 five-state overall (smbus_stretch rules):
        # Fail/Timeout event -> FAIL, else Indeterminate ->
        # INDETERMINATE, NA never masks, all NA -> n/a.
        import smbus_stretch as _ss
        vcounts = gui_model.verdict_counts(rows)
        overall = gui_model.overall_verdict(rows)
        n_na = vcounts[_ss.NA]
        if overall == _ss.FAIL:
            verdict, vstyle, vcolor = (
                "FAIL", "BannerFail.TFrame", THEME["fail"])
            state["verdict_color_key"] = "fail"
        elif overall == _ss.INDETERMINATE:
            verdict, vstyle, vcolor = (
                "INDETERMINATE", "BannerIndeterminate.TFrame",
                THEME["amber"])
            state["verdict_color_key"] = "amber"
        elif overall == _ss.PASS and n_na:
            verdict, vstyle, vcolor = (
                t('gui_app.pass_n_a_d_items') % n_na,
                "BannerNa.TFrame", THEME["amber"])
            state["verdict_color_key"] = "amber"
        elif overall == _ss.PASS:
            verdict, vstyle, vcolor = (
                "PASS", "BannerPass.TFrame", THEME["pass"])
            state["verdict_color_key"] = "pass"
        else:
            verdict, vstyle, vcolor = (
                t('html_report.n_a_not_judged'),
                "BannerNa.TFrame", THEME["amber"])
            state["verdict_color_key"] = "amber"
        banner.config(style=vstyle)
        banner_bg = {"BannerFail.TFrame": THEME["banner_fail_bg"],
                     "BannerPass.TFrame": THEME["banner_pass_bg"],
                     "BannerIndeterminate.TFrame":
                         THEME["banner_indet_bg"],
                     "BannerNa.TFrame": THEME["panel"]}[vstyle]
        state["banner_style"] = vstyle
        verdict_label.config(text=verdict, foreground=vcolor,
                             background=banner_bg)
        counts_text = (
            "%d Pass · %d Fail · %d Indeterminate · "
            "%d Timeout event · %d n/a"
            % (vcounts[_ss.PASS], vcounts[_ss.FAIL],
               vcounts[_ss.INDETERMINATE],
               vcounts[_ss.TIMEOUT_EVENT], n_na)
            if vcounts[_ss.INDETERMINATE]
            or vcounts[_ss.TIMEOUT_EVENT]
            else "%d Pass · %d Fail · %d n/a"
            % (vcounts[_ss.PASS], vcounts[_ss.FAIL], n_na))
        if info["is_custom"]:
            # Guardrail: a custom-spec verdict is never shown
            # as if it were the UM10204 verdict.
            counts_text += t('gui_app.custom_spec_s') % info["name"]
            if info["modified"]:
                counts_text += t('gui_app.d_items_modified') % len(
                    info["modified"])
        counts_label.config(text=counts_text,
                            background=banner_bg)
        setup_label.config(background=banner_bg)
        setup_text = " · ".join(gui_model.result_summary_lines(
            result.get("meta"), settings))
        # dt degradation (record-length cap below the selected
        # window's target, e.g. MSO24 500k) must be visible on
        # the results page, not only in live_meta (v30).
        cw_warning = gui_model.capture_window_warning_text(
            result.get("meta"))
        if cw_warning:
            setup_text += t('gui_app.warning') + cw_warning
        unverified = gui_model.result_unverified_notice(
            result.get("meta"))
        if unverified:
            setup_text += "\n" + unverified
        setup_label.config(text=setup_text)
        tree.delete(*tree.get_children())
        row_by_iid.clear()

        def row_tag(row):
            if row.get("verdict") in ("FAIL", "TIMEOUT_EVENT"):
                return ("fail",)
            if row.get("verdict") == "INDETERMINATE":
                return ("indet",)
            if row["min_modified"] or row["max_modified"]:
                return ("modified",)
            return ("pass",) if row["pass"] else ()
        def _values(row):
            return (row["label"],
                    "%s %s" % (row["value"],
                               gui_model.display_unit(
                                   row["unit"])),
                    gui_model.limit_text(row),
                    gui_model.margin_percent_text(row),
                    row["pass_text"])
        # Fail first (mockup), filter 全部/只看 Fail; counts and
        # verdict above always cover every core item.
        display_rows = gui_model.filter_result_rows(
            gui_model.sort_result_rows(rows),
            state.get("fail_only"))
        tree.insert(
            "", "end", text="",
            values=(t('gui_app.req_group'), "", "", "", "—"),
            tags=("sq",), open=True)
        for row in display_rows:
            iid = tree.insert(
                "", "end", text="", values=_values(row),
                tags=row_tag(row), open=False)
            row_by_iid[iid] = row
            for child in row["children"]:
                ciid = tree.insert(
                    iid, "end", text="", values=_values(child),
                    tags=row_tag(child))
                row_by_iid[ciid] = child
        # Non-required observations (v37.12): separate group,
        # no limit/margin/verdict, hidden under 只看 Fail (they
        # cannot Fail). Selection navigates to the peak/spike.
        if not state.get("fail_only"):
            import signal_quality as _sq
            sq_rows = _signal_quality_for(
                result, state["result_protocol"],
                state["result_smbus_vih"], state["result_vdd"])
            state["sq_rows"] = sq_rows
            gid = tree.insert(
                "", "end", text="",
                values=(t('gui_app.sq_group'), "", "", "",
                        "—"),
                tags=("sq",), open=True)
            for sq in sq_rows:
                label = sq["label"]
                if state["result_protocol"] == "smbus":
                    label = label.replace(
                        "(SCL)", "(SMBCLK)").replace(
                        "(SDA)", "(SMBDAT)")
                sq_row = {
                    "item": sq["item"], "label": label,
                    "parameter": "", "unit": sq["unit"],
                    "value": _sq.format_value(sq),
                    "value_raw": sq["value"],
                    "pass": None, "pass_text": "—",
                    "min_raw": None, "max_raw": None,
                    "min_modified": False,
                    "max_modified": False,
                    "fail_reason": None, "na_prompt": None,
                    "n": sq["n"], "children": [], "sq": sq,
                    "instances": (
                        [{"t_us": sq["t_us"],
                          "value": sq["value"],
                          "t0_us": None, "t1_us": None,
                          "line": sq["line"], "worst": True}]
                        if sq["t_us"] is not None
                        and sq["value"] is not None else [])}
                if sq["kind"] in ("overshoot", "undershoot") \
                        and sq["value"] is not None:
                    sq_detail = t('gui_app.sq_detail_peak') % (
                        sq["peak_v"], sq["steady_v"], sq["t_us"])
                elif sq["kind"] == "spike_width" and sq["n"]:
                    sq_detail = t('gui_app.sq_detail_spikes') % (
                        sq["n"], sq["t_us"])
                elif sq.get("na_reason") == "none_detected":
                    sq_detail = t('gui_app.sq_detail_none')
                elif sq.get("na_reason") == "dt_too_coarse":
                    sq_detail = t('gui_app.sq_na_dt') % (
                        sq["dt_ns"] or 0.0)
                else:
                    sq_detail = t('gui_app.sq_na_level')
                ciid = tree.insert(
                    gid, "end", text="",
                    values=(label,
                            "%s %s" % (_sq.format_value(sq),
                                       sq["unit"]),
                            sq_detail, "—", "—"),
                    tags=("sq",))
                row_by_iid[ciid] = sq_row
        # Decode Fail association follows the active spec too.
        meta = result.get("meta") or {}
        cc = ("not_checked" if str(meta.get("source") or "")
              .upper().startswith("LIVE") else "no_scope_decode")
        state["decode_rows"] = _build_decode_rows(
            result["results"], result["detail"], cc,
            protocol=(meta.get("protocol")
                      or state.get("result_protocol")
                      or "i2c"))
        refresh_decode_drawer()
        refresh_spec_widgets()
        # Restore the selected row (worst instance) or land on
        # the first Fail, as a fresh result does.
        target = None
        if state.get("selected") is not None and \
                state["selected"].get("sq") is not None:
            for _r in row_by_iid.values():
                if _r.get("sq") is not None and \
                        _r["item"] == state["selected"]["item"]:
                    target = _r
                    break
        for row in rows if target is None else []:
            if row["label"] == selected_label:
                target = row
                break
            for child in row["children"]:
                if child["label"] == selected_label:
                    target = child
                    break
        if target is None:
            target = next(
                (r for r in rows if r.get("verdict") in (
                    "FAIL", "TIMEOUT_EVENT")),
                next((r for r in rows
                      if r.get("verdict") == "INDETERMINATE"),
                     rows[0] if rows else None))
        if target is not None:
            show_row_detail(target)
    state["render_results"] = render_results

    def show_results(result):
        _render_t0 = time.perf_counter()
        # v37.2: surface level problems in the status line --
        # an all-n/a result must say why, and a normalized run
        # must not read as absolute-voltage compliance.
        if result.get("level_warning"):
            status_label.config(text=result["level_warning"])
        elif result.get("level_normalization"):
            status_label.config(
                text=t('gui_app.levels_normalized_status')
                % result["level_normalization"]["rail_v"])
        else:
            status_label.config(text=t('gui_app.ready'))
        state["result"] = result
        state["view"] = None
        state["us_per_div"] = None
        state["zoom"] = False
        state["selected"] = None
        # Measurement mode/VDD/protocol are frozen with the
        # result -- taken from the result meta, not the
        # currently selected settings (v37.2: switching
        # protocol after/during measuring must not relabel
        # an SMBus result as I2C or vice versa). The measured
        # record is kept verbatim and the active spec
        # re-judges it (original spec = identical verdicts).
        _meta = result.get("meta") or {}
        state["result_mode"] = (_meta.get("mode")
                                or settings.measure_mode)
        state["result_vdd"] = _meta.get("vdd") or settings.vdd
        state["result_protocol"] = (_meta.get("protocol")
                                    or settings.protocol)
        state["result_smbus_vih"] = (_meta.get("smbus_vih")
                                     or settings.smbus_vih)
        state["export_included"] = None
        state["fail_only"] = False
        fail_filter_var.set("all")
        state["locate_idx"] = -1
        result.pop("signal_quality", None)
        _signal_quality_for(
            result, state["result_protocol"],
            state["result_smbus_vih"], state["result_vdd"])
        result["_orig_results"] = result["results"]
        result["_orig_detail"] = result["detail"]
        apply_active_spec(result)
        # Decode drawer: new result starts collapsed with an
        # empty query (all rows) — proposal A default.
        state["decode_rows"] = result.get("decode_table") or []
        state["decode_selected"] = None
        set_decode_drawer(True)
        if decode_search_var.get():
            decode_search_var.set("")  # trace refreshes the list
        else:
            refresh_decode_drawer()
        render_results()
        show_page("results")
        root.update_idletasks()
        full_lo, full_hi = full_span()
        fit = gui_model.fit_us_per_div(full_hi - full_lo)
        steps = gui_model.scale_steps_us_per_div()
        scale_var.set(steps.index(fit))
        scale_label.config(text=gui_model.scale_label(fit))
        # render_results already selected first-Fail/worst;
        # redraw at the fitted scale.
        if state.get("selected") is not None:
            show_row_detail(state["selected"])
        # v37.5 segment timing summary (Maintainer 2026-12-30):
        # status line shows total + slowest three; the full
        # segments are in the session timing file. Level
        # warnings stay visible ahead of the summary.
        _preview_s = state.get("last_preview_s") or 0.0
        _render_s = max(time.perf_counter() - _render_t0
                        - _preview_s, 0.0)
        _timing = timing_log.TimingRecorder().extend(
            result.get("timing_segments"))
        _timing.add("preview_draw", _preview_s)
        _timing.add("results_render", _render_s)
        from datetime import datetime as _dt
        timing_log.append_record(OUT_DIR, {
            "timestamp": _dt.now().astimezone().isoformat(
                timespec="seconds"),
            "kind": "results_render",
            "protocol": state.get("result_protocol"),
            "total_s": round(_preview_s + _render_s, 6),
            "segments": [
                {"name": "preview_draw",
                 "seconds": round(_preview_s, 6)},
                {"name": "results_render",
                 "seconds": round(_render_s, 6)}]})
        _summary = _timing.summary()
        if result.get("level_warning"):
            status_label.config(
                text=result["level_warning"] + " | " + _summary)
        elif result.get("level_normalization"):
            status_label.config(
                text=(t('gui_app.levels_normalized_status')
                      % result["level_normalization"]["rail_v"])
                + " | " + _summary)
        else:
            status_label.config(text=_summary)

    def refresh_theme_widgets():
        """Recolour widgets carrying explicit colours after a
        theme switch (ttk styles are handled by apply_theme):
        canvas + grid/traces via redraw, tree tags, banner and
        status/connection labels, decode drawer accents."""
        canvas.config(bg=THEME["wave_bg"],
                      highlightbackground=THEME["line"])
        tree.tag_configure("fail", foreground=THEME["fail"],
                           background=THEME["fail_bg"])
        tree.tag_configure("pass", foreground=THEME["text"])
        tree.tag_configure("modified",
                           foreground=THEME["amber"])
        tree.tag_configure("indet", foreground=THEME["amber"],
                           background=THEME["banner_indet_bg"])
        tree.tag_configure("sq", foreground=THEME["muted"])
        if state.get("spec_status_label") is not None:
            state["spec_status_label"].config(
                foreground=THEME["amber"])
        decode_tree.tag_configure("nack",
                                  foreground=THEME["fail"])
        decode_canvas.set_theme(current_theme_name(), {
            "bg": THEME["panel"], "panel2": THEME["panel2"],
            "line": THEME["line"], "text": THEME["text"],
            "muted": THEME["muted"], "accent": THEME["accent"]})
        connected = state["machine"].state != "disconnected"
        header_conn.config(
            foreground=THEME["pass"] if connected
            else THEME["muted"])
        footer_right.config(foreground=THEME["muted"])
        status_label.config(foreground=THEME["muted"])
        trig_summary.config(foreground=THEME["scl"],
                            background=THEME["panel"])
        decode_count_label.config(foreground=THEME["accent"])
        banner_bg = {
            "BannerFail.TFrame": THEME["banner_fail_bg"],
            "BannerPass.TFrame": THEME["banner_pass_bg"],
            "BannerIndeterminate.TFrame":
                THEME["banner_indet_bg"],
            "BannerNa.TFrame": THEME["panel"]}.get(
                state.get("banner_style"), THEME["panel"])
        verdict_label.config(
            foreground=THEME[state.get("verdict_color_key",
                                       "text")],
            background=banner_bg)
        counts_label.config(background=banner_bg)
        setup_label.config(foreground=THEME["muted"],
                           background=banner_bg)
        refresh_summary()
        if state["result"]:
            draw_preview(inst=current_inst())
    state["refresh_theme_widgets"] = refresh_theme_widgets

    def refresh_language_widgets():
        """Re-render every visible string in the active language
        (v34): static widget text via i18n.translate_text
        (exact/template/fragment), then the dynamic areas via
        their own refresh functions so composed status/results
        text is regenerated, not patched. Trigger-condition
        buttons keep their language-neutral short English labels
        (START/STOP/Address/...) and store SCPI codes, so they
        are excluded from the traversal."""
        _proto = (state.get("result_protocol")
                  if state.get("page") == "results"
                  else settings.protocol)
        root.title(t(gui_model.title_key(_proto or "i2c")))
        if state.get("title_label") is not None:
            state["title_label"].config(
                text=t(gui_model.title_key(_proto or "i2c")))
        skip = {str(b) for b in cond_btns}
        stack = [root]
        while stack:
            widget = stack.pop()
            stack.extend(widget.winfo_children())
            if str(widget) in skip:
                continue
            try:
                text = widget.cget("text")
            except Exception:
                continue
            if text:
                translated = i18n.translate_text(str(text))
                if translated != text:
                    widget.config(text=translated)
        # Instrument list labels carry the unverified/unsupported
        # suffixes: regenerate from the discovery entries,
        # preserving the selected resource.
        if state["instrument_entries"]:
            selected = settings.resource
            rows = gui_model.instrument_rows(
                state["instrument_entries"])
            state["instruments"] = rows
            inst_box["values"] = [
                t('fmt.label_resource') % (r["label"], r["resource"])
                for r in rows]
            for idx, row in enumerate(rows):
                if row["resource"] == selected:
                    inst_box.current(idx)
                    break
        for col, heading in (
                ("item", t('gui_app.item')),
                ("value", t('gui_app.measured_value')),
                ("limit", t('gui_app.limit')),
                ("margin_pct", t('gui_app.margin_pct')),
                ("pass", t('gui_app.verdict'))):
            tree.heading(col, text=heading)
        for _idx, _key in enumerate((
                'gui_app.export_html_report',
                'gui_app.export_csv',
                'gui_app.export_waveform_png')):
            export_menu.entryconfig(_idx, label=t(_key))
        # v37.11 composed labels the traversal cannot exact-
        # match (prefixes / summary): reset them explicitly.
        tab_settings_btn.config(
            text="① " + t('gui_app.settings'))
        tab_results_btn.config(text="② " + t('gui_app.results'))
        for _toggle, _key, _body, _opened in \
                state.get("adv_toggles", []):
            _toggle.config(
                text=("▾ " if _opened["on"] else "▸ ") + t(_key))
        start_btn.config(
            text=t('gui_app.start_measurement') + " F5")
        refresh_spec_widgets()
        refresh_conn_widgets()
        refresh_protocol()
        refresh_source()
        refresh_start_btn()
        refresh_summary()
        set_decode_drawer(state["decode_expanded"])
        if state["result"]:
            render_results()
        else:
            refresh_decode_drawer()
    state["refresh_language_widgets"] = refresh_language_widgets

    refresh_spec_widgets()
    poll()
    if own_root:
        timing_log.record_event(
            OUT_DIR, "startup",
            time.perf_counter() - _PROCESS_T0)
        refresh_instruments()
        root.mainloop()
    return {"root": root, "state": state, "settings": settings,
            "show_results": show_results, "set_zoom": set_zoom,
            "show_row_detail": show_row_detail, "tree": tree,
            "canvas": canvas, "do_connect": do_connect,
            "do_disconnect": do_disconnect,
            "start_btn": start_btn, "conn_status": conn_status,
            "decode_tree": decode_tree,
            "decode_canvas": decode_canvas,
            "decode_search_var": decode_search_var,
            "decode_radix_var": decode_radix_var,
            "on_decode_radix": on_decode_radix,
            "decode_count_label": decode_count_label,
            "decode_toggle_btn": decode_toggle_btn,
            "set_decode_drawer": set_decode_drawer,
            "refresh_decode_drawer": refresh_decode_drawer,
            "jump_to_decode_row": jump_to_decode_row,
            "theme_var": theme_var, "set_theme": set_theme,
            "language_var": language_var,
            "set_language": set_language,
            "start_measurement": start_measurement,
            "show_probe_reminder": show_probe_reminder,
            "bandwidth_var": bandwidth_var,
            "export_html": export_html,
            "export_csv_to": export_csv_to,
            "export_html_to": export_html_to,
            "ask_export_included": ask_export_included,
            "spec_store": spec_store,
            "set_active_spec": set_active_spec,
            "create_custom_spec": create_custom_spec,
            "delete_custom_spec": delete_custom_spec,
            "restore_original_spec": restore_original_spec,
            "set_edit_limits": set_edit_limits,
            "edit_limit": edit_limit,
            "render_results": render_results,
            "spec_var": spec_var_results,
            "edit_limits_var": edit_limits_var,
            "collect_settings": collect_settings,
            "protocol_var": protocol_var,
            "smbus_speed_var": smbus_speed_var,
            "smbus_vih_var": smbus_vih_var,
            "smbus_premise_var": smbus_premise_var,
            "window_var": window_var,
            "custom_window_var": custom_window_var,
            "save_csv_var": save_csv_var,
            "include_rw_var": include_rw_var,
            "addr_var": addr_var, "cond_var": cond_var,
            "hislip_var": hislip_var,
            "refresh_protocol": refresh_protocol,
            "source_var": source_var, "mode_var": mode_var,
            "vdd_var": vdd_var, "file_var": file_var,
            "data_var": data_var,
            "spec_var_settings": spec_var_settings,
            "probe_reminder_var": probe_reminder_var,
            "normalize_var": normalize_var,
            "summary_label": summary_label,
            "missing_label": missing_label,
            "refresh_summary": refresh_summary,
            "show_page": show_page,
            "locate_fail": locate_fail, "remeasure": remeasure,
            "set_fail_filter": set_fail_filter,
            "fail_filter_var": fail_filter_var,
            "export_menu_btn": export_menu_btn,
            "tab_settings_btn": tab_settings_btn,
            "tab_results_btn": tab_results_btn}


if __name__ == "__main__":
    main()
