# -*- coding: utf-8 -*-
"""Real-Tk layout regression: a fixed-width ScrollableFrame must stay near its requested width."""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tempfile  # noqa: E402
import testenv  # noqa: E402
import app  # noqa: E402
import schoolpass_core as core  # noqa: E402

core.PBKDF2_ITERATIONS = 2000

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


@unittest.skipIf(_ROOT is None, "no display for real Tk")
class MainScrollTests(unittest.TestCase):
    def test_main_dashboard_scroll_region_is_maintained(self):
        """Binding <Configure> on the scroll frame's inner widget without add='+' once wiped the
        scroll region, leaving KPI cards and recent activity unreachable below the fold."""
        data = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / "data"
        for sub in ("prints", "backups", "logs"):
            (data / sub).mkdir(parents=True, exist_ok=True)
        core.DATA_DIR, core.DB_PATH, core.LOG_PATH = data, data / "schoolpass.sqlite3", data / "logs" / "schoolpass.log"
        core.init_db()
        admin_id, _ = core.bootstrap_admin("director", "المدير", "TestPassword123!")
        with core.db_connect() as conn:
            user = conn.execute("SELECT * FROM users WHERE id=?", (admin_id,)).fetchone()
        _ROOT.geometry("1180x500")
        ui = app.SchoolPassApp(_ROOT, user)
        self._ui = ui
        try:
            for _ in range(20):
                _ROOT.update()
            canvas = ui.main_scroll.canvas
            region = [int(float(v)) for v in str(canvas.cget("scrollregion")).split()]
            self.assertEqual(len(region), 4, "scroll region must be set")
            self.assertGreaterEqual(region[3], ui.content_frame.winfo_reqheight() - 2)
            self.assertLess(canvas.yview()[1], 1.0, "content taller than the window must be scrollable")
        finally:
            for child in list(_ROOT.winfo_children()):
                child.destroy()


    def test_logs_window_action_bar_is_fully_visible(self):
        """The pagination/export bar used to be packed after the expanding table and got squeezed out."""
        from tkinter import ttk, Toplevel
        data = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / "data"
        for sub in ("prints", "backups", "logs"):
            (data / sub).mkdir(parents=True, exist_ok=True)
        core.DATA_DIR, core.DB_PATH, core.LOG_PATH = data, data / "schoolpass.sqlite3", data / "logs" / "schoolpass.log"
        core.init_db()
        admin_id, _ = core.bootstrap_admin("director", "المدير", "TestPassword123!")
        with core.db_connect() as conn:
            user = conn.execute("SELECT * FROM users WHERE id=?", (admin_id,)).fetchone()
        _ROOT.geometry("1180x700")
        _ROOT.deiconify()
        _ROOT.update_idletasks()
        ui = app.SchoolPassApp(_ROOT, user)
        try:
            _ROOT.update()
            ui.open_logs()
            for _ in range(20):
                _ROOT.update()
            win = [w for w in _ROOT.winfo_children() if isinstance(w, Toplevel)][-1]
            win.geometry("1300x700")
            for _ in range(5):
                win.update_idletasks()
                _ROOT.update()
            buttons = []
            def walk(widget):
                for child in widget.winfo_children():
                    if isinstance(child, ttk.Button):
                        buttons.append(child)
                    walk(child)
            walk(win)
            self.assertGreaterEqual(len(buttons), 8)
            bottom = win.winfo_rooty() + win.winfo_height()
            for button in buttons:
                self.assertGreaterEqual(
                    button.winfo_width(), 60,
                    f"Button {button.cget('text')!r} is clipped: width={button.winfo_width()}, "
                    f"parent={button.master}, parent_width={button.master.winfo_width()}, "
                    f"window_width={win.winfo_width()}"
                )
                self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), bottom,
                                     f"Button {button.cget('text')!r} extends below the window")
        finally:
            for child in list(_ROOT.winfo_children()):
                child.destroy()


    def test_toplevel_geometry_is_screen_fit_and_centered_on_owner(self):
        """Oversized dialogs must be clamped to the display and centered without manual dragging."""
        from tkinter import Toplevel
        screen_w, screen_h = _ROOT.winfo_screenwidth(), _ROOT.winfo_screenheight()
        owner_w, owner_h = min(820, screen_w - 120), min(580, screen_h - 140)
        _ROOT.geometry(f"{owner_w}x{owner_h}+20+20")
        _ROOT.deiconify()
        _ROOT.update()
        win = Toplevel(_ROOT)
        win.geometry("620x420")
        for _ in range(8):
            _ROOT.update()
        time.sleep(0.12)  # allow the Windows window manager and delayed centering callback to finish
        _ROOT.update()
        try:
            owner_center_x = _ROOT.winfo_rootx() + _ROOT.winfo_width() / 2
            owner_center_y = _ROOT.winfo_rooty() + _ROOT.winfo_height() / 2
            dialog_center_x = win.winfo_rootx() + win.winfo_width() / 2
            dialog_center_y = win.winfo_rooty() + win.winfo_height() / 2
            self.assertLessEqual(abs(dialog_center_x - owner_center_x), 24)
            self.assertLessEqual(abs(dialog_center_y - owner_center_y), 24)
        finally:
            win.destroy()
        # An oversized dialog must open maximized on Windows rather than being
        # silently shrunk to a clipped fixed-size window.
        large = Toplevel(_ROOT)
        large.geometry("1800x1200")
        for _ in range(8):
            _ROOT.update()
        time.sleep(0.12)
        _ROOT.update()
        try:
            self.assertLessEqual(large.winfo_width(), screen_w + 2)
            self.assertLessEqual(large.winfo_height(), screen_h + 2)
            if sys.platform == "win32":
                self.assertEqual(large.state(), "zoomed")
        finally:
            large.destroy()
            _ROOT.withdraw()
        # Login/setup dialogs can be created while the Tk root is withdrawn.
        # They must center on the screen, not around the hidden 1x1 root.
        startup = Toplevel(_ROOT)
        startup.geometry("620x420")
        for _ in range(8):
            _ROOT.update()
        time.sleep(0.12)
        _ROOT.update()
        try:
            startup_center_x = startup.winfo_rootx() + startup.winfo_width() / 2
            startup_center_y = startup.winfo_rooty() + startup.winfo_height() / 2
            self.assertLessEqual(abs(startup_center_x - screen_w / 2), 24)
            self.assertLessEqual(abs(startup_center_y - screen_h / 2), 24)
        finally:
            startup.destroy()

    def test_stats_period_selector_is_shaped_and_actually_switches_the_chart(self):
        """The period combobox showed raw (reversed) Arabic and its selection never matched the logical
        keys, so the chart always stayed on 'week'; the legend labels were also drawn unshaped."""
        from tkinter import Canvas, ttk, Toplevel
        data = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / "data"
        for sub in ("prints", "backups", "logs"):
            (data / sub).mkdir(parents=True, exist_ok=True)
        core.DATA_DIR, core.DB_PATH, core.LOG_PATH = data, data / "schoolpass.sqlite3", data / "logs" / "schoolpass.log"
        core.init_db()
        admin_id, _ = core.bootstrap_admin("director", "المدير", "TestPassword123!")
        with core.db_connect() as conn:
            user = conn.execute("SELECT * FROM users WHERE id=?", (admin_id,)).fetchone()
        ui = app.SchoolPassApp(_ROOT, user)
        try:
            ui.show_stats()
            for _ in range(20):
                _ROOT.update()
            win = [w for w in _ROOT.winfo_children() if isinstance(w, Toplevel)][-1]
            found = {}
            def walk(widget):
                for child in widget.winfo_children():
                    if isinstance(child, ttk.Combobox):
                        found["combo"] = child
                    if isinstance(child, Canvas) and int(child.cget("height")) == 220:
                        found["chart"] = child
                    walk(child)
            walk(win)
            combo, chart = found["combo"], found["chart"]
            var_name = str(combo.cget("textvariable"))
            self.assertEqual(combo.tk.globalgetvar(var_name), app.rtl_display("الأسبوع"))
            def labels():
                return [chart.itemcget(i, "text") for i in chart.find_all() if chart.type(i) == "text"]
            week_labels = labels()
            self.assertIn(app.rtl_display("تأخر"), week_labels)
            combo.tk.globalsetvar(var_name, app.rtl_display("الشهر"))   # what picking an entry does
            combo.event_generate("<<ComboboxSelected>>")
            for _ in range(10):
                _ROOT.update()
            month_labels = labels()
            # A month view contains only dates from day 1 to today. Early in a
            # month it can legitimately have fewer visible tick labels than a
            # 7-day view, so verify the actual month boundaries rather than
            # assuming the month is always longer than a week.
            from datetime import date
            first_day = date.today().replace(day=1).strftime("%d/%m")
            today_label = date.today().strftime("%d/%m")
            self.assertIn(first_day, month_labels)
            self.assertIn(today_label, month_labels)
            self.assertNotEqual(month_labels, week_labels, "selecting month must redraw the chart with month dates")
        finally:
            for child in list(_ROOT.winfo_children()):
                child.destroy()


    def _make_ui(self):
        data = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / "data"
        for sub in ("prints", "backups", "logs"):
            (data / sub).mkdir(parents=True, exist_ok=True)
        core.DATA_DIR, core.DB_PATH, core.LOG_PATH = data, data / "schoolpass.sqlite3", data / "logs" / "schoolpass.log"
        core.init_db()
        admin_id, _ = core.bootstrap_admin("director", "المدير", "TestPassword123!")
        with core.db_connect() as conn:
            user = conn.execute("SELECT * FROM users WHERE id=?", (admin_id,)).fetchone()
        return app.SchoolPassApp(_ROOT, user)

    def test_ctrl_f_opens_search_without_error_and_forms_are_not_duplicated(self):
        """Ctrl+F used to raise AttributeError (no quick_search_entry any more) and every Ctrl+1..4 /
        tile click stacked another issue form on top of the previous one."""
        from tkinter import Toplevel
        errors = []
        _ROOT.report_callback_exception = lambda exc, val, tb: errors.append(f"{exc.__name__}: {val}")
        ui = self._make_ui()
        tops = lambda: [w for w in _ROOT.winfo_children() if isinstance(w, Toplevel)]
        try:
            _ROOT.deiconify()          # key events are only delivered to a mapped, focused window
            for _ in range(20):
                _ROOT.update()
            _ROOT.focus_force()
            _ROOT.update()
            _ROOT.event_generate("<Control-Key-f>")
            for _ in range(10):
                _ROOT.update()
            self.assertEqual(errors, [])
            self.assertEqual(len(tops()), 1, "Ctrl+F opens the searchable operations log")
            for window in tops():
                window.destroy()
            for _ in range(3):
                _ROOT.event_generate("<Control-Key-1>")
                for _ in range(5):
                    _ROOT.update()
            _ROOT.event_generate("<Control-Key-3>")
            for _ in range(5):
                _ROOT.update()
            self.assertEqual(errors, [])
            self.assertEqual(len(tops()), 1, "repeated shortcuts must focus the open form, not stack new ones")
        finally:
            _ROOT.withdraw()
            for child in list(_ROOT.winfo_children()):
                child.destroy()


if __name__ == "__main__":
    unittest.main()
