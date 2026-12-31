#!/usr/bin/env python3
"""v31 tests (Developer, 2026-12-23): MSO24 v30 acceptance fixes.

1. Waveform voltage axes over screen: the HTML report's SDA
   trace ran -0.45..5.7 V (live_S1_20261223_124841) and was
   clipped top and bottom by fixed axis ranges (HTML overview
   -0.5..vdd*1.15, phase1 PNGs -0.5..5.6, GUI preview
   0..vdd*1.15). Every waveform view now derives its voltage
   limits from the actual data plus margin
   (i2c_phase1.voltage_axis_limits, shared via gui_model);
   VIL/VIH dashed lines and Figure 38 lane order unchanged.
   Display only -- measurement values untouched.

2. LAN connect crushed the settings page's right column: the
   HiSLIP->VXI-11 fallback status text is long, conn_status
   had no wraplength, so column 0's requested width ballooned
   and 波形來源/觸發設定 were squeezed off screen (looking
   greyed out; controls were enabled). Long labels now wrap
   to their card and the two columns are uniform halves. The
   GUI test below fakes the LAN fallback connect and asserts
   the trigger controls are enabled AND on screen; it skips
   when no display is available (headless suite), and runs
   under Xvfb / on Maintainer' PC.
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
_GOAL = os.path.dirname(_PHASE2)
sys.path.insert(0, _PHASE2)
sys.path.insert(0, os.path.join(_GOAL, "phase1"))

import i2c_phase1 as p1
import gui_model

# Maintainer' MSO24 SDA extremes from the v30 HTML report.
SDA_LO, SDA_HI = -0.45, 5.7


def _synthetic(sda_lo=SDA_LO, sda_hi=SDA_HI, n=4000):
    """SCL clean 0..5 V; SDA swinging sda_lo..sda_hi."""
    t = np.arange(n) * 0.8e-9
    phase = (np.arange(n) // 200) % 2
    scl = np.where(phase, 5.0, 0.0)
    sda = np.where(phase, sda_hi, sda_lo)
    return t, scl, sda


def _capture_fig_ylims(render):
    """Run a plot_* / render_* callable with savefig patched
    out; return [(ylabel, ylim), ...] of the saved figure."""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    captured = []

    def fake_savefig(self, *args, **kwargs):
        captured.append([(ax.get_ylabel(), ax.get_ylim())
                         for ax in self.axes])
    with mock.patch.object(Figure, "savefig", fake_savefig):
        render()
    return captured[0]


class TestVoltageAxisLimits(unittest.TestCase):
    def test_mso24_sda_range_covered_with_margin(self):
        lo, hi = p1.voltage_axis_limits(
            SDA_LO, SDA_HI, vdd=5.0, thresholds=(1.5, 3.5))
        self.assertLess(lo, SDA_LO)
        self.assertGreater(hi, SDA_HI)
        # Margin is real headroom, not a hairline.
        self.assertLessEqual(lo, SDA_LO - 0.3)
        self.assertGreaterEqual(hi, SDA_HI + 0.3)

    def test_normal_5v_lane_keeps_familiar_range(self):
        lo, hi = p1.voltage_axis_limits(
            0.0, 5.0, vdd=5.0, thresholds=(1.5, 3.5))
        self.assertAlmostEqual(lo, -0.5, places=6)
        self.assertAlmostEqual(hi, 5.5, places=6)

    def test_3v3_bus_not_stretched_to_5v(self):
        lo, hi = p1.voltage_axis_limits(
            0.0, 3.3, vdd=3.3, thresholds=(0.99, 2.31))
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 3.3)
        self.assertLess(hi, 4.0)

    def test_flat_low_lane_still_shows_thresholds_and_vdd(self):
        # Worst-zoom window where SCL sits at 0 the whole time:
        # axis must still contain VIL/VIH and VDD context.
        lo, hi = p1.voltage_axis_limits(
            0.0, 0.05, vdd=5.0, thresholds=(1.5, 3.5))
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 5.0)

    def test_gui_model_shares_the_same_rule(self):
        self.assertIs(gui_model.voltage_axis_limits,
                      p1.voltage_axis_limits)
        _t, scl, sda = _synthetic()
        lims = gui_model.preview_voltage_limits(scl, sda, 5.0)
        self.assertLess(lims["SDA"][0], SDA_LO)
        self.assertGreater(lims["SDA"][1], SDA_HI)
        self.assertLess(lims["SCL"][0], 0.0)
        self.assertGreater(lims["SCL"][1], 5.0)


class TestFig38PngAxes(unittest.TestCase):
    def test_axes_cover_sda_extremes_sda_over_scl(self):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        _t, scl, sda = _synthetic()
        lanes = p1._lane_config(p1.registry(), 5.0)
        fig, axes = p1._fig38_axes(
            plt, "t", lanes,
            data_by_role={"SCL": scl, "SDA": sda}, vdd=5.0)
        try:
            ax_sda, ax_scl = axes
            self.assertEqual(ax_sda.get_ylabel(), "SDA (V)")
            self.assertEqual(ax_scl.get_ylabel(), "SCL (V)")
            lo, hi = ax_sda.get_ylim()
            self.assertLess(lo, SDA_LO)
            self.assertGreater(hi, SDA_HI)
            lo, hi = ax_scl.get_ylim()
            self.assertLess(lo, 0.0)
            self.assertGreater(hi, 5.0)
        finally:
            plt.close(fig)

    def test_worst_zoom_ylim_covers_data(self):
        t, scl, sda = _synthetic()
        wc = {"time_us": 1.6, "t_lo_us": 1.5, "t_hi_us": 1.7,
              "line": "SDA", "value": 229.8, "margin": 70.2,
              "median": 191.4}
        res = {"min_lim": 20.0, "max_lim": 300.0}
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "zoom.png")
            ylims = _capture_fig_ylims(lambda: p1.plot_worst_zoom(
                t, scl, sda, 5.0, "tr", wc, res, out, "zoom"))
        by_label = dict(ylims)
        lo, hi = by_label["SDA (V)"]
        self.assertLess(lo, SDA_LO)
        self.assertGreater(hi, SDA_HI)

    def test_overview_png_ylim_covers_data(self):
        import gui_app
        t, scl, sda = _synthetic()
        result = {"t": t, "scl": scl, "sda": sda,
                  "detail": {"starts_us": [], "stops_us": [],
                             "worst_cases": {}}}
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "overview.png")
            ylims = _capture_fig_ylims(
                lambda: gui_app.render_overview_png(
                    result, 5.0, out))
        # Figure 38 order: SDA lane first, SCL second.
        self.assertEqual([y[0] for y in ylims[:2]],
                         ["SDA (V)", "SCL (V)"])
        lo, hi = ylims[0][1]
        self.assertLess(lo, SDA_LO)
        self.assertGreater(hi, SDA_HI)
        lo, hi = ylims[1][1]
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 5.0)

    def test_no_fixed_voltage_axis_left_in_plot_code(self):
        for path in (os.path.join(_GOAL, "phase1",
                                  "i2c_phase1.py"),
                     os.path.join(_PHASE2, "gui_app.py")):
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn("set_ylim(-0.5", src, path)
            self.assertNotIn("vdd * 1.15", src, path)


class TestLanFallbackGui(unittest.TestCase):
    """Fake LAN (HiSLIP fails -> VXI-11 fallback) connect:
    trigger controls enabled and the right column on screen."""

    def test_lan_fallback_keeps_trigger_controls_usable(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:  # no display: headless suite
            self.skipTest("no display for tkinter: %s" % e)
        self.addCleanup(root.destroy)
        import discovery
        import gui_app
        import live_session

        handles = gui_app.main(root)
        root.update_idletasks()
        root.update()

        fallback_reason = (
            "HiSLIP (TCPIP0::192.0.2.11::hislip0::INSTR) "
            "failed: VisaIOError: VI_ERROR_INP_PROT_VIOL "
            "(-1073807305): Device reported an input protocol "
            "error during transfer. | HiSLIP 1.0（明文）連不上，"
            "已改用 VXI-11")
        conn_info = {
            "actual_resource":
                "TCPIP0::192.0.2.11::inst0::INSTR",
            "interface": "LAN", "fallback": True,
            "fallback_reason": fallback_reason}

        class _Sess(object):
            def close(self):
                pass

        handles["settings"].resource = conn_info[
            "actual_resource"]
        with mock.patch.object(
                discovery, "connect_candidates",
                return_value=([conn_info["actual_resource"]],
                              False)), \
                mock.patch.object(
                    live_session, "connect_with_fallback",
                    return_value=(
                        _Sess(),
                        "TEKTRONIX,MSO24,C000001,CF:91.1CT "
                        "FV:2.30.14-release.140",
                        conn_info)):
            handles["do_connect"]()
            # Async connect + 100 ms UI poll: pump until the
            # state machine reports connected (bounded).
            import time
            deadline = time.time() + 10
            while time.time() < deadline:
                root.update()
                if handles["state"]["machine"].state != \
                        "disconnected":
                    break
                time.sleep(0.02)
        root.update_idletasks()
        root.update()
        self.assertNotEqual(
            handles["state"]["machine"].state, "disconnected")
        # Fallback stated in full, not truncated away.
        self.assertIn("fallback",
                      handles["conn_status"].cget("text"))

        def walk(w, out):
            out.append(w)
            for c in w.winfo_children():
                walk(c, out)
            return out
        widgets = walk(root, [])

        def _safe_text(w):
            try:
                return str(w.cget("text"))
            except Exception:
                return None

        def by_text(text):
            return [w for w in widgets
                    if _safe_text(w) == text]

        # Right column cards keep a usable width on screen.
        for card in ("波形來源", "觸發設定"):
            found = by_text(card)
            self.assertTrue(found, card)
            w = found[0]
            self.assertGreaterEqual(w.winfo_width(), 400, card)
            self.assertLessEqual(
                w.winfo_rootx() + w.winfo_width(),
                root.winfo_rootx() + root.winfo_width() + 2,
                card)
        # Trigger condition controls enabled (live source),
        # same as a USB connect.
        for label in ("START", "STOP", "Addr+Data"):
            found = by_text(label)
            self.assertTrue(found, label)
            self.assertEqual(str(found[0].cget("state")),
                             "normal", label)
            self.assertLess(
                found[0].winfo_rootx(), root.winfo_width(),
                label)


if __name__ == "__main__":
    unittest.main()

# --- Public-copy fixture guard (appended for GitHub snapshot) ---
# Large golden waveforms (i2c_ALL.csv/Tek000_ALL.csv) are not in the
# public copy; tests needing them skip instead of erroring.
def _public_fixture_guard():
    import unittest as _ut
    def wrap(fn):
        def inner(*a, **k):
            try:
                return fn(*a, **k)
            except FileNotFoundError as e:
                if any(s in str(e) for s in ("example_waveforms",
                        "event_table", "phase1/output", "output/real",
                        "output/tek")):
                    raise _ut.SkipTest("golden fixture not in public copy")
                raise
        return inner
    for _obj in list(globals().values()):
        if isinstance(_obj, type) and issubclass(_obj, _ut.TestCase):
            for _name in list(vars(_obj)):
                if _name.startswith("test_") or _name in ("setUp", "setUpClass"):
                    _fn = vars(_obj)[_name]
                    if isinstance(_fn, classmethod):
                        setattr(_obj, _name, classmethod(wrap(_fn.__func__)))
                    elif callable(_fn):
                        setattr(_obj, _name, wrap(_fn))
_public_fixture_guard()
