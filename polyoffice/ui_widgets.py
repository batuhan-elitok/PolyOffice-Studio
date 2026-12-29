"""Responsive, high-DPI-safe Tkinter layout widgets (zero horizontal clipping)."""
import tkinter as tk
from tkinter import ttk

BG = "#222326"
CARD_BG = "#27292e"
CARD_BORDER = "#363941"
TRACK_BG = "#1a1b1f"
ACTIVE_BG = "#2b3835"
ACCENT = "#93cdbc"
FG = "#f1f1f2"
MUTED = "#a9abb2"

PILL_THEMES = {
    "ok": ("#1d352d", "#8cc8ae"),
    "info": ("#1e2d3d", "#9ec9ef"),
    "warn": ("#3a301e", "#e7bd79"),
    "err": ("#3d2224", "#f0a5a5"),
    "muted": ("#2e3036", "#a9abb2"),
}


class StatusPill(tk.Label):
    """Compact high-contrast badge for provider/job status."""

    def __init__(self, parent, text="", tone="muted", *, font_family="Segoe UI"):
        bg, fg = PILL_THEMES.get(tone, PILL_THEMES["muted"])
        super().__init__(
            parent,
            text=text,
            bg=bg,
            fg=fg,
            font=(font_family, 8, "bold"),
            padx=8,
            pady=2,
            bd=0,
            highlightthickness=0,
        )

    def set_status(self, text: str, tone: str = "muted"):
        bg, fg = PILL_THEMES.get(tone, PILL_THEMES["muted"])
        self.configure(text=text, bg=bg, fg=fg)


class SegmentedBar(tk.Frame):
    """Clean single-row segmented view switcher replacing nested ttk.Notebook tabs."""

    def __init__(self, parent, items: list[tuple[str, str]], on_select, *, font_family="Segoe UI", px=lambda n: n):
        super().__init__(parent, bg=TRACK_BG, bd=0, highlightthickness=1, highlightbackground=CARD_BORDER)
        self._on_select = on_select
        self._buttons: dict[str, tk.Frame] = {}
        self._labels: dict[str, tk.Label] = {}
        self._bars: dict[str, tk.Frame] = {}
        self._active: str | None = None

        for idx, (key, label_text) in enumerate(items):
            self.grid_columnconfigure(idx, weight=1, uniform="seg")
            cell = tk.Frame(self, bg=TRACK_BG, cursor="hand2")
            cell.grid(row=0, column=idx, sticky="nsew", padx=1, pady=1)
            lbl = tk.Label(
                cell,
                text=label_text,
                bg=TRACK_BG,
                fg=MUTED,
                font=(font_family, 9, "bold"),
                pady=px(6),
                padx=px(6),
                cursor="hand2",
            )
            lbl.pack(fill="both", expand=True)
            bar = tk.Frame(cell, bg=TRACK_BG, height=max(2, px(2)))
            bar.pack(fill="x", side="bottom")
            for w in (cell, lbl, bar):
                w.bind("<Button-1>", lambda e, k=key: self.select(k))
            self._buttons[key] = cell
            self._labels[key] = lbl
            self._bars[key] = bar

        if items:
            self.select(items[0][0], notify=False)

    @property
    def current(self) -> str | None:
        return self._active

    def select(self, key: str, *, notify: bool = True):
        if key not in self._buttons:
            return
        self._active = key
        for k, cell in self._buttons.items():
            active = k == key
            bg = ACTIVE_BG if active else TRACK_BG
            fg = FG if active else MUTED
            cell.configure(bg=bg)
            self._labels[k].configure(bg=bg, fg=fg)
            self._bars[k].configure(bg=ACCENT if active else bg)
        if notify and self._on_select:
            self._on_select(key)


class WrapToolbar(tk.Frame):
    """Horizontal toolbar that automatically wraps buttons onto multiple rows on narrow/high-DPI screens."""

    def __init__(self, parent, *, bg=CARD_BG, gap_x=6, gap_y=5):
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0)
        self._bg = bg
        self._gap_x = gap_x
        self._gap_y = gap_y
        self._items: list[tk.Widget] = []
        self._last_width = -1
        self._relayout_id = None
        self.bind("<Configure>", self._schedule_layout)

    def add(self, widget: tk.Widget) -> tk.Widget:
        self._items.append(widget)
        self._schedule_layout()
        return widget

    def _schedule_layout(self, event=None):
        if event is not None and abs(event.width - self._last_width) < 4:
            return
        if self._relayout_id is not None:
            try:
                self.after_cancel(self._relayout_id)
            except tk.TclError:
                pass
        self._relayout_id = self.after(15, self.relayout)

    def relayout(self):
        self._relayout_id = None
        if not self.winfo_exists() or not self._items:
            return
        avail = self.winfo_width()
        if avail <= 40:
            avail = self.master.winfo_width() - 24
        if avail <= 40:
            avail = 560
        self._last_width = avail

        x = 0
        y = 0
        row_h = 0
        for widget in self._items:
            w = max(44, widget.winfo_reqwidth())
            h = max(26, widget.winfo_reqheight())
            if x > 0 and x + w > avail:
                x = 0
                y += row_h + self._gap_y
                row_h = 0
            # Never exceed available width for an individual button
            placed_w = min(w, max(44, avail))
            widget.place(x=x, y=y, width=placed_w, height=h)
            x += placed_w + self._gap_x
            row_h = max(row_h, h)

        total_h = y + row_h + 2
        if int(self.cget("height") or 0) != total_h:
            self.configure(height=total_h)


class SectionCard(tk.Frame):
    """Bordered surface card with title header, optional status badge, and clean inner body."""

    def __init__(self, parent, title: str, *, subtitle: str = "", font_family="Segoe UI", px=lambda n: n):
        super().__init__(
            parent,
            bg=CARD_BG,
            bd=0,
            highlightthickness=1,
            highlightbackground=CARD_BORDER,
        )
        head = tk.Frame(self, bg=CARD_BG)
        head.pack(fill="x", padx=px(10), pady=(px(8), px(4)))
        tk.Label(
            head,
            text=title,
            bg=CARD_BG,
            fg=FG,
            font=(font_family, 10, "bold"),
            anchor="w",
        ).pack(side="left")
        if subtitle:
            tk.Label(
                head,
                text="  ·  " + subtitle,
                bg=CARD_BG,
                fg=MUTED,
                font=(font_family, 9),
                anchor="w",
            ).pack(side="left")
        self.header_right = tk.Frame(head, bg=CARD_BG)
        self.header_right.pack(side="right")
        self.body = tk.Frame(self, bg=CARD_BG)
        self.body.pack(fill="both", expand=True, padx=px(10), pady=(0, px(8)))


class WrapLabel(tk.Label):
    """Label that dynamically wraps text to its rendered width without resize-loop jitter."""

    def __init__(self, parent, **kwargs):
        kwargs.setdefault("anchor", "w")
        kwargs.setdefault("justify", "left")
        super().__init__(parent, **kwargs)
        self._last_wrap = 0
        self.bind("<Configure>", self._sync_wrap)

    def _sync_wrap(self, event):
        w = max(120, event.width - 10)
        if self._last_wrap == 0 or abs(w - self._last_wrap) >= 16:
            self._last_wrap = w
            self.configure(wraplength=w)


class ScrollablePane(tk.Frame):
    """Vertically scrollable container whose inner frame always tracks available width."""

    def __init__(self, parent, *, bg=BG):
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0)
        self.canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)

    def _on_inner_configure(self, _=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        if event.width > 20:
            self.canvas.itemconfigure(self._win_id, width=event.width)

    def _on_mousewheel(self, event):
        if self.winfo_exists() and self.canvas.winfo_exists():
            delta = int(-1 * (event.delta / 120)) if getattr(event, "delta", 0) else 0
            if delta:
                self.canvas.yview_scroll(delta, "units")

    def _bind_wheel(self, _=None):
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

    def _unbind_wheel(self, _=None):
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
