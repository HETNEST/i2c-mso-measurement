#!/usr/bin/env python3
"""Per-segment timing log (v37.5, Maintainer 2026-12-30).

Maintainer asked whether the program can be made much faster and
ruled: first add segment timing so the slow part on his PC is
measured, not guessed. This module is the single lightweight
recorder every GUI path feeds:

  * TimingRecorder collects named segments (perf_counter).
  * Each measurement appends one JSON line (kind, protocol,
    points, packets, total, segments) to a per-process session
    file ``output/timing_YYYYmmdd_HHMMSS.jsonl``; startup /
    discovery / connect / export events append their own lines
    to the same file, so Maintainer returns ONE file.
  * summary() renders the one-line status summary (total +
    slowest three segments) in the active language.

Timing is diagnostics for Maintainer/FAE use: it never enters the
HTML customer report (Maintainer 2026-12-23 ruling -- development
detail stays out of customer documents), never changes a
measurement value, and a timing-file write failure is swallowed
(timing must not break a measurement). The existing fetch
timing detail (acquisition live_meta["fetch"]["timing_s"])
stays where it was; the flow-level segments here wrap it.
"""
import contextlib
import json
import os
import threading
import time
from datetime import datetime

import i18n

# Segment name -> i18n label key. Keys are literals so the
# static i18n-key scan (tests/test_i18n_keys.py) verifies every
# label exists in both languages.
SEGMENT_LABEL_KEYS = {
    "startup": "gui_app.timing_seg_startup",
    "discovery": "gui_app.timing_seg_discovery",
    "manual_probe": "gui_app.timing_seg_manual_probe",
    "connect": "gui_app.timing_seg_connect",
    "scope_setup": "gui_app.timing_seg_scope_setup",
    "auto_set": "gui_app.timing_seg_auto_set",
    "reapply_setup": "gui_app.timing_seg_reapply_setup",
    "trigger_wait": "gui_app.timing_seg_trigger_wait",
    "fetch": "gui_app.timing_seg_fetch",
    "file_load": "gui_app.timing_seg_file_load",
    "level_normalize": "gui_app.timing_seg_level_normalize",
    "measure_core": "gui_app.timing_seg_measure_core",
    "write_outputs": "gui_app.timing_seg_write_outputs",
    "decode_build": "gui_app.timing_seg_decode_build",
    "preview_draw": "gui_app.timing_seg_preview_draw",
    "results_render": "gui_app.timing_seg_results_render",
    "export_csv": "gui_app.timing_seg_export_csv",
    "export_png": "gui_app.timing_seg_export_png",
    "export_html": "gui_app.timing_seg_export_html",
    "export_decode_csv": "gui_app.timing_seg_export_decode_csv",
}


def segment_label(name):
    key = SEGMENT_LABEL_KEYS.get(name)
    return i18n.t(key) if key else name


class TimingRecorder:
    """Ordered named segments for one operation."""

    def __init__(self):
        self.segments = []  # [{"name": str, "seconds": float}]

    def add(self, name, seconds):
        self.segments.append(
            {"name": name, "seconds": round(float(seconds), 6)})
        return self

    def extend(self, segments):
        for seg in segments or []:
            self.add(seg["name"], seg["seconds"])
        return self

    @contextlib.contextmanager
    def segment(self, name):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.add(name, time.perf_counter() - t0)

    @property
    def total_s(self):
        return sum(s["seconds"] for s in self.segments)

    def slowest(self, n=3):
        return sorted(self.segments,
                      key=lambda s: s["seconds"],
                      reverse=True)[:n]

    def summary(self):
        """One line: total + slowest three, active language."""
        top = ", ".join(
            "%s %.2f s" % (segment_label(s["name"]), s["seconds"])
            for s in self.slowest(3))
        return i18n.t("gui_app.timing_summary") % (
            self.total_s, top)

    def to_dict(self):
        return {"total_s": round(self.total_s, 6),
                "segments": list(self.segments)}


# ------------------------------------------------------- session file
_lock = threading.Lock()
_session_path = None


def session_timing_path(outdir):
    """The one timing file for this process (created lazily)."""
    global _session_path
    with _lock:
        if _session_path is None:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            _session_path = os.path.join(
                outdir, "timing_%s.jsonl" % stamp)
        return _session_path


def reset_session_path():
    """Tests only: forget the session file path."""
    global _session_path
    with _lock:
        _session_path = None


def append_record(outdir, record):
    """Append one JSON line to the session timing file.

    Returns the file path, or None on any IO failure -- timing
    diagnostics never break the operation they measure."""
    try:
        path = session_timing_path(outdir)
        os.makedirs(os.path.dirname(path) or outdir,
                    exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with _lock:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return path
    except Exception:
        return None


def record_event(outdir, kind, seconds, **meta):
    """One non-measurement event (startup/discovery/connect/
    export) as its own line."""
    record = {"timestamp": datetime.now().astimezone().isoformat(
                  timespec="seconds"),
              "kind": kind,
              "total_s": round(float(seconds), 6),
              "segments": [{"name": kind,
                            "seconds": round(float(seconds), 6)}]}
    record.update(meta)
    return append_record(outdir, record)


def record_measurement(outdir, kind, recorder, protocol=None,
                       points=None, packets=None, **meta):
    """One measurement (live/offline) with all its segments."""
    record = {"timestamp": datetime.now().astimezone().isoformat(
                  timespec="seconds"),
              "kind": kind,
              "protocol": protocol,
              "points": points,
              "packets": packets}
    record.update(recorder.to_dict())
    record.update(meta)
    return append_record(outdir, record)
