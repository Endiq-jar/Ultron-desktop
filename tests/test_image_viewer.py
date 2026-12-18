"""Tk integration checks for local animated-image gallery playback."""

from __future__ import annotations

import importlib
import time
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter", reason="Tk is unavailable")
Image = pytest.importorskip("PIL.Image", reason="Pillow is optional")

open_image_gallery = importlib.import_module("ultron.image_viewer").open_image_gallery


def _walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


def _texts(window) -> list[str]:
    result = []
    for widget in _walk(window):
        try:
            text = widget.cget("text")
        except tk.TclError:
            continue
        if text:
            result.append(str(text))
    return result


def _wait_for_text(root, window, expected: str, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        root.update()
        if any(expected in text for text in _texts(window)):
            return True
        time.sleep(0.02)
    return False


def test_gallery_plays_pauses_steps_and_closes_animated_gif(tmp_path: Path) -> None:
    first = Image.new("RGB", (8, 8), "red")
    second = Image.new("RGB", (8, 8), "blue")
    image_path = tmp_path / "animated.gif"
    try:
        first.save(
            image_path,
            save_all=True,
            append_images=[second],
            duration=[100, 100],
            loop=0,
        )
    finally:
        first.close()
        second.close()

    root = tk.Tk()
    root.withdraw()
    try:
        open_image_gallery(root, [image_path])
        root.update()
        window = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
        assert _wait_for_text(root, window, "frame 1/2")

        buttons = [widget for widget in _walk(window) if isinstance(widget, tk.Button)]
        play_button = next(button for button in buttons if button.cget("text") == "Play")
        play_button.invoke()
        assert _wait_for_text(root, window, "frame 2/2")

        pause_button = next(button for button in buttons if button.cget("text") == "Pause")
        pause_button.invoke()
        time.sleep(0.15)
        root.update()
        assert any("frame 2/2" in text for text in _texts(window))

        previous_button = next(button for button in buttons if button.cget("text") == "Frame ‹")
        previous_button.invoke()
        assert any("frame 1/2" in text for text in _texts(window))

        close_button = next(button for button in buttons if button.cget("text") == "Close")
        close_button.invoke()
        root.update()
        assert not window.winfo_exists()
    finally:
        root.destroy()
