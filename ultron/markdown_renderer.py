"""Clean, glitch-free Markdown renderer for Tkinter Text widgets (obsidian/crimson theme)."""

from __future__ import annotations

import re
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .code_rendering import detect_language, syntax_spans, validate_code
from .ui_theme import COLORS, FONTS

# Order matters: check code, bold-italic, bold, then italic
_INLINE_TOKEN_RE = re.compile(
    r"(`[^`\n]+`|\*\*\*[^*\n]+\*\*\*|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*)"
)


def clean_display_text(text: str) -> str:
    """Normalize line endings and strip stray invisible control characters."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    # Remove null/BOM/zero-width artifacts that can render as boxes or glitch widths in Tk
    cleaned = cleaned.replace("\x00", "").replace("\ufeff", "").replace("\u200b", "")
    return cleaned


def configure_markdown_tags(widget: tk.Text) -> None:
    """Register dark-theme Markdown formatting tags on a Tk Text widget."""
    c = COLORS
    base_fam = FONTS["body"][0]
    mono_fam = FONTS["mono"][0]

    widget.configure(spacing1=1, spacing2=2, spacing3=1)
    widget.tag_configure("md_body", font=FONTS["body"], foreground=c["text_primary"], spacing2=2)
    widget.tag_configure("md_h1", font=(base_fam, 14, "bold"), foreground=c["text_primary"], spacing1=6, spacing2=2, spacing3=4)
    widget.tag_configure("md_h2", font=(base_fam, 12, "bold"), foreground=c["accent_hover"], spacing1=5, spacing2=2, spacing3=3)
    widget.tag_configure("md_h3", font=(base_fam, 11, "bold"), foreground=c["text_primary"], spacing1=4, spacing2=2, spacing3=2)
    widget.tag_configure("md_bold", font=(base_fam, 10, "bold"), foreground=c["text_primary"])
    widget.tag_configure("md_italic", font=(base_fam, 10, "italic"), foreground=c["text_secondary"])
    widget.tag_configure("md_bold_italic", font=(base_fam, 10, "bold italic"), foreground=c["text_primary"])
    widget.tag_configure(
        "md_inline_code",
        font=(mono_fam, 9),
        foreground="#FCA5A5",
        background=c["bg_input"],
    )
    widget.tag_configure(
        "md_code_block",
        font=(mono_fam, 9),
        foreground="#E2E8F0",
        background=c["bg_input"],
        lmargin1=14,
        lmargin2=14,
        rmargin=10,
        spacing1=1,
        spacing2=1,
        spacing3=1,
    )
    widget.tag_configure(
        "md_code_lang",
        font=(mono_fam, 8, "bold"),
        foreground=c["text_muted"],
        background=c["bg_input"],
        lmargin1=14,
        spacing1=4,
    )
    widget.tag_configure("md_line_number", foreground=c["text_muted"], background=c["bg_input"], font=(mono_fam, 8))
    widget.tag_configure("md_code_keyword", foreground="#C792EA", font=(mono_fam, 9, "bold"))
    widget.tag_configure("md_code_string", foreground="#C3E88D")
    widget.tag_configure("md_code_comment", foreground="#7F8C98", font=(mono_fam, 9, "italic"))
    widget.tag_configure("md_code_number", foreground="#F78C6C")
    widget.tag_configure("md_code_function", foreground="#82AAFF")
    widget.tag_configure("md_code_identifier", foreground="#E2E8F0")
    widget.tag_configure("md_code_operator", foreground="#89DDFF")
    widget.tag_configure("md_diff_add", foreground="#86EFAC", background="#102819")
    widget.tag_configure("md_diff_remove", foreground="#FCA5A5", background="#2C1114")
    widget.tag_configure("md_diff_hunk", foreground="#93C5FD")
    widget.tag_configure("md_bullet", lmargin1=12, lmargin2=24, spacing2=2)
    widget.tag_configure("md_quote", font=(base_fam, 10, "italic"), foreground=c["text_secondary"], lmargin1=14, lmargin2=14, spacing2=2)
    widget.tag_configure("md_hr", foreground=c["border_strong"], spacing1=4, spacing3=4)


def render_markdown_into_text(widget: tk.Text, markdown_text: str) -> None:
    """Populate a Tk Text widget with Markdown and interactive, highlighted code blocks."""
    configure_markdown_tags(widget)
    widget.configure(state=tk.NORMAL)
    widget.delete("1.0", tk.END)

    lines = clean_display_text(markdown_text).split("\n")
    idx = 0
    code_index = 0
    while idx < len(lines):
        raw_line = lines[idx]
        stripped = raw_line.strip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            language_hint = stripped[3:].strip().split(maxsplit=1)[0] if stripped[3:].strip() else ""
            end = idx + 1
            while end < len(lines) and not lines[end].strip().startswith(marker):
                end += 1
            code_lines = lines[idx + 1:end]
            code = "\n".join(code_lines)
            language = detect_language(language_hint, code)
            _render_code_block(widget, code, language, code_index)
            code_index += 1
            idx = min(len(lines), end + 1)
            if idx < len(lines) and lines[idx].strip():
                widget.insert(tk.END, "\n")
            continue

        is_last = idx == len(lines) - 1
        nl = "" if is_last else "\n"
        if stripped in ("---", "***", "___"):
            widget.insert(tk.END, "─" * 44 + nl, ("md_hr",))
        elif raw_line.startswith("### "):
            _insert_inline(widget, raw_line[4:], base_tags=("md_h3",))
            widget.insert(tk.END, nl)
        elif raw_line.startswith("## "):
            _insert_inline(widget, raw_line[3:], base_tags=("md_h2",))
            widget.insert(tk.END, nl)
        elif raw_line.startswith("# "):
            _insert_inline(widget, raw_line[2:], base_tags=("md_h1",))
            widget.insert(tk.END, nl)
        elif raw_line.lstrip().startswith("> "):
            content = raw_line.lstrip()[2:]
            widget.insert(tk.END, "│ ", ("md_quote",))
            _insert_inline(widget, content, base_tags=("md_quote",))
            widget.insert(tk.END, nl)
        elif m_bullet := re.match(r"^(\s*)[-*+]\s+(.*)$", raw_line):
            indent = "  " * (len(m_bullet.group(1)) // 2)
            widget.insert(tk.END, f"{indent}• ", ("md_bullet",))
            _insert_inline(widget, m_bullet.group(2), base_tags=("md_bullet",))
            widget.insert(tk.END, nl)
        elif m_num := re.match(r"^(\s*)(\d+\.)\s+(.*)$", raw_line):
            indent = "  " * (len(m_num.group(1)) // 2)
            widget.insert(tk.END, f"{indent}{m_num.group(2)} ", ("md_bullet",))
            _insert_inline(widget, m_num.group(3), base_tags=("md_bullet",))
            widget.insert(tk.END, nl)
        else:
            _insert_inline(widget, raw_line, base_tags=("md_body",))
            widget.insert(tk.END, nl)
        idx += 1

    # Keep text selectable for line selection/copy, but block edits to AI output.
    widget.configure(state=tk.NORMAL)
    widget.bind("<KeyPress>", lambda _event: "break")
    widget.bind("<Control-c>", _copy_selection_to_clipboard)
    widget.bind("<<Copy>>", _copy_selection_to_clipboard)


def _copy_selection_to_clipboard(event: tk.Event) -> str:
    widget = event.widget
    try:
        selected = widget.get("sel.first", "sel.last")
        widget.clipboard_clear()
        widget.clipboard_append(selected)
    except tk.TclError:
        pass
    return "break"


def _render_code_block(widget: tk.Text, code: str, language: str, index: int) -> None:
    """Render a numbered code panel with copy/save/validate/fold controls."""
    c = COLORS
    header_tag = f"md_code_header_{index}"
    content_tag = f"md_code_content_{index}"
    action_tags = {name: f"md_code_{name}_{index}" for name in ("copy", "save", "validate", "fold", "wrap")}
    widget.tag_configure(header_tag, font=FONTS["mono_bold"], foreground=c["text_muted"], background=c["bg_input"], lmargin1=14)
    for name, color in (("copy", c["local"]), ("save", c["ok"]), ("validate", c["warn"]), ("fold", c["text_secondary"]), ("wrap", c["text_secondary"])):
        widget.tag_configure(action_tags[name], foreground=color, underline=True, font=FONTS["badge"], background=c["bg_input"])
    widget.tag_configure(content_tag, elide=False)

    widget.insert(tk.END, f" {language.upper()}  ", ("md_code_lang", header_tag))
    for label, action in (("Copy", "copy"), ("Save", "save"), ("Validate", "validate"), ("Fold", "fold"), ("Wrap", "wrap")):
        widget.insert(tk.END, f" {label} ", (header_tag, action_tags[action]))
    widget.insert(tk.END, "\n")
    _bind_code_controls(widget, code, language, content_tag, action_tags)

    line_count = max(1, len(code.splitlines()))
    number_width = max(2, len(str(line_count)))
    for number, line in enumerate(code.splitlines(keepends=True) or [""], start=1):
        widget.insert(tk.END, f"{number:>{number_width}} │ ", ("md_line_number", content_tag))
        if language == "diff" and line.startswith("+"):
            widget.insert(tk.END, line, ("md_code_block", "md_diff_add", content_tag))
        elif language == "diff" and line.startswith("-"):
            widget.insert(tk.END, line, ("md_code_block", "md_diff_remove", content_tag))
        elif language == "diff" and line.startswith("@@"):
            widget.insert(tk.END, line, ("md_code_block", "md_diff_hunk", content_tag))
        else:
            _insert_highlighted_code_line(widget, line, language, content_tag)
    if code and not code.endswith("\n"):
        widget.insert(tk.END, "\n", ("md_code_block", content_tag))


def _insert_highlighted_code_line(widget: tk.Text, line: str, language: str, content_tag: str) -> None:
    """Insert token-highlighted text from pure, non-executing code spans."""
    pos = 0
    for start, end, tag in syntax_spans(line, language):
        if start > pos:
            widget.insert(tk.END, line[pos:start], ("md_code_block", content_tag))
        widget.insert(tk.END, line[start:end], ("md_code_block", content_tag, tag))
        pos = end
    if pos < len(line):
        widget.insert(tk.END, line[pos:], ("md_code_block", content_tag))

def _ensure_code_horizontal_scrollbar(widget: tk.Text) -> None:
    """Create one horizontal scrollbar for code when the user disables wrapping."""
    bar = getattr(widget, "_md_horizontal_scrollbar", None)
    if bar is None:
        bar = ttk.Scrollbar(widget.master, orient=tk.HORIZONTAL, command=widget.xview, style="Ultron.Horizontal.TScrollbar")
        widget._md_horizontal_scrollbar = bar
        widget.configure(xscrollcommand=bar.set)

    def pack_after_text() -> None:
        try:
            if widget.winfo_exists() and not bar.winfo_manager():
                bar.pack(fill=tk.X, after=widget)
        except tk.TclError:
            pass

    widget.after_idle(pack_after_text)


def _bind_code_controls(widget: tk.Text, code: str, language: str, content_tag: str, action_tags: dict[str, str]) -> None:
    def copy_code(_event: tk.Event | None = None) -> str:
        try:
            widget.clipboard_clear()
            widget.clipboard_append(code)
        except tk.TclError:
            pass
        return "break"

    def save_code(_event: tk.Event | None = None) -> str:
        path = filedialog.asksaveasfilename(parent=widget.winfo_toplevel(), title="Save code block", defaultextension=f".{language if language != 'text' else 'txt'}", initialfile=f"code.{language if language != 'text' else 'txt'}")
        if path:
            try:
                Path(path).write_text(code, encoding="utf-8")
            except OSError as exc:
                messagebox.showerror("Save failed", str(exc), parent=widget.winfo_toplevel())
        return "break"

    def validate(_event: tk.Event | None = None) -> str:
        valid, message = validate_code(code, language)
        (messagebox.showinfo if valid else messagebox.showwarning)("Code validation", message, parent=widget.winfo_toplevel())
        return "break"

    def fold(_event: tk.Event | None = None) -> str:
        try:
            collapsed = str(widget.tag_cget(content_tag, "elide")).lower() in {"1", "true"}
            widget.tag_configure(content_tag, elide=not collapsed)
        except tk.TclError:
            pass
        return "break"

    def toggle_wrap(_event: tk.Event | None = None) -> str:
        widget.configure(wrap=tk.NONE if widget.cget("wrap") != tk.NONE else tk.WORD)
        _ensure_code_horizontal_scrollbar(widget)
        return "break"

    widget.tag_bind(action_tags["copy"], "<Button-1>", copy_code)
    widget.tag_bind(action_tags["save"], "<Button-1>", save_code)
    widget.tag_bind(action_tags["validate"], "<Button-1>", validate)
    widget.tag_bind(action_tags["fold"], "<Button-1>", fold)
    widget.tag_bind(action_tags["wrap"], "<Button-1>", toggle_wrap)
    for action_tag in action_tags.values():
        widget.tag_bind(action_tag, "<Enter>", lambda _event: widget.configure(cursor="hand2"))
        widget.tag_bind(action_tag, "<Leave>", lambda _event: widget.configure(cursor=""))


def _insert_inline(widget: tk.Text, text: str, base_tags: tuple[str, ...] = ()) -> None:
    is_heading = any(t in ("md_h1", "md_h2", "md_h3") for t in base_tags)
    pos = 0
    for match in _INLINE_TOKEN_RE.finditer(text):
        if match.start() > pos:
            widget.insert(tk.END, text[pos:match.start()], base_tags)
        token = match.group(0)
        if token.startswith("`") and token.endswith("`"):
            widget.insert(tk.END, token[1:-1], base_tags + ("md_inline_code",))
        elif token.startswith("***") and token.endswith("***"):
            widget.insert(tk.END, token[3:-3], base_tags if is_heading else base_tags + ("md_bold_italic",))
        elif (token.startswith("**") and token.endswith("**")) or (token.startswith("__") and token.endswith("__")):
            # Headings are already bold and colored; don't let md_bold shrink/recolor them
            widget.insert(tk.END, token[2:-2], base_tags if is_heading else base_tags + ("md_bold",))
        elif token.startswith("*") and token.endswith("*"):
            widget.insert(tk.END, token[1:-1], base_tags if is_heading else base_tags + ("md_italic",))
        else:
            widget.insert(tk.END, token, base_tags)
        pos = match.end()
    if pos < len(text):
        widget.insert(tk.END, text[pos:], base_tags)
