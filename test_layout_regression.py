# -*- coding: utf-8 -*-
"""Real-Tk layout regression: a fixed-width ScrollableFrame must stay near its requested width."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import testenv  # noqa: E402,F401
import app  # noqa: E402

try:
    import tkinter as tk
    _ROOT = tk.Tk()
    _ROOT.withdraw()
except Exception:  # no display available
    _ROOT = None


@unittest.skipIf(_ROOT is None, "no display for real Tk")
class SidebarWidthTests(unittest.TestCase):
    def test_fixed_width_scrollable_frame_is_not_inflated_by_wide_children(self):
        root = tk.Toplevel(_ROOT)
        root.geometry("1100x600")
        pane = app.ScrollableFrame(root, width=250)
        pane.pack(side=tk.RIGHT, fill=tk.Y)
        # Same construction as the sidebar navigation pills: width=1 lets fill=X decide.
        for _ in range(3):
            tk.Canvas(pane.inner, width=1, height=44, highlightthickness=0).pack(fill=tk.X, padx=10, pady=3)
        root.update()
        try:
            self.assertLessEqual(pane.winfo_width(), 250 + 30)   # canvas + scrollbar, never the 10 cm default
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
