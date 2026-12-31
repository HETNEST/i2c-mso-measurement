#!/usr/bin/env python3
"""Canvas virtual-scrolling decode table (v37.8).

Maintainer ruling 2026-12-30: every row carries packet-field
segment backgrounds (decode_colors palette), which
ttk.Treeview cannot do (tags colour whole rows only). This
widget draws only the visible rows on one canvas and reuses
a fixed pool of canvas items (itemconfigure text/colour/
coords); it never delete/creates items per frame and never
creates a widget per row, so 100k-row captures scroll
without the Treeview refill cost. Spike (2026-12-30, Xvfb,
100k synthetic SMBus rows): redraw median 5.96 ms, p95
6.99 ms -- under one 16 ms frame.

View-model is shared with the legacy Treeview path: callers
hand over display rows (segment cells + source row object);
search / only-errors filtering produces the display-index
list upstream. This widget owns scrolling, selection, hit
testing, column resize and truncation only.
"""
import tkinter as tk
import tkinter.font as tkfont

import decode_colors

ROW_H = 22
HEADER_H = 24
PAD = 4
SEG_GAP = 3


class DecodeCanvasTable(tk.Frame):
    def __init__(self, parent, on_select=None, font_family="Consolas"):
        super().__init__(parent)
        self.on_select = on_select
        self.font = tkfont.Font(family=font_family, size=10)
        self.font_bold = tkfont.Font(family=font_family, size=10,
                                     weight="bold")
        self.header_font = tkfont.Font(family=font_family, size=10,
                                       weight="bold")
        self.columns = []          # [(col_id, heading)]
        self.widths = []           # px per column
        self.rows = []             # [{cells, source}]
        self.top = 0               # first visible display index
        self.x_off = 0
        self.selected = None       # display index or None
        self.theme = "dark"
        self.colors = {"bg": "#202630", "panel2": "#262D39",
                       "line": "#3A4352", "text": "#E8ECF2",
                       "muted": "#96A0AF", "accent": "#00AEEF"}
        self._pool = []            # per visible row: slot list
        self._header_items = []
        self._sel_items = None
        self._drag_col = None
        self._measure_cache = {}
        self._slot_state = {}  # (row_slot, seg) -> last drawn

        self.canvas = tk.Canvas(self, highlightthickness=1,
                                highlightbackground=self.colors["line"],
                                bg=self.colors["bg"], takefocus=True)
        self.yscroll = tk.Scrollbar(self, orient="vertical",
                                    command=self._yview)
        self.xscroll = tk.Scrollbar(self, orient="horizontal",
                                    command=self._xview)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.yscroll.grid(row=0, column=1, sticky="ns")
        self.xscroll.grid(row=1, column=0, sticky="ew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        cv = self.canvas
        cv.bind("<Configure>", lambda _e: self.redraw())
        cv.bind("<Button-1>", self._on_click)
        cv.bind("<Double-1>", self._on_double)
        cv.bind("<B1-Motion>", self._on_drag)
        cv.bind("<ButtonRelease-1>", lambda _e: setattr(
            self, "_drag_col", None))
        cv.bind("<MouseWheel>", self._on_wheel)
        cv.bind("<Button-4>", lambda _e: self._scroll_rows(-3))
        cv.bind("<Button-5>", lambda _e: self._scroll_rows(3))
        cv.bind("<Shift-MouseWheel>", self._on_hwheel)
        for key, fn in (("<Up>", lambda: self._move(-1)),
                        ("<Down>", lambda: self._move(1)),
                        ("<Prior>", lambda: self._move(
                            -self._visible_count())),
                        ("<Next>", lambda: self._move(
                            self._visible_count())),
                        ("<Home>", lambda: self._move_to(0)),
                        ("<End>", lambda: self._move_to(
                            len(self.rows) - 1))):
            cv.bind(key, lambda _e, f=fn: f())

    # -------------------------------------------------- public API
    def set_theme(self, theme_name, colors):
        self.theme = theme_name if theme_name in (
            "dark", "light") else "dark"
        self.colors.update(colors)
        self.canvas.config(bg=self.colors["bg"],
                           highlightbackground=self.colors["line"])
        self.redraw()

    def set_columns(self, columns, widths):
        self.columns = list(columns)
        self.widths = [widths.get(c, 110) for c, _h in columns]
        self.x_off = 0
        self._rebuild_header()
        self.redraw()

    def set_rows(self, rows, keep_top=False):
        """rows: [{cells: segment_cells output, source: row}]"""
        self.rows = list(rows)
        if not keep_top:
            self.top = 0
            self.selected = None
        self.top = self._clamp_top(self.top)
        if self.selected is not None and not (
                0 <= self.selected < len(self.rows)):
            self.selected = None
        self.redraw()

    def select(self, index, center=False, notify=False):
        if not self.rows:
            self.selected = None
            self.redraw()
            return
        index = max(0, min(index, len(self.rows) - 1))
        self.selected = index
        vis = self._visible_count()
        if center:
            self.top = self._clamp_top(index - vis // 2)
        elif index < self.top:
            self.top = index
        elif index >= self.top + vis:
            self.top = self._clamp_top(index - vis + 1)
        self.redraw()
        if notify and self.on_select:
            self.on_select(self.rows[index]["source"])

    def selected_source(self):
        if self.selected is None or not self.rows:
            return None
        return self.rows[self.selected]["source"]

    # -------------------------------------------------- geometry
    def _visible_count(self):
        h = max(self.canvas.winfo_height(), HEADER_H + ROW_H)
        return max(1, (h - HEADER_H) // ROW_H)

    def _clamp_top(self, top):
        return max(0, min(top, max(0, len(self.rows)
                                   - self._visible_count())))

    def _total_width(self):
        return sum(self.widths)

    def _col_x(self):
        xs, x = [], -self.x_off
        for w in self.widths:
            xs.append(x)
            x += w
        return xs

    def hit_test(self, x, y):
        """(display_index, column_id) or (None, col/None).
        Header clicks return index None."""
        xs = self._col_x()
        col = None
        for i, cx in enumerate(xs):
            if cx <= x < cx + self.widths[i]:
                col = self.columns[i][0]
                break
        if y < HEADER_H:
            return None, col
        idx = self.top + (y - HEADER_H) // ROW_H
        if idx >= len(self.rows):
            return None, col
        return idx, col

    # -------------------------------------------------- scrolling
    def _scroll_rows(self, delta):
        self.top = self._clamp_top(self.top + delta)
        self.redraw()

    def _yview(self, *args):
        if args[0] == "moveto":
            self.top = self._clamp_top(
                int(float(args[1]) * len(self.rows)))
        elif args[0] == "scroll":
            n = int(args[1])
            self.top = self._clamp_top(self.top + (
                n * self._visible_count()
                if args[2] == "pages" else n))
        self.redraw()

    def _xview(self, *args):
        total = max(self._total_width(), 1)
        view_w = max(self.canvas.winfo_width(), 1)
        if args[0] == "moveto":
            self.x_off = int(float(args[1]) * total)
        elif args[0] == "scroll":
            self.x_off += int(args[1]) * 40
        self.x_off = max(0, min(self.x_off,
                                max(0, total - view_w)))
        self.redraw()

    def _on_wheel(self, event):
        steps = -int(event.delta / 120) if event.delta else 0
        if steps == 0:
            steps = -1 if event.delta > 0 else 1
        self._scroll_rows(steps * 3)

    def _on_hwheel(self, event):
        self.x_off += -int(event.delta / 120) * 40
        total = self._total_width()
        view_w = max(self.canvas.winfo_width(), 1)
        self.x_off = max(0, min(self.x_off,
                                max(0, total - view_w)))
        self.redraw()

    def _move(self, delta):
        if not self.rows:
            return
        cur = self.selected if self.selected is not None else 0
        self.select(cur + delta, notify=True)

    def _move_to(self, index):
        if self.rows:
            self.select(index, notify=True)

    # -------------------------------------------------- mouse
    def _header_boundary(self, x):
        xs = self._col_x()
        for i, cx in enumerate(xs):
            if abs(x - (cx + self.widths[i])) <= 4:
                return i
        return None

    def _on_click(self, event):
        self.canvas.focus_set()
        if event.y < HEADER_H:
            col = self._header_boundary(event.x)
            if col is not None:
                self._drag_col = col
            return
        idx, _col = self.hit_test(event.x, event.y)
        if idx is not None:
            self.select(idx, notify=True)

    def _on_double(self, event):
        idx, _col = self.hit_test(event.x, event.y)
        if idx is not None:
            self.select(idx, notify=True)

    def _on_drag(self, event):
        if self._drag_col is None:
            return
        xs = self._col_x()
        i = self._drag_col
        self.widths[i] = max(36, event.x - xs[i])
        self.redraw()

    # -------------------------------------------------- drawing
    def _measure(self, text, bold=False):
        key = (text, bold)
        w = self._measure_cache.get(key)
        if w is None:
            w = (self.font_bold if bold else self.font).measure(text)
            if len(self._measure_cache) > 20000:
                self._measure_cache.clear()
            self._measure_cache[key] = w
        return w

    def _truncate(self, text, max_w, bold=False):
        """Ellipsis truncation by pixel width (CJK-safe:
        measures, never counts characters)."""
        if self._measure(text, bold) <= max_w:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._measure(text[:mid] + "…", bold) <= max_w:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + "…" if lo else "…"

    def _ensure_pool(self, visible):
        while len(self._pool) < visible:
            slots = []
            for _ in range(28):
                rect = self.canvas.create_rectangle(
                    0, 0, 0, 0, outline="")
                txt = self.canvas.create_text(
                    0, 0, anchor="w", font=self.font)
                slots.append((rect, txt))
            self._pool.append(slots)
        if self._sel_items is None:
            outline = self.canvas.create_rectangle(
                0, 0, 0, 0, outline=self.colors["accent"], width=2)
            bar = self.canvas.create_rectangle(
                0, 0, 0, 0, outline="", fill=self.colors["accent"])
            self._sel_items = (outline, bar)

    def _rebuild_header(self):
        for item in self._header_items:
            self.canvas.delete(item)
        self._header_items = []
        bg = self.canvas.create_rectangle(0, 0, 0, 0, outline="")
        self._header_items.append(bg)
        for _c, _h in self.columns:
            txt = self.canvas.create_text(
                0, 0, anchor="w", font=self.header_font)
            line = self.canvas.create_line(0, 0, 0, 0)
            self._header_items.extend([txt, line])

    def redraw(self):
        cv = self.canvas
        w = max(cv.winfo_width(), 10)
        h = max(cv.winfo_height(), HEADER_H + ROW_H)
        visible = self._visible_count()
        self._ensure_pool(visible)
        palette = decode_colors.PALETTE[self.theme]
        xs = self._col_x()
        # header
        if self._header_items:
            cv.coords(self._header_items[0], 0, 0, w, HEADER_H)
            cv.itemconfigure(self._header_items[0],
                             fill=self.colors["panel2"])
            for i, (_col, heading) in enumerate(self.columns):
                txt = self._header_items[1 + i * 2]
                line = self._header_items[2 + i * 2]
                cv.coords(txt, xs[i] + PAD, HEADER_H / 2)
                cv.itemconfigure(
                    txt, fill=self.colors["text"],
                    text=self._truncate(heading,
                                        self.widths[i] - 2 * PAD,
                                        bold=True))
                cv.coords(line, xs[i] + self.widths[i], 0,
                           xs[i] + self.widths[i], h)
                cv.itemconfigure(line, fill=self.colors["line"])
        # rows
        for r in range(len(self._pool)):
            slots = self._pool[r]
            idx = self.top + r
            y = HEADER_H + r * ROW_H
            if r >= visible or idx >= len(self.rows) or y > h:
                for si2 in range(len(slots)):
                    self._slot_state[(r, si2)] = None
                for rect, txt in slots:
                    cv.itemconfigure(rect, state="hidden")
                    cv.itemconfigure(txt, state="hidden")
                continue
            cells = self.rows[idx]["cells"]
            segs = []  # (x0, x1, text, field)
            for ci, cell in enumerate(cells):
                if ci >= len(xs):
                    break
                cx, cw = xs[ci], self.widths[ci]
                if cx + cw < 0 or cx > w:
                    continue
                sx = cx + PAD
                for seg in cell:
                    text = seg["text"]
                    bold = seg["field"] == "error"
                    tw = self._measure(text, bold) + 2 * PAD
                    avail = cx + cw - sx
                    if avail <= 8:
                        break
                    shown = text
                    if tw > avail:
                        shown = self._truncate(
                            text, avail - 2 * PAD, bold)
                        tw = avail
                    segs.append((sx - PAD, sx - PAD + tw,
                                 shown, seg["field"], bold))
                    sx += tw + SEG_GAP
            for si, (rect, txt) in enumerate(slots):
                key = (r, si)
                if si < len(segs):
                    x0, x1, text, field, bold = segs[si]
                    bg, fg = palette[field]
                    state = (x0, x1, y, text,
                             bg if bg else self.colors["bg"],
                             fg if fg else self.colors["text"],
                             bold)
                    if self._slot_state.get(key) == state:
                        continue
                    self._slot_state[key] = state
                    cv.coords(rect, x0, y + 1, x1, y + ROW_H - 1)
                    cv.itemconfigure(rect, state="normal",
                                     fill=state[4])
                    cv.coords(txt, x0 + PAD, y + ROW_H / 2)
                    cv.itemconfigure(
                        txt, state="normal", text=text,
                        fill=state[5],
                        font=self.font_bold if bold else self.font)
                elif self._slot_state.get(key) is not None:
                    self._slot_state[key] = None
                    cv.itemconfigure(rect, state="hidden")
                    cv.itemconfigure(txt, state="hidden")
        # selection outline + left indicator (field backgrounds
        # stay visible; never a solid row fill)
        outline, bar = self._sel_items
        if (self.selected is not None
                and self.top <= self.selected < self.top + visible):
            y = HEADER_H + (self.selected - self.top) * ROW_H
            cv.coords(outline, 1, y, w - 1, y + ROW_H)
            cv.itemconfigure(outline, state="normal",
                             outline=self.colors["accent"])
            cv.coords(bar, 0, y, 4, y + ROW_H)
            cv.itemconfigure(bar, state="normal",
                             fill=self.colors["accent"])
            cv.tag_raise(outline)
            cv.tag_raise(bar)
        else:
            cv.itemconfigure(outline, state="hidden")
            cv.itemconfigure(bar, state="hidden")
        # scrollbars
        n = len(self.rows)
        if n:
            self.yscroll.set(self.top / n,
                             min(1.0, (self.top + visible) / n))
        else:
            self.yscroll.set(0, 1)
        total = max(self._total_width(), 1)
        self.xscroll.set(self.x_off / total,
                         min(1.0, (self.x_off + w) / total))
