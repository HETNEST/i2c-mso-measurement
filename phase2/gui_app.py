#!/usr/bin/env python3
"""Desktop GUI wired to the Phase 2 backend (2026-12-14).

Tech choice: tkinter (Python standard library). No GUI framework
was settled in the Phase 2 design; tkinter is the lightest option
that ships with Python on the project owner's Windows PC, needs no new
dependency, and packages cleanly into the D-9 minimum installer
(PyInstaller). PySide/PyQt would add tens of MB and a licence
question for no functional gain at this scope.

Layout/behaviour follow the new-GUI ruling: settings page one
screen (instrument connection top-left, import waveform top-right,
protocol+mode bottom-left, trigger bottom-right), results page
left 30% / right 70%, 13 core rows with tr/tf per-channel rows
nested and collapsed, FAIL reason on selection, CSV/PNG export,
n/a prompts, no internal judgement detail.

All logic lives in gui_model.py (headless-tested); this module is
widgets + threading. Live work (discovery, S1 flow) runs on a
worker thread; the UI polls a queue and never freezes. The GUI
writes no SCPI itself — discovery / Stage1Flow / finish_live_run
own the instrument.
"""
import os
import queue
import shutil
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE1 = os.path.join(os.path.dirname(_HERE), "phase1")
for _p in (_HERE, _PHASE1):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import gui_model  # noqa: E402
from gui_model import MeasurementSettings  # noqa: E402

OUT_DIR = os.path.join(_HERE, "output")
SETTINGS_PATH = os.path.join(_HERE, "settings.json")


# ------------------------------------------------------------------ runners
class DecodeTableBuildError(RuntimeError):
    """Decode-table build failed AFTER the measurement outputs
    were written. Distinct type so the GUI dialog can say the
    measurement CSV/JSON are saved and only the Decode 建表
    failed, instead of the misleading plain 「量測失敗」."""


def _build_decode_rows(results, detail, scope_cross_check):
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
    for 10-bit rows (the project owner 2026-12-14 10-bit display ruling).
    The backend CSV schema and search judgement are untouched —
    search still matches the header/low bytes in data_hex
    (e.g. F2/A5), not the combined 10-bit address (1A5)."""
    import decode_table
    from packetizer import build_packets
    from traceability import build_traceability
    try:
        packets = build_packets(detail)["packets"]
        for p in packets:
            p["scope_cross_check"] = scope_cross_check
        traceability = build_traceability(results, detail, packets)
        rows = decode_table.build_decode_table(packets, traceability,
                                               results)
    except Exception as e:
        raise DecodeTableBuildError(
            "量測已完成，量測輸出（CSV/JSON）已保存；"
            "失敗的是 Decode 建表：%s" % e) from e
    by_id = {p["packet_id"]: p for p in packets}
    for row in rows:
        pkt = by_id.get(row["packet_id"], {})
        row["address"] = pkt.get("address")
        row["address_bits"] = pkt.get("address_bits")
    return rows


def _live_decode_table(out):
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
                              "not_checked")


def run_offline_measurement(settings, outdir=OUT_DIR):
    """Offline file -> measure -> outputs. Returns result dict
    with waveform arrays for the preview."""
    import i2c_phase1 as p1
    from live_measure import (measure_live, write_live_outputs,
                              worst_traceability_stub)
    from wfm_isf import load_offline_any
    t, ch = load_offline_any(settings.file_path,
                             settings.file_path2 or None)
    items = p1.load_profile(p1.PROFILE_PATH, settings.vdd,
                            settings.mode)
    results, detail = measure_live(t, ch[1], ch[2], settings.vdd,
                                   settings.mode, items)
    name = os.path.splitext(
        os.path.basename(settings.file_path))[0]
    meta = {"source": "離線檔案 %s" % " + ".join(
                os.path.basename(p) for p in
                (settings.file_path, settings.file_path2) if p),
            "vdd": settings.vdd, "mode": settings.mode}
    csv_out, json_out = write_live_outputs(
        "gui_" + name, outdir, results, detail, items,
        settings.mode, meta, [],
        worst_traceability_stub(results, detail))
    # Offline has no scope event table: scope_cross_check is
    # always "no_scope_decode" (overrides the packetizer default
    # "not_checked"), data-layer only — never shown in the GUI.
    decode_rows = _build_decode_rows(results, detail,
                                     "no_scope_decode")
    return {"results": results, "detail": detail, "items": items,
            "t": t, "scl": ch[1], "sda": ch[2], "meta": meta,
            "csv": csv_out, "json": json_out, "name": name,
            "decode_table": decode_rows}


def run_live_measurement(settings, outdir=OUT_DIR, backend=None,
                         session=None):
    """Live S1 flow with the GUI trigger condition/window, then
    finish_live_run (measure + outputs). With session given (the
    GUI's 連線-held VISA session) the flow runs on it and leaves
    it open; 中斷 force-closes it, which aborts the flow."""
    from acquisition import Stage1Flow
    from capability import CapabilityProfile
    from live_session import LiveSession
    from run_live import finish_live_run, live_run_stem
    from settings import remember_resource
    trig = settings.trigger()
    resource = settings.resource
    if not resource and settings.manual_host.strip():
        import discovery
        resource = discovery.tcpip_resource(
            settings.manual_host.strip())
    cap = CapabilityProfile()
    stem = live_run_stem()

    def _run(sess):
        flow = Stage1Flow(
            sess, cap, vdd=settings.vdd, mode=settings.mode,
            trigger="bus", timeout_s=60.0,
            trigger_condition=trig["condition"],
            bus_address7=trig["address7"],
            bus_address10=trig["address10"],
            bus_data=(tuple(trig["data"]) if trig["data"] else None),
            fetch_mode="curve", window_us=settings.window_us)
        try:
            t, ch = flow.run()
        finally:
            if session is None:
                flow.step13_disconnect()
        return flow, t, ch
    if session is not None:
        flow, t, ch = _run(session)
    else:
        with LiveSession(resource, visa_backend=backend) as sess:
            flow, t, ch = _run(sess)
    out = finish_live_run(flow, t, ch, settings.vdd, settings.mode,
                          outdir,
                          source_label="LIVE (VISA %s)" % resource,
                          cap=cap, stem=stem)
    remember_resource(SETTINGS_PATH, resource)
    items = __import__("i2c_phase1").load_profile(
        __import__("i2c_phase1").PROFILE_PATH, settings.vdd,
        settings.mode)
    return {"results": out["results"], "detail": out["detail"],
            "items": items, "t": t, "scl": ch[1], "sda": ch[2],
            "meta": out["live_meta"], "csv": out["csv"],
            "json": out["json"], "name": stem,
            "decode_table": _live_decode_table(out)}


def discover_gui_rows(manual_host="", backend=None):
    """Discovery -> GUI rows; remembered resource + manual IP are
    extra candidates (fallback when enumeration misses LAN)."""
    import discovery
    from settings import load_settings
    extras = []
    remembered, _w = load_settings(SETTINGS_PATH)
    if remembered.get("last_resource"):
        extras.append(remembered["last_resource"])
    if manual_host.strip():
        extras.append(discovery.tcpip_resource(manual_host.strip()))
    entries = discovery.discover_instruments(
        backend=backend, extra_resources=extras or None)
    return gui_model.instrument_rows(entries), entries


# ------------------------------------------------------------------ app
def main(root=None):
    """Build the GUI. With no root, runs mainloop (normal use).
    A caller-supplied root (Xvfb screenshot verification) skips
    mainloop/discovery and gets handles back."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    own_root = root is None
    if own_root:
        root = tk.Tk()
    root.title("I2C 量測")
    root.geometry("1440x900")
    root.minsize(1100, 700)

    settings = MeasurementSettings()
    state = {"rows": [], "result": None, "selected": None,
             "instance_idx": 0, "instruments": [], "zoom": False,
             "view": None, "us_per_div": None,
             "decode_rows": [], "decode_hits": [],
             "decode_expanded": False, "decode_selected": None,
             "machine": gui_model.ConnectionMachine(),
             "session": None, "force_disconnected": False}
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

    # ---------- settings page ----------
    page_settings = ttk.Frame(root, padding=12)
    page_results = ttk.Frame(root, padding=12)
    page_settings.pack(fill="both", expand=True)

    ttk.Label(page_settings,
              text="1 連接儀器　→　2 匯入波形 · 選擇模式　→　3 開始量測",
              font=("", 12, "bold")).grid(row=0, column=0,
                                          columnspan=2, sticky="w",
                                          pady=(0, 10))
    page_settings.columnconfigure(0, weight=1)
    page_settings.columnconfigure(1, weight=1)
    page_settings.rowconfigure(1, weight=1)
    page_settings.rowconfigure(2, weight=1)

    # top-left: instrument connection
    conn = ttk.LabelFrame(page_settings, text="儀器連線", padding=10)
    conn.grid(row=1, column=0, sticky="nsew", padx=(0, 6), pady=(0, 6))
    inst_var = tk.StringVar()
    inst_box = ttk.Combobox(conn, textvariable=inst_var,
                            state="readonly", width=52)
    inst_box.pack(fill="x")
    conn_status = ttk.Label(conn, text="尚未搜尋儀器")
    conn_status.pack(anchor="w", pady=(6, 0))
    manual_var = tk.StringVar()
    row = ttk.Frame(conn)
    row.pack(fill="x", pady=(10, 0))
    ttk.Label(row, text="手動 IP（備援）：").pack(side="left")
    manual_entry = ttk.Entry(row, textvariable=manual_var, width=18)
    manual_entry.pack(side="left")

    def refresh_instruments():
        conn_status.config(text="搜尋儀器中…")
        host = manual_var.get()

        def done(value, error):
            if error is not None:
                conn_status.config(text="搜尋失敗：%s" % error)
                return
            rows, _entries = value
            state["instruments"] = rows
            inst_box["values"] = [
                "%s　%s" % (r["label"], r["resource"]) for r in rows]
            if rows:
                # Selection only — NOT connected until 連線 is
                # pressed (the project owner ruling 2026-12-14 16:10).
                inst_box.current(0)
                settings.resource = rows[0]["resource"]
                state["machine"].select(rows[0]["resource"])
                conn_status.config(
                    text="已選擇：%s（尚未連線，請按「連線」）"
                         % rows[0]["label"])
            else:
                settings.resource = None
                conn_status.config(
                    text="找不到可連線儀器：請確認儀器開機與接線，"
                         "先在 NI MAX 搜尋，或輸入手動 IP 後再搜尋")
        run_async(lambda: discover_gui_rows(host), done)

    def on_instrument_pick(_event=None):
        idx = inst_box.current()
        if 0 <= idx < len(state["instruments"]):
            picked = state["instruments"][idx]
            try:
                state["machine"].select(picked["resource"])
            except ValueError as e:
                conn_status.config(text=str(e))
                return
            settings.resource = picked["resource"]
            conn_status.config(
                text="已選擇：%s（尚未連線，請按「連線」）"
                     % picked["label"])

    inst_box.bind("<<ComboboxSelected>>", on_instrument_pick)
    btn_row = ttk.Frame(conn)
    btn_row.pack(anchor="w", pady=(10, 0))
    search_btn = ttk.Button(btn_row, text="搜尋儀器",
                            command=refresh_instruments)
    search_btn.pack(side="left")
    connect_btn = ttk.Button(btn_row, text="連線")
    connect_btn.pack(side="left", padx=(8, 0))
    disconnect_btn = ttk.Button(btn_row, text="中斷",
                                state="disabled")
    disconnect_btn.pack(side="left", padx=(8, 0))

    def refresh_conn_widgets():
        machine = state["machine"]
        connected = machine.state != "disconnected"
        inst_box.config(state="disabled" if connected
                        else "readonly")
        search_btn.config(state="disabled" if connected
                          else "normal")
        manual_entry.config(state="disabled" if connected
                            else "normal")
        connect_btn.config(state="disabled" if connected
                           else "normal")
        disconnect_btn.config(state="normal" if connected
                              else "disabled")
        settings.connected = connected
        try:
            refresh_start_btn()
        except NameError:
            pass

    def do_connect():
        resource = settings.resource
        if not resource and manual_var.get().strip():
            import discovery
            resource = discovery.tcpip_resource(
                manual_var.get().strip())
        if not resource:
            conn_status.config(
                text="請先從下拉選單選擇儀器，或輸入手動 IP")
            return
        conn_status.config(text="連線中…")
        connect_btn.config(state="disabled")

        def open_session():
            from live_session import LiveSession
            sess = LiveSession(resource)
            sess.__enter__()
            try:
                idn = sess.query("*IDN?").strip()
            except Exception:
                sess.close()
                raise
            return sess, idn

        def done(value, error):
            if error is not None:
                conn_status.config(text="連線失敗：%s" % error)
                refresh_conn_widgets()
                return
            sess, idn = value
            parts = [p.strip() for p in idn.split(",")]
            model = parts[1] if len(parts) > 1 else idn
            state["session"] = sess
            settings.resource = resource
            state["machine"].connect(resource, model)
            conn_status.config(text="已連線：%s" % model)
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
            text="已中斷連線（量測已強制中止）" if forced
            else "未連線")
        refresh_conn_widgets()
    connect_btn.config(command=do_connect)
    disconnect_btn.config(command=do_disconnect)

    # top-right: import waveform
    imp = ttk.LabelFrame(page_settings, text="匯入波形", padding=10)
    imp.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 6))
    source_var = tk.StringVar(value="live")
    ttk.Radiobutton(imp, text="即時擷取", value="live",
                    variable=source_var).pack(anchor="w")
    ttk.Radiobutton(imp, text="離線檔案", value="offline",
                    variable=source_var).pack(anchor="w")
    file_var = tk.StringVar()
    file_pair = {"ch1": "", "ch2": ""}
    frow = ttk.Frame(imp)
    frow.pack(fill="x", pady=(8, 0))
    file_entry = ttk.Entry(frow, textvariable=file_var)
    file_entry.pack(side="left", fill="x", expand=True)
    ttk.Label(imp, text="合併 CSV（TIME,CH1,CH2）選一檔即可；"
              "WFM／ISF／單通道 CSV 為單通道格式，選任一通道檔"
              "會自動配對同目錄的另一通道（CH1=SCL、CH2=SDA）"
              ).pack(anchor="w", pady=(6, 0))

    def _set_offline_files(ch1, ch2=""):
        file_pair["ch1"], file_pair["ch2"] = ch1, ch2
        file_var.set(" + ".join(os.path.basename(p)
                                 for p in (ch1, ch2) if p))

    def _pick_mate(have_path, have_channel):
        """No auto-pair found: ask for the other channel file;
        never fail silently."""
        missing = 3 - have_channel
        messagebox.showinfo(
            "需要配對檔案",
            "%s 是 CH%d（%s），同目錄找不到配對的 CH%d 檔案。\n"
            "單通道格式須成對匯入，請再選擇 CH%d（%s）檔案。"
            % (os.path.basename(have_path), have_channel,
               "SCL" if have_channel == 1 else "SDA", missing,
               missing, "SCL" if missing == 1 else "SDA"))
        mate = filedialog.askopenfilename(
            title="選擇 CH%d（%s）波形檔案"
                  % (missing, "SCL" if missing == 1 else "SDA"),
            filetypes=[("波形檔案", "*.csv *.wfm *.WFM *.isf"),
                       ("所有檔案", "*.*")])
        if not mate:
            return
        files = ([have_path, mate] if have_channel == 1
                 else [mate, have_path])
        _set_offline_files(*files)

    def pick_file():
        from wfm_isf import (resolve_offline_files,
                             confirm_offline_pair)
        path = filedialog.askopenfilename(
            title="選擇波形檔案",
            filetypes=[("波形檔案", "*.csv *.wfm *.WFM *.isf"),
                       ("CSV", "*.csv"), ("WFM", "*.wfm *.WFM"),
                       ("所有檔案", "*.*")])
        if not path:
            return
        try:
            resolved = resolve_offline_files(path)
        except Exception as e:
            messagebox.showerror("無法匯入", str(e))
            return
        status = resolved["status"]
        if status == "merged":
            _set_offline_files(path)
        elif status == "pair":
            _set_offline_files(*resolved["files"])
        elif status == "needs_pair":
            _pick_mate(path, resolved["have_channel"])
        else:  # needs_channel_confirm: filename says nothing
            yes = messagebox.askyesnocancel(
                "確認通道",
                "無法由檔名判定 %s 是哪個通道。\n"
                "此檔案是 CH1（SCL）嗎？\n"
                "「是」= CH1/SCL，「否」= CH2/SDA"
                % os.path.basename(path))
            if yes is None:
                return
            channel = 1 if yes else 2
            resolved = confirm_offline_pair(path, channel)
            if resolved["status"] == "pair":
                _set_offline_files(*resolved["files"])
            else:
                _pick_mate(path, channel)
    file_btn = ttk.Button(frow, text="選擇檔案", command=pick_file)
    file_btn.pack(side="left", padx=(8, 0))
    ttk.Label(imp, text="擷取時間：").pack(anchor="w", pady=(12, 2))
    window_var = tk.IntVar(value=400)
    window_btns = []
    wrow = ttk.Frame(imp)
    wrow.pack(anchor="w")
    for us, label in ((400, "400 µs"), (1000, "1 ms"),
                      (2000, "2 ms")):
        b = ttk.Radiobutton(wrow, text=label, value=us,
                            variable=window_var)
        b.pack(side="left", padx=(0, 10))
        window_btns.append(b)

    # bottom-left: protocol + mode
    proto = ttk.LabelFrame(page_settings, text="量測協定與模式",
                           padding=10)
    proto.grid(row=2, column=0, sticky="nsew", padx=(0, 6))
    ttk.Label(proto, text="量測協定：I2C").pack(anchor="w")
    mode_var = tk.StringVar(value="Fm")
    mrow = ttk.Frame(proto)
    mrow.pack(anchor="w", pady=(8, 0))
    ttk.Label(mrow, text="速度模式：").pack(side="left")
    for mode in gui_model.MODES:
        ttk.Radiobutton(mrow, text=mode, value=mode,
                        variable=mode_var).pack(side="left",
                                                padx=(0, 8))
    ttk.Label(proto, text="Hs 需支援裝置").pack(anchor="w")
    vdd_var = tk.StringVar(value="5.0")
    vrow = ttk.Frame(proto)
    vrow.pack(anchor="w", pady=(10, 0))
    ttk.Label(vrow, text="電源電壓 VDD (V)：").pack(side="left")
    ttk.Entry(vrow, textvariable=vdd_var, width=8).pack(side="left")
    thresh_label = ttk.Label(proto, text="")
    thresh_label.pack(anchor="w", pady=(6, 0))

    def refresh_thresholds(*_a):
        try:
            vdd = float(vdd_var.get())
            thresh_label.config(
                text="VIL = %.2f V　VIH = %.2f V"
                     % (0.3 * vdd, 0.7 * vdd))
        except ValueError:
            thresh_label.config(text="VDD 須為數字")
    vdd_var.trace_add("write", refresh_thresholds)
    refresh_thresholds()

    # bottom-right: trigger settings
    trig_frame = ttk.LabelFrame(page_settings, text="觸發設定",
                                padding=10)
    trig_frame.grid(row=2, column=1, sticky="nsew", padx=(6, 0))
    cond_var = tk.StringVar(value=gui_model.CONDITION_LABELS[0])
    cond_box = ttk.Combobox(trig_frame, textvariable=cond_var,
                            values=gui_model.CONDITION_LABELS,
                            state="readonly", width=30)
    cond_box.pack(anchor="w")
    addr_var = tk.StringVar()
    data_var = tk.StringVar()
    arow = ttk.Frame(trig_frame)
    arow.pack(anchor="w", pady=(10, 0))
    ttk.Label(arow, text="Address（hex，>7F 為 10-bit）：").pack(side="left")
    addr_entry = ttk.Entry(arow, textvariable=addr_var, width=10)
    addr_entry.pack(side="left")
    drow = ttk.Frame(trig_frame)
    drow.pack(anchor="w", pady=(6, 0))
    ttk.Label(drow, text="Data（hex，多位元組空白分隔）：").pack(
        side="left")
    data_entry = ttk.Entry(drow, textvariable=data_var, width=22)
    data_entry.pack(side="left")
    ttk.Label(trig_frame,
              text="未填寫的欄位不寫入觸發；都留空時以 START 條件觸發"
              ).pack(anchor="w", pady=(8, 0))
    trig_summary = ttk.Label(trig_frame, text="")
    trig_summary.pack(anchor="w", pady=(4, 0))
    trig_widgets = [cond_box, addr_entry, data_entry]

    def refresh_trigger(*_a):
        _label, _cond, uses_addr, uses_data = \
            gui_model.condition_by_label(cond_var.get())
        live = source_var.get() == "live"
        addr_entry.config(
            state="normal" if live and uses_addr else "disabled")
        data_entry.config(
            state="normal" if live and uses_data else "disabled")
        cond_box.config(state="readonly" if live else "disabled")
        try:
            summary = gui_model.resolve_trigger(
                cond_var.get(), addr_var.get(),
                data_var.get())["summary"]
            trig_summary.config(text="目前觸發條件：%s" % summary)
        except ValueError as e:
            trig_summary.config(text=str(e))

    def refresh_source(*_a):
        live = source_var.get() == "live"
        file_entry.config(state="disabled" if live else "readonly")
        file_btn.config(state="disabled" if live else "normal")
        for b in window_btns:
            b.config(state="normal" if live else "disabled")
        refresh_trigger()
        try:
            refresh_start_btn()
        except NameError:
            pass

    source_var.trace_add("write", refresh_source)
    cond_var.trace_add("write", refresh_trigger)
    addr_var.trace_add("write", refresh_trigger)
    data_var.trace_add("write", refresh_trigger)
    refresh_source()

    status_label = ttk.Label(page_settings, text="")
    status_label.grid(row=3, column=0, sticky="w", pady=(10, 0))

    def collect_settings():
        settings.source = source_var.get()
        settings.manual_host = manual_var.get()
        settings.file_path = file_pair["ch1"]
        settings.file_path2 = file_pair["ch2"]
        settings.window_us = int(window_var.get())
        settings.mode = mode_var.get()
        try:
            settings.vdd = float(vdd_var.get())
        except ValueError:
            settings.vdd = -1
        settings.trigger_label = cond_var.get()
        settings.address_text = addr_var.get()
        settings.data_text = data_var.get()
        return settings

    def refresh_start_btn():
        """Live capture needs 連線 first; offline always runnable."""
        live = source_var.get() == "live"
        ok = (not live) or state["machine"].can_measure("live")
        start_btn.config(state="normal" if ok else "disabled")
        if live and not ok:
            status_label.config(
                text="即時擷取前請先選擇儀器並按下「連線」")
        elif status_label.cget("text").startswith("即時擷取前"):
            status_label.config(text="")

    def start_measurement():
        collect_settings()
        errors = settings.validate()
        if errors:
            messagebox.showerror("無法開始量測", "\n".join(errors))
            return
        try:
            state["machine"].begin_measure(settings.source)
        except ValueError as e:
            messagebox.showerror("無法開始量測", str(e))
            return
        state["force_disconnected"] = False
        status_label.config(text="量測中…")
        start_btn.config(state="disabled")

        def done(value, error):
            state["machine"].end_measure()
            refresh_conn_widgets()
            refresh_start_btn()
            if error is not None:
                status_label.config(text="")
                if state["force_disconnected"]:
                    state["force_disconnected"] = False
                    return  # user-forced 中斷, not a failure
                # Decode 建表失敗 happens after the measurement
                # outputs are saved — title must not claim the
                # measurement itself failed.
                title = ("Decode 建表失敗"
                         if isinstance(error,
                                       DecodeTableBuildError)
                         else "量測失敗")
                messagebox.showerror(title, str(error))
                return
            status_label.config(text="")
            show_results(value)
        if settings.source == "live":
            sess = state["session"]
            run_async(lambda: run_live_measurement(
                settings, session=sess), done)
        else:
            run_async(lambda: run_offline_measurement(settings),
                      done)

    start_btn = ttk.Button(page_settings, text="開始量測",
                           command=start_measurement)
    start_btn.grid(row=3, column=1, sticky="e", pady=(10, 0))
    refresh_start_btn()

    # ---------- results page ----------
    left = ttk.Frame(page_results, width=420)
    left.pack(side="left", fill="y", padx=(0, 10))
    left.pack_propagate(False)
    right = ttk.Frame(page_results)
    right.pack(side="left", fill="both", expand=True)

    ttk.Button(left, text="← 返回設定",
               command=lambda: (page_results.pack_forget(),
                                page_settings.pack(
                                    fill="both", expand=True))
               ).pack(anchor="w")
    counts_label = ttk.Label(left, text="", font=("", 13, "bold"))
    counts_label.pack(anchor="w", pady=(10, 4))
    setup_label = ttk.Label(left, text="", justify="left")
    setup_label.pack(anchor="w")
    nav_row = ttk.Frame(left)
    nav_row.pack(anchor="w", pady=(12, 0))
    ttk.Label(nav_row, text="實例導覽：").pack(side="left")
    inst_label = ttk.Label(nav_row, text="—")
    detail_label = ttk.Label(left, text="", justify="left",
                             wraplength=400)
    detail_label.pack(anchor="w", pady=(12, 0), fill="x")

    zoom_row = ttk.Frame(right)
    zoom_row.pack(fill="x")
    ttk.Label(zoom_row, text="波形預覽").pack(side="left")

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
                row["item"], inst, full_lo, full_hi)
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

    ttk.Button(zoom_row, text="放大 Zoom in",
               command=lambda: set_zoom(True)).pack(side="right")
    ttk.Button(zoom_row, text="全視窗",
               command=lambda: set_zoom(False)).pack(
        side="right", padx=(0, 8))
    # Horizontal scale (the project owner 2026-12-14: 比照網頁版右上
    # 「水平刻度 - 滑桿 + 2 µs/div 重設」).
    scale_steps = gui_model.scale_steps_us_per_div()
    scale_var = tk.IntVar(value=0)
    ttk.Button(zoom_row, text="重設",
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
    ttk.Label(zoom_row, text="水平刻度").pack(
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

    # Draggable splitter (the project owner 2026-12-14 17:40): waveform
    # preview vs results table share the right column; drag the
    # sash down/up to resize the preview.
    split = ttk.Panedwindow(right, orient="vertical")
    split.pack(fill="both", expand=True, pady=(4, 0))
    wave_pane = ttk.Frame(split)
    table_pane = ttk.Frame(split)
    split.add(wave_pane, weight=1)
    split.add(table_pane, weight=1)
    canvas = tk.Canvas(wave_pane, height=336, bg="white",
                       highlightthickness=1,
                       highlightbackground="#cccccc",
                       cursor="fleur")
    # Decode 搜尋 drawer (proposal A, the project owner 2026-12-16): directly
    # under the waveform preview, default COLLAPSED so the 30/70
    # one-page layout and Figure 38 order are unchanged; expanding
    # takes height from the preview pane only (drag the splitter
    # for more). Search is the existing backend decode_table.search
    # (D-5, AND over tokens, empty query = all rows), live on each
    # keystroke; clicking a hit jumps the preview to that packet.
    decode_drawer = ttk.Frame(wave_pane)
    decode_drawer.pack(side="bottom", fill="x", pady=(4, 0))
    canvas.pack(fill="both", expand=True)
    decode_bar = ttk.Frame(decode_drawer)
    decode_bar.pack(fill="x")
    decode_toggle_btn = ttk.Button(decode_bar, text="▸ Decode 搜尋")
    decode_toggle_btn.pack(side="left")
    decode_count_label = ttk.Label(decode_bar, text="")
    decode_count_label.pack(side="left", padx=(8, 0))
    decode_body = ttk.Frame(decode_drawer)
    # body packed only while expanded (set_decode_drawer)
    decode_search_row = ttk.Frame(decode_body)
    decode_search_row.pack(fill="x", pady=(4, 4))
    ttk.Label(decode_search_row, text="搜尋：").pack(side="left")
    decode_search_var = tk.StringVar()
    decode_search_entry = ttk.Entry(
        decode_search_row, textvariable=decode_search_var, width=28)
    decode_search_entry.pack(side="left")
    ttk.Button(decode_search_row, text="清除",
               command=lambda: decode_search_var.set("")
               ).pack(side="left", padx=(6, 0))
    ttk.Label(decode_search_row,
              text="例：50 nack、79、3E（空白顯示全部，點列跳到該封包）"
              ).pack(side="left", padx=(10, 0))
    decode_list_frame = ttk.Frame(decode_body)
    decode_list_frame.pack(fill="both", expand=True)
    decode_columns = [c for c, _h in gui_model.DECODE_DRAWER_COLUMNS]
    decode_tree = ttk.Treeview(decode_list_frame,
                               columns=decode_columns,
                               show="headings", height=5)
    decode_widths = {"packet": 48, "time": 112, "address": 76,
                     "rw": 52, "data": 330, "ack": 250}
    for col, heading in gui_model.DECODE_DRAWER_COLUMNS:
        decode_tree.heading(col, text=heading)
        decode_tree.column(
            col, width=decode_widths[col],
            stretch=(col == "data"),
            anchor="w" if col in ("data", "ack") else "center")
    decode_yscroll = ttk.Scrollbar(decode_list_frame,
                                   orient="vertical",
                                   command=decode_tree.yview)
    decode_xscroll = ttk.Scrollbar(decode_list_frame,
                                   orient="horizontal",
                                   command=decode_tree.xview)
    decode_tree.config(yscrollcommand=decode_yscroll.set,
                       xscrollcommand=decode_xscroll.set)
    decode_tree.grid(row=0, column=0, sticky="nsew")
    decode_yscroll.grid(row=0, column=1, sticky="ns")
    decode_xscroll.grid(row=1, column=0, sticky="ew")
    decode_list_frame.columnconfigure(0, weight=1)
    decode_list_frame.rowconfigure(0, weight=1)
    decode_row_by_iid = {}

    def refresh_decode_drawer():
        """Re-run the backend search and refill the hit list.
        All hits are inserted (Tek001: 311 rows — a Treeview
        refill of that size is well under a frame; no paging)."""
        import decode_table
        rows = state["decode_rows"]
        query = decode_search_var.get()
        hits = decode_table.search(rows, query)
        state["decode_hits"] = hits
        decode_tree.delete(*decode_tree.get_children())
        decode_row_by_iid.clear()
        for hit in hits:
            iid = decode_tree.insert(
                "", "end",
                values=gui_model.format_decode_row(hit))
            decode_row_by_iid[iid] = hit
        decode_count_label.config(
            text=gui_model.decode_count_text(
                len(hits), len(rows), query))

    def set_decode_drawer(expanded):
        state["decode_expanded"] = bool(expanded)
        if expanded:
            decode_body.pack(fill="both", expand=True)
            decode_toggle_btn.config(text="▾ Decode 搜尋")
            decode_search_entry.focus_set()
        else:
            decode_body.pack_forget()
            decode_toggle_btn.config(text="▸ Decode 搜尋")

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

    decode_tree.bind("<<TreeviewSelect>>", on_decode_select)
    # Double-click re-jumps even when the row is already selected
    # (selection event alone would not fire again after a pan).
    decode_tree.bind("<Double-1>", on_decode_select)
    columns = ("item", "parameter", "mode", "min", "max", "value",
               "margin", "unit", "pass")
    headings = {"item": "Item", "parameter": "Parameter",
                "mode": "Mode", "min": "Min", "max": "Max",
                "value": "Measurement value", "margin": "Margin",
                "unit": "Unit", "pass": "Pass/Fail"}
    tree = ttk.Treeview(table_pane, columns=columns,
                        show="tree headings", height=17)
    tree.column("#0", width=28, stretch=False)
    # Widths sized to the longest content so nothing truncates
    # (the project owner screenshot 2026-12-14: Parameter text and the
    # "Measurement value" heading were clipped). Longest
    # parameter is 48 chars (tBUF); heading needs ~150 px.
    widths = {"item": 88, "parameter": 362, "mode": 44,
              "min": 62, "max": 62, "value": 142, "margin": 76,
              "unit": 40, "pass": 68}
    for col in columns:
        tree.heading(col, text=headings[col])
        tree.column(col, width=widths[col], stretch=False,
                    anchor="w" if col == "parameter" else "center")
    tree.tag_configure("fail", foreground="#c00000")
    tree.tag_configure("pass", foreground="#0a7a28")
    tree.pack(fill="both", expand=True)

    def draw_preview(inst=None):
        """Waveform preview, top to bottom (the project owner 2026-12-15):
        SDA trace, SCL trace (UM10204 Figure 38 order), then the
        protocol-decode band at the BOTTOM (START/Sr/STOP flags,
        address+data byte boxes, ACK/NACK — density tiered in
        gui_model.decode_marks), with
        VIL/VIH lines, and the selected instance's Figure 38
        anchors marked ON the threshold crossing (dot + label,
        e.g. "SCL ↑ 0.3×VDD", the project owner 2026-12-14). View window from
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
        vmax = vdd * 1.15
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
            return tops[line] + (lane_h - 14) * (1 - v / vmax)

        # Graticule: 10 horizontal divisions.
        for i in range(gui_model.H_DIVS + 1):
            x = 46 + (w - 102) * i / gui_model.H_DIVS
            canvas.create_line(x, plot_top, x, band_top,
                               fill="#eeeeee")
        # Measured interval shading behind the traces.
        anchors = (gui_model.anchor_points(row["item"], inst)
                   if inst is not None and row else [])
        anchor_ts = [a["t_us"] for a in anchors
                     if view_lo <= a["t_us"] <= view_hi]
        if len(anchor_ts) == 2 and anchor_ts[1] > anchor_ts[0]:
            canvas.create_rectangle(
                x_of(anchor_ts[0]), plot_top, x_of(anchor_ts[1]),
                band_top, fill="#fdeef4", outline="")
        # Decode band at the bottom, below SDA/SCL (the project owner
        # 2026-12-15 14:51).
        canvas.create_text(8, band_top + band_h / 2, text="解碼",
                           anchor="w",
                           fill="#555555", font=("", 9))
        marks = gui_model.decode_marks(
            result["detail"], view_lo, view_hi, w - 102)
        for m in marks:
            x = x_of(m["t_us"])
            if m["kind"] in ("addr", "data"):
                x1 = x_of(m["t_end_us"])
                fill = "#dbe7fb" if m["kind"] == "addr" else "#e8f5e9"
                canvas.create_rectangle(
                    x, band_top + 6, max(x1, x + 2),
                    band_top + band_h - 6,
                    fill=fill, outline="#9db8dd")
                if m.get("show_label"):
                    canvas.create_text(
                        (x + x1) / 2, band_top + band_h / 2,
                        text=m["label"],
                        font=("", 9, "bold"
                              if m["kind"] == "addr" else "normal"),
                        fill="#20406e")
            elif m["kind"] in ("start", "sr", "stop"):
                color = "#0a7a28" if m["kind"] != "stop" \
                    else "#c00000"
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
                canvas.create_text(
                    x, band_top + band_h - 2, text=m["label"],
                    anchor="s",
                    fill="#0a7a28" if m["kind"] == "ack"
                    else "#c00000", font=("", 8, "bold"))
        # Traces + threshold lines.
        # Figure 38 order: SDA lane above SCL (gui_model.LANE_ORDER).
        lane_spec = {"SDA": (3, 4, "#c05020"),
                     "SCL": (1, 2, "#2050c0")}
        for line in gui_model.LANE_ORDER:
            lo_i, hi_i, color = lane_spec[line]
            top = tops[line]
            canvas.create_text(8, top + lane_h / 2, text=line,
                               anchor="w")
            for frac, label in ((0.7, "VIH"), (0.3, "VIL")):
                y = y_of(frac * vdd, line)
                canvas.create_line(46, y, w - 56, y, fill="#bbbbbb",
                                   dash=(3, 3))
                canvas.create_text(w - 52, y, text=label,
                                   anchor="w", fill="#888888",
                                   font=("", 8))
            pts = []
            for bucket in preview:
                x = x_of(bucket[0])
                pts += [x, y_of(bucket[hi_i], line)]
                if bucket[lo_i] != bucket[hi_i]:
                    pts += [x, y_of(bucket[lo_i], line)]
            if len(pts) >= 4:
                canvas.create_line(*pts, fill=color)
        # Anchors ON the VIH/VIL crossing: dot + label.
        if inst is not None and anchors:
            import numpy as np
            t_arr = result["t"]
            for a in anchors:
                if not view_lo <= a["t_us"] <= view_hi:
                    continue
                frac = a["frac"]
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
                                   fill="#c00060", dash=(2, 2))
                canvas.create_oval(x - 4, y - 4, x + 4, y + 4,
                                   fill="#c00060", outline="white")
                # Label beside the dot, kept inside the plot.
                anchor_side = "w" if x < w - 190 else "e"
                canvas.create_text(
                    x + (8 if anchor_side == "w" else -8), y,
                    text=a["label"], anchor=anchor_side,
                    fill="#c00060", font=("", 9, "bold"))
            if len(anchor_ts) == 2 and row:
                xm = (x_of(anchor_ts[0]) + x_of(anchor_ts[1])) / 2
                canvas.create_line(x_of(anchor_ts[0]), plot_top + 4,
                                   x_of(anchor_ts[1]), plot_top + 4,
                                   fill="#c00060", arrow="both")
                canvas.create_text(
                    xm, plot_top + 8, anchor="n", fill="#c00060",
                    font=("", 10, "bold"),
                    text="%s = %s %s" % (
                        row["label"],
                        gui_model._fmt(inst["value"], row["unit"]),
                        row["unit"]))
        canvas.create_text(
            w - 20, h - 12, anchor="e",
            text="%.3f – %.3f µs%s" % (
                view_lo, view_hi,
                "（放大）" if state["view"] else ""))

    # Drag-pan (the project owner 2026-12-14 17:40): press-drag on the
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
        state["selected"] = row
        state["instance_idx"] = 0
        instances = row["instances"]
        for i, inst in enumerate(instances):
            if inst.get("worst"):
                state["instance_idx"] = i
                break
        lines = ["選中項目：%s" % row["label"],
                 "量測值：%s %s（%s）" % (row["value"], row["unit"],
                                         row["pass_text"])]
        if row["fail_reason"]:
            lines.append("FAIL 原因：%s" % row["fail_reason"])
        if row["na_prompt"]:
            lines.append(row["na_prompt"])
        if row["n"] is not None:
            lines.append("實例數：%d" % row["n"])
        detail_label.config(text="\n".join(lines))
        update_instance_nav()

    def update_instance_nav(follow_instance=True):
        row = state["selected"]
        if not row or not row["instances"]:
            inst_label.config(text="—")
            draw_preview()
            return
        idx = state["instance_idx"] % len(row["instances"])
        state["instance_idx"] = idx
        inst = row["instances"][idx]
        inst_label.config(
            text="%d / %d　%.3f µs" % (idx + 1,
                                       len(row["instances"]),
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

    ttk.Button(nav_row, text="上一筆",
               command=lambda: step_instance(-1)).pack(side="left")
    ttk.Button(nav_row, text="下一筆",
               command=lambda: step_instance(1)).pack(
        side="left", padx=(6, 0))
    inst_label.pack(side="left", padx=(8, 0))

    row_by_iid = {}

    def on_tree_select(_event=None):
        selection = tree.selection()
        if selection and selection[0] in row_by_iid:
            show_row_detail(row_by_iid[selection[0]])
    tree.bind("<<TreeviewSelect>>", on_tree_select)

    def export_csv():
        result = state["result"]
        if not result:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV", "*.csv")],
            initialfile=os.path.basename(result["csv"]))
        if path:
            shutil.copyfile(result["csv"], path)

    def export_png():
        result = state["result"]
        if not result:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".png", filetypes=[("PNG", "*.png")],
            initialfile="%s_waveform.png" % result["name"])
        if not path:
            return
        import cursors
        zooms = cursors.worst_zoom_pngs(
            result["t"], result["scl"], result["sda"], settings.vdd,
            result["results"], result["detail"],
            os.path.dirname(path) or ".",
            os.path.splitext(os.path.basename(path))[0]
            .replace("_waveform", ""))
        messagebox.showinfo(
            "匯出完成", "波形圖已匯出至 %s（共 %d 張）"
            % (os.path.dirname(path) or ".", len(zooms)))

    export_row = ttk.Frame(left)
    export_row.pack(anchor="w", pady=(16, 0))
    ttk.Button(export_row, text="匯出 CSV",
               command=export_csv).pack(side="left")
    ttk.Button(export_row, text="匯出波形 PNG",
               command=export_png).pack(side="left", padx=(8, 0))

    def show_results(result):
        state["result"] = result
        state["view"] = None
        state["us_per_div"] = None
        state["zoom"] = False
        # Decode drawer: new result starts collapsed with an
        # empty query (all rows) — proposal A default.
        state["decode_rows"] = result.get("decode_table") or []
        state["decode_selected"] = None
        set_decode_drawer(False)
        if decode_search_var.get():
            decode_search_var.set("")  # trace refreshes the list
        else:
            refresh_decode_drawer()
        rows = gui_model.result_rows(result["results"],
                                     result["items"],
                                     settings.mode)
        state["rows"] = rows
        n_pass, n_fail, n_na = gui_model.counts(rows)
        counts_label.config(
            text="%d Pass／%d Fail／%d n/a（13 核心項）"
                 % (n_pass, n_fail, n_na))
        setup_label.config(
            text="\n".join(settings.summary_lines()))
        tree.delete(*tree.get_children())
        row_by_iid.clear()
        for row in rows:
            iid = tree.insert(
                "", "end", text="",
                values=(row["label"], row["parameter"], row["mode"],
                        row["min"], row["max"], row["value"],
                        row["margin"], row["unit"], row["pass_text"]),
                tags=("fail" if row["pass"] is False else
                      "pass" if row["pass"] else "",),
                open=False)
            row_by_iid[iid] = row
            for child in row["children"]:
                ciid = tree.insert(
                    iid, "end", text="",
                    values=(child["label"], child["parameter"],
                            child["mode"], child["min"],
                            child["max"], child["value"],
                            child["margin"], child["unit"],
                            child["pass_text"]),
                    tags=("fail" if child["pass"] is False else
                          "pass" if child["pass"] else "",))
                row_by_iid[ciid] = child
        page_settings.pack_forget()
        page_results.pack(fill="both", expand=True)
        root.update_idletasks()
        first_fail = next((r for r in rows if r["pass"] is False),
                          rows[0] if rows else None)
        full_lo, full_hi = full_span()
        fit = gui_model.fit_us_per_div(full_hi - full_lo)
        steps = gui_model.scale_steps_us_per_div()
        scale_var.set(steps.index(fit))
        scale_label.config(text=gui_model.scale_label(fit))
        if first_fail:
            show_row_detail(first_fail)

    poll()
    if own_root:
        refresh_instruments()
        root.mainloop()
    return {"root": root, "state": state, "settings": settings,
            "show_results": show_results, "set_zoom": set_zoom,
            "show_row_detail": show_row_detail, "tree": tree,
            "canvas": canvas, "do_connect": do_connect,
            "do_disconnect": do_disconnect,
            "start_btn": start_btn, "conn_status": conn_status,
            "decode_tree": decode_tree,
            "decode_search_var": decode_search_var,
            "decode_count_label": decode_count_label,
            "decode_toggle_btn": decode_toggle_btn,
            "set_decode_drawer": set_decode_drawer,
            "refresh_decode_drawer": refresh_decode_drawer,
            "jump_to_decode_row": jump_to_decode_row}


if __name__ == "__main__":
    main()
