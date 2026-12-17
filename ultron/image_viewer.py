"""Local-only image gallery and preview window for chat attachments."""
from __future__ import annotations

import shutil
import tkinter as tk
from collections.abc import Sequence
from pathlib import Path
from tkinter import filedialog, messagebox

from .ui_theme import COLORS, FONTS


def open_image_gallery(parent: tk.Misc, paths: Sequence[str | Path], start_index: int = 0) -> None:
    """Open local images in a navigable, zoomable viewer; never fetch remote URLs."""
    images = [Path(path).expanduser() for path in paths if Path(path).expanduser().is_file()]
    if not images:
        messagebox.showinfo("Image preview", "The image file is no longer available.", parent=parent)
        return
    try:
        from PIL import Image, ImageTk
    except ImportError:
        messagebox.showinfo("Image preview unavailable", "Install Pillow (`pip install Pillow`) to preview JPEG/WebP and use the image gallery.", parent=parent)
        return

    window = tk.Toplevel(parent)
    window.title("Image Gallery")
    window.configure(bg=COLORS["bg_root"])
    window.geometry("900x680")
    window.minsize(460, 360)
    state: dict[str, object] = {"index": min(max(0, start_index), len(images) - 1), "zoom": 1.0, "rotation": 0, "photo": None, "source": None}

    top = tk.Frame(window, bg=COLORS["bg_header"], padx=10, pady=8)
    top.pack(fill=tk.X)
    title = tk.Label(top, text="", bg=COLORS["bg_header"], fg=COLORS["text_primary"], font=FONTS["small_bold"])
    title.pack(side=tk.LEFT, fill=tk.X, expand=True)
    metadata = tk.Label(window, text="", bg=COLORS["bg_root"], fg=COLORS["text_secondary"], font=FONTS["badge"])
    metadata.pack(fill=tk.X, padx=12, pady=(4, 2))
    canvas = tk.Label(window, text="Loading image…", bg=COLORS["bg_input"], fg=COLORS["text_muted"], anchor="center")
    canvas.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)
    controls = tk.Frame(window, bg=COLORS["bg_header"], padx=10, pady=8)
    controls.pack(fill=tk.X)

    def render() -> None:
        path = images[int(state["index"])]
        try:
            with Image.open(path) as opened:
                image = opened.convert("RGBA") if opened.mode in ("P", "LA") else opened.copy()
                frame_count = getattr(opened, "n_frames", 1)
                original_size = opened.size
                image_format = opened.format or path.suffix.upper().lstrip(".")
            state["source"] = image
            rotation = int(state["rotation"])
            if rotation:
                image = image.rotate(rotation, expand=True)
            requested = float(state["zoom"])
            max_w = max(180, canvas.winfo_width() - 24)
            max_h = max(180, canvas.winfo_height() - 24)
            fit = min(max_w / image.width, max_h / image.height, 1.0)
            scale = max(0.1, min(4.0, fit * requested))
            resized = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(resized, master=window)
            state["photo"] = photo
            canvas.configure(image=photo, text="")
            title.configure(text=f"{path.name}  ({int(state['index']) + 1}/{len(images)})")
            metadata.configure(text=f"{original_size[0]} × {original_size[1]} px · {path.stat().st_size:,} bytes · {Image.MIME.get(image_format, image_format)} · {frame_count} frame(s)")
        except (OSError, RuntimeError, ValueError, tk.TclError, Image.DecompressionBombError) as exc:
            state["photo"] = None
            canvas.configure(image="", text=f"Could not render {path.name}\n{type(exc).__name__}: {exc}")
            title.configure(text=path.name)
            metadata.configure(text="Image preview failed; the original file is unchanged.")

    def navigate(delta: int) -> None:
        state["index"] = (int(state["index"]) + delta) % len(images)
        state["zoom"] = 1.0
        state["rotation"] = 0
        render()

    def zoom(delta: float) -> None:
        state["zoom"] = max(0.25, min(5.0, float(state["zoom"]) + delta))
        render()

    def rotate() -> None:
        state["rotation"] = (int(state["rotation"]) + 90) % 360
        render()

    def save_copy() -> None:
        source = images[int(state["index"])]
        destination = filedialog.asksaveasfilename(parent=window, title="Save image copy", initialfile=source.name, defaultextension=source.suffix)
        if destination:
            try:
                shutil.copy2(source, destination)
            except OSError as exc:
                messagebox.showerror("Image save failed", str(exc), parent=window)

    def toggle_fullscreen(_event: tk.Event | None = None) -> None:
        window.attributes("-fullscreen", not bool(window.attributes("-fullscreen")))

    def add_button(text: str, command: object) -> None:
        tk.Button(controls, text=text, command=command, bg=COLORS["bg_elevated"], fg=COLORS["text_primary"], activebackground=COLORS["bg_hover"], relief=tk.FLAT, padx=9, pady=5).pack(side=tk.LEFT, padx=3)

    add_button("‹", lambda: navigate(-1))
    add_button("›", lambda: navigate(1))
    add_button("−", lambda: zoom(-0.2))
    add_button("+", lambda: zoom(0.2))
    add_button("Rotate", rotate)
    add_button("Save copy", save_copy)
    add_button("Full screen", toggle_fullscreen)
    add_button("Close", window.destroy)
    window.bind("<Escape>", lambda _event: window.attributes("-fullscreen", False))
    window.bind("<Left>", lambda _event: navigate(-1))
    window.bind("<Right>", lambda _event: navigate(1))
    window.bind("<Configure>", lambda event: render() if event.widget is window else None)
    render()
