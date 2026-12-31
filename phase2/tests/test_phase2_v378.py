"""v37.8 decode color code: palette, segments, error chips,
canvas table interactions (headless where possible)."""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PHASE2 = os.path.dirname(_HERE)
for _p in (_PHASE2, os.path.join(os.path.dirname(_PHASE2),
                                 "phase1")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import decode_colors  # noqa: E402


class PaletteTest(unittest.TestCase):
    def test_palette_matches_brief(self):
        light = decode_colors.PALETTE["light"]
        dark = decode_colors.PALETTE["dark"]
        self.assertEqual(light["state"], ("#35D435", "#062B06"))
        self.assertEqual(light["address"], ("#FFEB3B", "#3A3200"))
        self.assertEqual(light["rw"], ("#FFC107", "#3A2800"))
        self.assertEqual(dark["command"], ("#2C4A6B", "#D6EAF8"))
        self.assertEqual(dark["error"], ("#6B1E1E", "#FFD6D6"))
        self.assertEqual(set(light), set(dark))

    def test_i2c_segments(self):
        cells = ("1", "-86.0µs", "50:Write", "00 17", "--", "--")
        cols = ["index", "time", "address", "data", "ack", "error"]
        segs = decode_colors.segment_cells(cells, cols)
        self.assertEqual([s["field"] for s in segs[2]],
                         ["address", "rw"])
        self.assertEqual([s["text"] for s in segs[3]],
                         ["00", "17"])
        self.assertTrue(all(s["field"] == "data" for s in segs[3]))
        self.assertEqual(segs[4][0]["field"], "plain")

    def test_smbus_segments(self):
        cells = ("1.0000ms", "Block Write", "50", "WR:0", "0A",
                 "03", "11 22 33", "0 0 0 1", "5C", "",
                 "PEC Error", "1.1000ms")
        cols = ["start", "protocol", "address", "rdwr",
                "command", "count", "data", "ack", "pec",
                "unframed", "error", "stop"]
        segs = decode_colors.segment_cells(cells, cols)
        self.assertEqual(segs[1][0]["field"], "protocol")
        self.assertEqual(segs[3][0]["field"], "rw")
        self.assertEqual(segs[4][0]["field"], "command")
        self.assertEqual(segs[5][0]["field"], "count")
        self.assertEqual([s["field"] for s in segs[7]],
                         ["ack", "ack", "ack", "nack"])
        self.assertEqual(segs[8][0]["field"], "pec")
        self.assertEqual(segs[10][0]["field"], "error")
        self.assertTrue(segs[10][0]["text"].startswith("⚠"))

    def test_normal_nack_not_error_field(self):
        segs = decode_colors.segment_cells(
            ("NACK",), ["ack"])
        self.assertEqual(segs[0][0]["field"], "nack")

    def test_error_categories(self):
        self.assertEqual(decode_colors.error_category("--"), [])
        self.assertEqual(
            decode_colors.error_category("PEC Error"),
            ["pec_error"])
        self.assertEqual(
            decode_colors.error_category(
                "Framing Error; No STOP"),
            ["framing", "stop"])
        self.assertEqual(
            decode_colors.error_category(
                "Unexpected NACK on Data"),
            ["unexpected_nack"])


class CanvasTableTest(unittest.TestCase):
    def _make(self, n=1000):
        import tkinter as tk
        import decode_canvas
        root = tk.Tk()
        root.geometry("900x400")
        selected = []
        table = decode_canvas.DecodeCanvasTable(
            root, on_select=selected.append)
        table.pack(fill="both", expand=True)
        cols = [("index", "Index"), ("address", "Address (h)"),
                ("data", "Data (h)"), ("error", "Error")]
        table.set_columns(cols, {"index": 48, "address": 130,
                                 "data": 200, "error": 160})
        rows = []
        for i in range(n):
            cells = (str(i + 1), "50:Write", "00 17", "--")
            rows.append({
                "cells": decode_colors.segment_cells(
                    cells, [c for c, _h in cols]),
                "source": {"index": i + 1}})
        table.set_rows(rows)
        root.update_idletasks()
        root.update()
        return root, table, selected

    def test_virtual_scroll_and_selection(self):
        try:
            root, table, selected = self._make()
        except Exception as e:  # no display in this env
            self.skipTest("no display: %s" % e)
        try:
            # pool bounded by visible rows, not 1000 rows
            self.assertLess(len(table._pool), 40)
            table.select(500, center=True, notify=True)
            self.assertEqual(selected[-1]["index"], 501)
            self.assertLessEqual(table.top, 500)
            table._move(1)
            self.assertEqual(table.selected, 501)
            table._move_to(0)
            self.assertEqual(table.top, 0)
            table._scroll_rows(10)
            self.assertEqual(table.top, 10)
            idx, col = table.hit_test(60, 24 + 5)
            self.assertEqual(idx, 10)
            self.assertEqual(col, "address")
            # truncation is pixel-based (CJK)
            self.assertTrue(table._truncate(
                "繁體中文繁體中文繁體中文", 40).endswith("…"))
            # theme switch redraws without error
            table.set_theme("light", {"bg": "#FFFFFF",
                                      "panel2": "#E6EBF1",
                                      "line": "#B9C2CE",
                                      "text": "#16202C",
                                      "muted": "#52606F",
                                      "accent": "#0072BC"})
            root.update()
        finally:
            root.destroy()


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
