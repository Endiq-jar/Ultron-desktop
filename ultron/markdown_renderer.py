"""Clean, glitch-free Markdown renderer for Tkinter Text widgets (obsidian/crimson theme)."""

from __future__ import annotations

import re
import tkinter as tk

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
    widget.tag_configure("md_bullet", lmargin1=12, lmargin2=24, spacing2=2)
    widget.tag_configure("md_quote", font=(base_fam, 10, "italic"), foreground=c["text_secondary"], lmargin1=14, lmargin2=14, spacing2=2)
    widget.tag_configure("md_hr", foreground=c["border_strong"], spacing1=4, spacing3=4)


def render_markdown_into_text(widget: tk.Text, markdown_text: str) -> None:
    """Populate a Tk Text widget with cleanly formatted Markdown content."""
    configure_markdown_tags(widget)
    widget.configure(state=tk.NORMAL)
    widget.delete("1.0", tk.END)

    lines = clean_display_text(markdown_text).split("\n")
    in_code = False
    fence_marker = ""

    for idx, raw_line in enumerate(lines):
        is_last = idx == len(lines) - 1
        nl = "" if is_last else "\n"
        stripped = raw_line.strip()

        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if not in_code:
                in_code = True
                fence_marker = marker
                lang = stripped[3:].strip()
                if lang:
                    widget.insert(tk.END, f"[{lang}]\n", ("md_code_lang",))
                continue
            elif marker == fence_marker:
                in_code = False
                fence_marker = ""
                if not is_last:
                    widget.insert(tk.END, "\n")
                continue

        if in_code:
            widget.insert(tk.END, raw_line + nl, ("md_code_block",))
            continue

        if stripped in ("---", "***", "___"):
            widget.insert(tk.END, "─" * 44 + nl, ("md_hr",))
            continue

        if raw_line.startswith("### "):
            _insert_inline(widget, raw_line[4:], base_tags=("md_h3",))
            widget.insert(tk.END, nl)
            continue
        if raw_line.startswith("## "):
            _insert_inline(widget, raw_line[3:], base_tags=("md_h2",))
            widget.insert(tk.END, nl)
            continue
        if raw_line.startswith("# "):
            _insert_inline(widget, raw_line[2:], base_tags=("md_h1",))
            widget.insert(tk.END, nl)
            continue

        if raw_line.lstrip().startswith("> "):
            content = raw_line.lstrip()[2:]
            widget.insert(tk.END, "│ ", ("md_quote",))
            _insert_inline(widget, content, base_tags=("md_quote",))
            widget.insert(tk.END, nl)
            continue

        m_bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", raw_line)
        if m_bullet:
            indent = "  " * (len(m_bullet.group(1)) // 2)
            widget.insert(tk.END, f"{indent}• ", ("md_bullet",))
            _insert_inline(widget, m_bullet.group(2), base_tags=("md_bullet",))
            widget.insert(tk.END, nl)
            continue

        m_num = re.match(r"^(\s*)(\d+\.)\s+(.*)$", raw_line)
        if m_num:
            indent = "  " * (len(m_num.group(1)) // 2)
            widget.insert(tk.END, f"{indent}{m_num.group(2)} ", ("md_bullet",))
            _insert_inline(widget, m_num.group(3), base_tags=("md_bullet",))
            widget.insert(tk.END, nl)
            continue

        _insert_inline(widget, raw_line, base_tags=("md_body",))
        widget.insert(tk.END, nl)

    widget.configure(state=tk.DISABLED)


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
