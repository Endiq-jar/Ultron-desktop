"""Visual system for ULTRONLLM: aurora-indigo surfaces, orbital accents, and abstract sci-fi atmosphere."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

# Aurora-night palette: cinematic ink, violet nebulae, and cool cyan light.
# Tk widgets remain lightweight and responsive; the atmosphere comes from contrast,
# restrained orbital accents, and precise spacing rather than expensive effects.
COLORS = {
    "bg_root": "#0B1020",
    "bg_sidebar": "#10172B",
    "bg_header": "#111A30",
    "bg_card": "#151F38",
    "bg_elevated": "#1C2947",
    "bg_input": "#0C1428",
    "bg_hover": "#25365A",
    "border": "#293958",
    "border_strong": "#3A4B70",
    "border_accent": "#554989",
    "accent": "#9585F5",
    "accent_hover": "#B9ADFF",
    "accent_pressed": "#7466D1",
    "accent_muted": "#282548",
    "accent_cyan": "#75DDF2",
    "accent_violet": "#B79AFF",
    "text_primary": "#F3F5FF",
    "text_secondary": "#B9C5E1",
    "text_muted": "#8290B0",
    "text_on_accent": "#111328",
    "ok": "#62E2B4",
    "ok_bg": "#102B2C",
    "local": "#78D8F5",
    "local_bg": "#112A3B",
    "hybrid": "#F1B67A",
    "hybrid_bg": "#302333",
    "warn": "#F4C76E",
    "warn_bg": "#302A25",
    "err": "#FF849A",
    "err_bg": "#351C31",
}

if sys.platform == "win32":
    FONT_FAMILY = "Segoe UI"
    MONO_FAMILY = "Consolas"
elif sys.platform == "darwin":
    FONT_FAMILY = "Helvetica Neue"
    MONO_FAMILY = "Menlo"
else:
    FONT_FAMILY = "DejaVu Sans"
    MONO_FAMILY = "DejaVu Sans Mono"

FONTS = {
    "title": (FONT_FAMILY, 22, "bold"),
    "heading": (FONT_FAMILY, 15, "bold"),
    "subheading": (FONT_FAMILY, 11, "bold"),
    "body": (FONT_FAMILY, 10),
    "body_bold": (FONT_FAMILY, 10, "bold"),
    "small": (FONT_FAMILY, 9),
    "small_bold": (FONT_FAMILY, 9, "bold"),
    "badge": (FONT_FAMILY, 8, "bold"),
    "mono": (MONO_FAMILY, 9),
    "mono_bold": (MONO_FAMILY, 9, "bold"),
    "brand": (FONT_FAMILY, 14, "bold"),
    "stat": (FONT_FAMILY, 22, "bold"),
}


def configure_ttk_styles(root: tk.Misc) -> ttk.Style:
    """Apply the aurora-indigo visual language to ttk controls."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    c = COLORS
    style.configure(".", background=c["bg_root"], foreground=c["text_primary"], font=FONTS["body"])

    # Dark slim scrollbars (no bright white borders)
    style.configure(
        "Ultron.Vertical.TScrollbar",
        background=c["bg_elevated"],
        troughcolor=c["bg_root"],
        bordercolor=c["bg_root"],
        lightcolor=c["bg_elevated"],
        darkcolor=c["bg_elevated"],
        arrowcolor=c["text_muted"],
        gripcount=0,
        arrowsize=11,
        width=9,
    )
    style.map(
        "Ultron.Vertical.TScrollbar",
        background=[("active", c["accent"]), ("pressed", c["accent_pressed"])],
    )
    style.configure(
        "Ultron.Horizontal.TScrollbar",
        background=c["bg_elevated"],
        troughcolor=c["bg_root"],
        bordercolor=c["bg_root"],
        lightcolor=c["bg_elevated"],
        darkcolor=c["bg_elevated"],
        arrowcolor=c["text_muted"],
        gripcount=0,
        width=9,
    )

    # Dark Combobox
    style.configure(
        "Ultron.TCombobox",
        fieldbackground=c["bg_input"],
        background=c["bg_elevated"],
        foreground=c["text_primary"],
        arrowcolor=c["text_secondary"],
        bordercolor=c["border_strong"],
        lightcolor=c["border_strong"],
        darkcolor=c["border_strong"],
        padding=6,
    )
    style.map(
        "Ultron.TCombobox",
        fieldbackground=[("readonly", c["bg_input"]), ("focus", c["bg_input"])],
        foreground=[("readonly", c["text_primary"])],
        bordercolor=[("focus", c["accent"])],
    )
    # Dropdown popup colors on Tk listbox
    root.option_add("*TCombobox*Listbox.background", c["bg_card"])
    root.option_add("*TCombobox*Listbox.foreground", c["text_primary"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["text_on_accent"])
    root.option_add("*TCombobox*Listbox.font", FONTS["body"])

    # Treeview for File Search results
    style.configure(
        "Ultron.Treeview",
        background=c["bg_card"],
        fieldbackground=c["bg_card"],
        foreground=c["text_primary"],
        bordercolor=c["border"],
        rowheight=34,
        font=FONTS["small"],
    )
    style.map(
        "Ultron.Treeview",
        background=[("selected", c["accent_muted"])],
        foreground=[("selected", c["text_primary"])],
    )
    style.configure(
        "Ultron.Treeview.Heading",
        background=c["bg_elevated"],
        foreground=c["text_secondary"],
        bordercolor=c["border"],
        font=FONTS["small_bold"],
        padding=(8, 6),
    )
    style.map("Ultron.Treeview.Heading", background=[("active", c["bg_hover"])])

    # Progressbars (flat modern bars without bright bevels)
    for st_name, fill_col in (
        ("Ultron.Horizontal.TProgressbar", c["accent"]),
        ("UltronOk.Horizontal.TProgressbar", c["ok"]),
        ("UltronWarn.Horizontal.TProgressbar", c["warn"]),
    ):
        style.configure(
            st_name,
            background=fill_col,
            troughcolor=c["bg_input"],
            bordercolor=c["bg_input"],
            lightcolor=fill_col,
            darkcolor=fill_col,
            thickness=8,
        )

    return style


def make_button(
    parent: tk.Misc,
    text: str,
    command,
    *,
    variant: str = "secondary",
    width: int | None = None,
    padx: int = 14,
    pady: int = 7,
    font=None,
) -> tk.Button:
    """Create a flat, crisp dark-themed button with hover feedback."""
    c = COLORS
    if variant == "primary":
        bg, fg, hover = c["accent"], c["text_on_accent"], c["accent_hover"]
        border_col = c["accent"]
    elif variant == "danger":
        bg, fg, hover = c["err_bg"], c["err"], "#3D161B"
        border_col = "#5C1E26"
    elif variant == "ghost":
        bg, fg, hover = c["bg_card"], c["text_secondary"], c["bg_hover"]
        border_col = c["bg_card"]
    else:
        bg, fg, hover = c["bg_elevated"], c["text_primary"], c["bg_hover"]
        border_col = c["border_strong"]

    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        disabledforeground=c["text_muted"],
        relief=tk.FLAT,
        bd=0,
        highlightthickness=1,
        highlightbackground=border_col,
        highlightcolor=c["accent"],
        cursor="hand2",
        padx=padx,
        pady=pady,
        font=font or FONTS["small_bold"],
    )
    if width is not None:
        btn.configure(width=width)

    def _on_enter(_e: tk.Event) -> None:
        if str(btn["state"]) != "disabled":
            btn.configure(bg=hover)

    def _on_leave(_e: tk.Event) -> None:
        if str(btn["state"]) != "disabled":
            btn.configure(bg=bg)

    btn.bind("<Enter>", _on_enter)
    btn.bind("<Leave>", _on_leave)
    return btn


def make_entry(parent: tk.Misc, *, textvariable: tk.StringVar | None = None, show: str = "", font=None) -> tk.Entry:
    """Create a styled single-line dark input field."""
    c = COLORS
    return tk.Entry(
        parent,
        textvariable=textvariable,
        show=show,
        bg=c["bg_input"],
        fg=c["text_primary"],
        insertbackground=c["accent"],
        disabledbackground=c["bg_card"],
        disabledforeground=c["text_muted"],
        relief=tk.FLAT,
        highlightthickness=1,
        highlightbackground=c["border_strong"],
        highlightcolor=c["accent"],
        font=font or FONTS["body"],
    )


def make_card(parent: tk.Misc, *, border_color: str | None = None, padx: int = 18, pady: int = 16) -> tk.Frame:
    """Create a spacious layered aurora-surface card container."""
    c = COLORS
    return tk.Frame(
        parent,
        bg=c["bg_card"],
        highlightthickness=1,
        highlightbackground=border_color or c["border"],
        padx=padx,
        pady=pady,
    )


def make_badge(parent: tk.Misc, text: str, level: str = "muted") -> tk.Label:
    """Create a crisp pill-style status/provider badge."""
    c = COLORS
    palette = {
        "ok": (c["ok_bg"], c["ok"]),
        "local": (c["local_bg"], c["local"]),
        "hybrid": (c["hybrid_bg"], c["hybrid"]),
        "warn": (c["warn_bg"], c["warn"]),
        "error": (c["err_bg"], c["err"]),
        "accent": (c["accent_muted"], c["accent_violet"]),
        "muted": (c["bg_elevated"], c["text_secondary"]),
    }
    bg, fg = palette.get(level, palette["muted"])
    return tk.Label(
        parent,
        text=f"  {text}  ",
        bg=bg,
        fg=fg,
        font=FONTS["badge"],
        pady=3,
    )


class ScrollableFrame(tk.Frame):
    """Lightweight vertically scrollable container with mousewheel support."""

    def __init__(self, parent: tk.Misc, *, bg: str | None = None) -> None:
        bg_color = bg or COLORS["bg_root"]
        super().__init__(parent, bg=bg_color)
        self.canvas = tk.Canvas(self, bg=bg_color, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(
            self,
            orient="vertical",
            command=self.canvas.yview,
            style="Ultron.Vertical.TScrollbar",
        )
        self.inner = tk.Frame(self.canvas, bg=bg_color)
        self._window_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)

    def _on_inner_configure(self, _event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window_id, width=event.width)

    def _on_wheel(self, event: tk.Event) -> None:
        if sys.platform == "win32":
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        elif getattr(event, "num", None) == 4:
            self.canvas.yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            self.canvas.yview_scroll(3, "units")

    def _bind_wheel(self, _event: tk.Event) -> None:
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        self.canvas.bind_all("<Button-4>", self._on_wheel)
        self.canvas.bind_all("<Button-5>", self._on_wheel)

    def _unbind_wheel(self, _event: tk.Event) -> None:
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")

    def scroll_to_bottom(self) -> None:
        self.canvas.update_idletasks()
        self.canvas.yview_moveto(1.0)


def draw_ultron_canvas_mark(parent: tk.Misc, size: int = 40, bg: str | None = None) -> tk.Canvas:
    """Draw ULTRON's abstract orbital core mark (geometric, not a character/avatar)."""
    c = COLORS
    canvas = tk.Canvas(parent, width=size, height=size, bg=bg or c["bg_sidebar"], highlightthickness=0)
    center = size / 2
    r = size * 0.39
    canvas.create_oval(center-r, center-r, center+r, center+r, outline=c["border_accent"], width=1.5)
    canvas.create_oval(center-r*0.78, center-r*0.78, center+r*0.78, center+r*0.78, outline=c["accent"], width=1.4)
    canvas.create_oval(center-r*0.45, center-r*0.45, center+r*0.45, center+r*0.45, outline=c["accent_cyan"], width=1.2)
    canvas.create_oval(center-2.5, center-2.5, center+2.5, center+2.5, fill=c["text_primary"], outline="")
    canvas.create_oval(center+r*0.65-2, center-r*0.65-2, center+r*0.65+2, center-r*0.65+2, fill=c["accent_violet"], outline="")
    canvas.create_line(center-r*0.65, center+r*0.65, center+r*0.65, center-r*0.65, fill=c["accent_cyan"], width=1)
    return canvas
