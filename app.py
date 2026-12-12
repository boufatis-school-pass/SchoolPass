# -*- coding: utf-8 -*-
"""SchoolPass — Windows GUI (Tkinter). All business rules and permission checks live in schoolpass_core.py."""
from __future__ import annotations

import json
import hashlib
import tempfile
import subprocess
import os
import sys
import time
import re
import weakref
import calendar as calendar_module
import webbrowser
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from datetime import datetime, date
from pathlib import Path
from tkinter import (
    Tk, Toplevel, StringVar, BooleanVar, messagebox, filedialog, colorchooser,
    END, BOTH, LEFT, RIGHT, X, Y, E, Canvas
)
from tkinter import ttk

import schoolpass_core as core
from schoolpass_core import (
    APP_VERSION, SCHOOL_NAME, AUTO_LOCK_SECONDS, DATA_DIR, LOG_PATH,
    PermissionDenied, db_connect, setting, set_setting, audit, date_today, now_iso,
    kind_label, status_label, student_name, record_by_id, get_user,
)

USER_ERRORS = (ValueError, RuntimeError, PermissionDenied, FileNotFoundError, OSError)
_INSTANCE_LOCK = None


# ---------------------------------------------------------------- UI helpers
def _dialog_accent_color() -> str:
    try:
        primary, _secondary = core.get_theme_colors()
        # The old default blue is replaced by the new emerald identity while
        # administrator-selected accent colors remain respected.
        return "#16836F" if primary.upper() == "#185A8D" else primary
    except Exception:
        return "#16836F"


def _center_toplevel(win) -> None:
    """Center the visible client area over its owner, accounting for native window frames."""
    try:
        win.update_idletasks()
        width, height = int(win.winfo_width()), int(win.winfo_height())
        if width <= 1 or height <= 1:
            geometry = str(win.geometry() or "")
            match = re.match(r"^(\d+)x(\d+)", geometry)
            if match:
                width, height = int(match.group(1)), int(match.group(2))
        screen_w = int(win.winfo_screenwidth() or 1366)
        screen_h = int(win.winfo_screenheight() or 768)

        # On Windows, geometry(+x+y) positions the decorated outer window,
        # while winfo_rootx/y report the client area's origin. Compensate for
        # title bar and border insets so the actual dialog content is centered.
        frame_left = frame_top = 0
        try:
            current_geometry = str(win.geometry() or "")
            current_position = re.match(r"^\d+x\d+([+-]\d+)([+-]\d+)$", current_geometry)
            if current_position:
                frame_left = max(0, int(win.winfo_rootx()) - int(current_position.group(1)))
                frame_top = max(0, int(win.winfo_rooty()) - int(current_position.group(2)))
        except Exception:
            pass

        parent = getattr(win, "master", None)
        if callable(parent):
            parent = None
        try:
            if parent is not None and parent.winfo_exists():
                parent.update_idletasks()
                parent_width = int(parent.winfo_width())
                parent_height = int(parent.winfo_height())
                # At application startup the hidden root can be only 1x1.
                # Center against an owner only when that owner is actually visible.
                if parent.winfo_viewable() and parent_width > 1 and parent_height > 1:
                    x = int(parent.winfo_rootx()) + (parent_width - width) // 2 - frame_left
                    y = int(parent.winfo_rooty()) + (parent_height - height) // 2 - frame_top
                else:
                    x = (screen_w - width) // 2 - frame_left
                    y = (screen_h - height) // 2 - frame_top
            else:
                x = (screen_w - width) // 2 - frame_left
                y = (screen_h - height) // 2 - frame_top
        except Exception:
            x = (screen_w - width) // 2 - frame_left
            y = (screen_h - height) // 2 - frame_top

        x = max(8 - frame_left, min(x, max(8 - frame_left, screen_w - width - frame_left - 8)))
        y = max(8 - frame_top, min(y, max(8 - frame_top, screen_h - height - frame_top - 42)))
        win.geometry(f"+{x}+{y}")
    except Exception:
        # Centering is an enhancement; never prevent a dialog from opening.
        pass

def add_dialog_header(parent, title: str, subtitle: str = ""):
    """Add the branded, high-contrast header used by modern modal windows."""
    header = ttk.Frame(parent, style="DialogHeader.TFrame")
    header.pack(fill=X, padx=14, pady=(14, 0))
    ttk.Label(header, text=title, style="DialogHeaderTitle.TLabel").pack(anchor=E, padx=16, pady=(11, 2))
    if subtitle:
        ttk.Label(header, text=subtitle, style="DialogHeaderSubtitle.TLabel",
                  justify="right", wraplength=760).pack(anchor=E, padx=16, pady=(0, 11))
    else:
        ttk.Frame(header, height=7, style="DialogHeader.TFrame").pack(fill=X)
    return header


def _window_background() -> str:
    try:
        if core.setting('theme', 'light') == 'dark':
            return '#111827'
        _primary, secondary = core.get_theme_colors()
        return _blend_color(secondary, '#F3F5F7', 0.12)
    except Exception:
        return '#F3F5F7'


def application_asset_path(name: str) -> Path:
    """Locate bundled assets in both source runs and PyInstaller onedir builds."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / name

def apply_application_icon(win) -> None:
    icon_path = application_asset_path("app.ico")
    try:
        if icon_path.is_file():
            win.iconbitmap(default=str(icon_path))
    except Exception:
        # Window managers other than Windows may not support ICO files.
        pass


def configure_window(win, title: str, geometry: str = '900x620'):
    """Configure a resizable window without imposing a larger minimum than its screen."""
    win.title(title)
    apply_application_icon(win)
    win.geometry(geometry)
    try:
        match = re.match(r'^(\d+)x(\d+)', str(geometry))
        requested_w, requested_h = (int(match.group(1)), int(match.group(2))) if match else (900, 620)
        screen_w = int(win.winfo_screenwidth() or 1366)
        screen_h = int(win.winfo_screenheight() or 768)
        min_w = min(requested_w, max(440, screen_w - 100))
        min_h = min(requested_h, max(260, screen_h - 120))
        win.minsize(min_w, min_h)
        win.resizable(True, True)
    except Exception:
        try:
            win.minsize(min(760, 900), min(520, 620))
        except Exception:
            pass
    try:
        win.configure(background=_window_background())
    except Exception:
        pass


def _shade(hex_color: str, factor: float = 0.82) -> str:
    """Darken a validated #RRGGBB color for hover states."""
    value = hex_color.lstrip('#')
    rgb = [int(value[i:i + 2], 16) for i in (0, 2, 4)]
    return '#%02X%02X%02X' % tuple(max(0, min(255, int(c * factor))) for c in rgb)


def _blend_color(color: str, neutral: str = '#F3F5F7', strength: float = 0.12) -> str:
    """Blend a saved accent into a neutral surface without overpowering the UI."""
    try:
        a = [int(color.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)]
        b = [int(neutral.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)]
        return '#%02X%02X%02X' % tuple(round(base * (1 - strength) + tint * strength)
                                         for tint, base in zip(a, b))
    except (TypeError, ValueError, IndexError):
        return neutral


def _text_on(hex_color: str) -> str:
    return core.text_color_for(hex_color)


def _install_toplevel_background():
    """Apply the selected secondary color to every Tk top-level, not only the main window."""
    if getattr(Toplevel, '_schoolpass_theme_installed', False):
        return
    original_init = Toplevel.__init__
    original_geometry = getattr(Toplevel, 'geometry', None)
    original_minsize = getattr(Toplevel, 'minsize', None)

    def themed_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        try:
            self.configure(background=_window_background())
            # A slim brand accent is placed rather than packed, so it does not
            # conflict with pack/grid layouts used by existing dialogs.
            accent = Canvas(self, height=6, highlightthickness=0, bd=0,
                            background=_dialog_accent_color())
            accent.place(x=0, y=0, relwidth=1, height=6)
            self._schoolpass_accent = accent
        except Exception:
            pass

    def screen_fit_geometry(self, *args):
        # Size every dialog for the real display. Large workflows (logs, reports,
        # attendance forms) open maximized automatically instead of appearing
        # clipped and forcing the user to discover the maximize button.
        maximize_after_open = False
        if args and isinstance(args[0], str):
            match = re.match(r'^(\d+)x(\d+)(.*)$', args[0])
            if match:
                try:
                    screen_w = int(self.winfo_screenwidth() or 1366)
                    screen_h = int(self.winfo_screenheight() or 768)
                    available_w = max(360, screen_w - 70)
                    available_h = max(300, screen_h - 90)
                    requested_w, requested_h = int(match.group(1)), int(match.group(2))
                    maximize_after_open = requested_w > available_w or requested_h > available_h
                    width = min(requested_w, available_w)
                    height = min(requested_h, available_h)
                    args = (f'{width}x{height}{match.group(3)}',) + args[1:]
                except Exception:
                    pass
        if callable(original_geometry):
            result = original_geometry(self, *args)
            try:
                if args and isinstance(args[0], str) and re.fullmatch(r'\d+x\d+', args[0]):
                    def finish_geometry(window=self, maximize=maximize_after_open):
                        opened_full = False
                        if maximize:
                            try:
                                if os.name == 'nt':
                                    window.state('zoomed')
                                else:
                                    window.attributes('-zoomed', True)
                                opened_full = True
                            except Exception:
                                opened_full = False
                        if not opened_full:
                            _center_toplevel(window)
                    # Wait until the native window manager has mapped the
                    # Toplevel; centering during the idle phase can be
                    # overwritten by the first Windows placement event.
                    self.after(80, finish_geometry)
            except Exception:
                pass
            return result
        return None

    def screen_fit_minsize(self, width=None, height=None):
        try:
            screen_w = int(self.winfo_screenwidth() or 1366)
            screen_h = int(self.winfo_screenheight() or 768)
            if width is not None:
                width = min(int(width), max(360, screen_w - 70))
            if height is not None:
                height = min(int(height), max(300, screen_h - 90))
        except Exception:
            pass
        if callable(original_minsize):
            return original_minsize(self, width, height)
        return None

    Toplevel.__init__ = themed_init
    if callable(original_geometry):
        Toplevel.geometry = screen_fit_geometry
    if callable(original_minsize):
        Toplevel.minsize = screen_fit_minsize
    Toplevel._schoolpass_theme_installed = True

_install_toplevel_background()


UI_FONT_FAMILY = 'Segoe UI'


def _configure_arabic_fonts(root: Tk) -> str:
    """Choose a Windows font with dependable Arabic glyph coverage and apply it globally."""
    global UI_FONT_FAMILY
    try:
        available = {str(name).casefold(): str(name) for name in root.tk.call('font', 'families')}
        for candidate in ('Segoe UI', 'Tahoma', 'Arial'):
            if candidate.casefold() in available:
                UI_FONT_FAMILY = available[candidate.casefold()]
                break
        else:
            UI_FONT_FAMILY = 'TkDefaultFont'
        for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont', 'TkCaptionFont'):
            try:
                root.tk.call('font', 'configure', name, '-family', UI_FONT_FAMILY, '-size', 10)
            except Exception:
                pass
        root.option_add('*Font', (UI_FONT_FAMILY, 10))
    except Exception:
        UI_FONT_FAMILY = 'Segoe UI'
    return UI_FONT_FAMILY


def make_style(root: Tk, primary: str | None = None, secondary: str | None = None):
    """Apply the institutional light/dark visual system using readable contrast."""
    _configure_arabic_fonts(root)
    style = ttk.Style(root)
    try:
        style.theme_use('clam')
    except Exception:
        pass
    try:
        dark = core.setting('theme', 'light') == 'dark'
        saved_primary, saved_secondary = core.get_theme_colors()
    except Exception:
        dark = False
        saved_primary, saved_secondary = '#103E34', '#F2F6F4'
    # SchoolPass 4.11 visual identity: calm emerald + neutral surfaces.
    # Keep legacy institutional colors from recoloring the entire application chrome.
    # Preserve an administrator's custom accent. Only migrate the untouched
    # legacy blue default to the new emerald product identity.
    primary_color = primary or ('#16836F' if saved_primary.upper() == '#185A8D' else saved_primary)
    secondary_color = secondary or saved_secondary
    try:
        primary_color = core._validate_hex_color(primary_color, 'اللون الرئيسي')
        secondary_color = core._validate_hex_color(secondary_color, 'اللون الثانوي')
    except Exception:
        primary_color, secondary_color = '#103E34', '#F2F6F4'
    if dark:
        palette = {
            'bg': '#111827', 'surface': '#1B2535', 'ink': '#F3F6FA', 'muted': '#AAB6C5',
            'green': _shade(primary_color, 0.58), 'green2': primary_color, 'green_soft': '#203B43',
            'gold': '#E5B85C', 'border': '#334155', 'sidebar_text': '#F8FAFC',
            'sidebar_muted': '#B9C6D5', 'alert_bg': '#49351F', 'alert_fg': '#FFD49B',
            'good_bg': '#173D35', 'good_fg': '#9CE4CA', 'field': '#202D40',
            'heading': '#263449', 'selected': '#294B52', 'canvas': '#1B2535'
        }
    else:
        palette = {
            'bg': _blend_color(secondary_color, '#F3F5F7', 0.12), 'surface': '#FFFFFF', 'ink': '#17212B', 'muted': '#64748B',
            'green': _shade(primary_color, 0.78), 'green2': primary_color, 'green_soft': '#E5F3EF',
            'gold': '#E6B85C', 'border': '#E2E8F0', 'sidebar_text': '#FFFFFF',
            'sidebar_muted': '#C8D8D5', 'alert_bg': '#FFF5E8', 'alert_fg': '#92520A',
            'good_bg': '#E8F5EE', 'good_fg': '#176B4B', 'field': '#FFFFFF',
            'heading': '#F0F3F6', 'selected': '#DCEFE9', 'canvas': '#FFFFFF'
        }
    root._schoolpass_palette = dict(palette)
    bg, surface, ink, muted = palette['bg'], palette['surface'], palette['ink'], palette['muted']
    green, green2, gold, border = palette['green'], palette['green2'], palette['gold'], palette['border']
    root.configure(background=bg)
    style.configure('.', font=(UI_FONT_FAMILY, 10), foreground=ink)
    style.configure('TFrame', background=bg)
    # Modal windows use a layered palette instead of a blank white canvas.
    style.configure('DialogHeader.TFrame', background=green, padding=(0, 2))
    style.configure('DialogHeaderTitle.TLabel', background=green, foreground='#FFFFFF',
                    font=(UI_FONT_FAMILY, 17, 'bold'), anchor='e')
    style.configure('DialogHeaderSubtitle.TLabel', background=green, foreground='#E2EFE9',
                    font=(UI_FONT_FAMILY, 10, 'bold'), anchor='e')
    style.configure('DialogBody.TFrame', background=bg)
    style.configure('DialogCard.TFrame', background=surface, padding=(14, 12), relief='flat')
    style.configure('DialogPrompt.TLabel', background=surface, foreground=ink,
                    font=(UI_FONT_FAMILY, 11, 'bold'), anchor='e')
    style.configure('DialogHint.TLabel', background=surface, foreground=muted,
                    font=(UI_FONT_FAMILY, 10, 'bold'), anchor='e')
    style.configure('Surface.TFrame', background=surface, relief='flat')
    style.configure('Sidebar.TFrame', background=green)
    style.configure('TLabel', background=bg, foreground=ink, font=(UI_FONT_FAMILY, 10), anchor='e')
    style.configure('Title.TLabel', background=bg, foreground=green2 if dark else green, font=(UI_FONT_FAMILY, 21, 'bold'))
    style.configure('Subtitle.TLabel', background=bg, foreground=muted, font=(UI_FONT_FAMILY, 10))
    style.configure('Badge.TLabel', background=palette['green_soft'], foreground=palette['sidebar_text'] if dark else green,
                    padding=(9, 6), font=(UI_FONT_FAMILY, 9, 'bold'))
    style.configure('Hint.TLabel', background=surface, foreground=muted, font=(UI_FONT_FAMILY, 9))
    style.configure('Status.TLabel', background=palette['green_soft'], foreground=ink, anchor='e', padding=(12, 6))
    style.configure('Section.TLabel', background=surface, foreground=green2 if dark else green, font=(UI_FONT_FAMILY, 15, 'bold'))
    style.configure('CardTitle.TLabel', background=surface, foreground=muted, font=(UI_FONT_FAMILY, 10, 'bold'))
    style.configure('CardValue.TLabel', background=surface, foreground=palette['sidebar_muted'] if dark else green, font=(UI_FONT_FAMILY, 28, 'bold'))
    style.configure('SidebarTitle.TLabel', background=green, foreground=palette['sidebar_text'], font=(UI_FONT_FAMILY, 20, 'bold'))
    style.configure('SidebarSub.TLabel', background=green, foreground=palette['sidebar_muted'], font=(UI_FONT_FAMILY, 10, 'bold'))
    style.configure('Nav.TButton', background=green, foreground='#EAF3EF', borderwidth=0,
                    focusthickness=0, padding=(12, 10), anchor='e', font=(UI_FONT_FAMILY, 10, 'bold'))
    style.map('Nav.TButton', background=[('active', '#28624E' if dark else '#1B5B4A'), ('pressed', '#0B3028')],
              foreground=[('active', '#FFFFFF')])
    style.configure('TButton', background=palette['heading'], foreground=ink, borderwidth=0,
                    focusthickness=0, padding=(12, 9), font=(UI_FONT_FAMILY, 10, 'bold'))
    style.map('TButton', background=[('active', palette['selected']), ('pressed', palette['selected'])])
    style.configure('Accent.TButton', background=green2, foreground='#FFFFFF', borderwidth=0,
                    focusthickness=0, padding=(14, 10), font=(UI_FONT_FAMILY, 11, 'bold'))
    style.map('Accent.TButton', background=[('active', '#23775B'), ('pressed', '#14523E')],
              foreground=[('disabled', '#D6E2DD')])
    style.configure('Gold.TButton', background=gold, foreground='#27372F', borderwidth=0,
                    padding=(13, 9), font=(UI_FONT_FAMILY, 10, 'bold'))
    style.map('Gold.TButton', background=[('active', '#CDA849'), ('pressed', '#B99036')])
    style.configure('Treeview', font=(UI_FONT_FAMILY, 10), rowheight=38, background=surface,
                    fieldbackground=surface, foreground=ink, borderwidth=0, relief='flat')
    style.configure('Treeview.Heading', font=(UI_FONT_FAMILY, 10, 'bold'), background=palette['heading'],
                    foreground=ink, padding=(8, 8), relief='flat')
    style.map('Treeview', background=[('selected', palette['selected'])], foreground=[('selected', ink)])
    style.configure('TEntry', font=(UI_FONT_FAMILY, 10), padding=(10, 8), fieldbackground=palette['field'], foreground=ink, borderwidth=1, relief='solid', lightcolor=border, darkcolor=border)
    style.map('TEntry', fieldbackground=[('focus', palette['field'])], lightcolor=[('focus', green2)], darkcolor=[('focus', green2)])
    style.configure('TCombobox', font=(UI_FONT_FAMILY, 10), padding=(10, 8), fieldbackground=palette['field'], foreground=ink, borderwidth=1, relief='solid', lightcolor=border, darkcolor=border)
    style.map('TCombobox', fieldbackground=[('readonly', palette['field']), ('focus', palette['field'])], lightcolor=[('focus', green2)], darkcolor=[('focus', green2)])
    style.configure('TNotebook', background=bg, borderwidth=0)
    style.configure('TNotebook.Tab', padding=(15, 10), font=(UI_FONT_FAMILY, 9, 'bold'))
    style.configure('Horizontal.TProgressbar', troughcolor=border, background=green2)
    style.configure('Vertical.TScrollbar', background=palette['heading'], troughcolor=bg,
                    bordercolor=bg, arrowcolor=muted, width=11)
    style.configure('Horizontal.TScrollbar', background=palette['heading'], troughcolor=bg,
                    bordercolor=bg, arrowcolor=muted, width=11)
    style.map('TCombobox', fieldbackground=[('readonly', palette['field'])],
              foreground=[('readonly', ink)])
    style.map('TNotebook.Tab', background=[('selected', surface), ('active', palette['selected'])],
              foreground=[('selected', green if not dark else palette['sidebar_text'])])
    style.configure('Alert.TLabel', background=palette['alert_bg'], foreground=palette['alert_fg'], padding=(9, 6), font=(UI_FONT_FAMILY, 9, 'bold'))
    style.configure('Good.TLabel', background=palette['good_bg'], foreground=palette['good_fg'], padding=(9, 6), font=(UI_FONT_FAMILY, 9, 'bold'))


 # Windows native text controls perform Arabic shaping themselves.
# Pre-shaping/reordering text with python-bidi causes a second pass and
# scrambles Arabic labels and native message boxes.
RTL_SHAPING_ENABLED = os.name != 'nt'

def _audit_row_matches(values, query: str) -> bool:
    """Match an audit row against Arabic/Latin text and normalise Arabic-Indic digits."""
    normalized_query = core.normalize_digits(str(query or "")).strip().casefold()
    if not normalized_query:
        return True
    searchable = core.normalize_digits(" ".join(str(value or "") for value in values)).casefold()
    return normalized_query in searchable


def rtl_display(value) -> str:
    """Return a Tk-ready Arabic visual string exactly once; preserve logical data elsewhere."""
    text = str(value if value is not None else '')
    if not text or not RTL_SHAPING_ENABLED:
        return text
    # python-bidi/arabic-reshaper output presentation-form code points. Detect them
    # to prevent a second shaping/reordering pass when a widget is reconfigured.
    if any(0xFB50 <= ord(ch) <= 0xFDFF or 0xFE70 <= ord(ch) <= 0xFEFF for ch in text):
        return text
    has_arabic = any(0x0600 <= ord(ch) <= 0x06FF or 0x0750 <= ord(ch) <= 0x077F or
                     0x08A0 <= ord(ch) <= 0x08FF for ch in text)
    if not has_arabic:
        return text
    try:
        return "\n".join(core._arabic_visual(line) if line.strip() else line for line in text.split("\n"))
    except (ImportError, RuntimeError, ValueError):
        return text

def _wrap_messageboxes_once():
    """Make every Tk message box use the same Arabic shaping path."""
    if getattr(messagebox, '_schoolpass_rtl_wrapped', False):
        return
    for _name in ('showinfo','showwarning','showerror','askyesno','askokcancel','askretrycancel','askyesnocancel'):
        _original = getattr(messagebox, _name)
        def _make(original):
            def _wrapped(title=None, message=None, *args, **kwargs):
                return original(rtl_display(title) if title is not None else title,
                                rtl_display(message) if message is not None else message, *args, **kwargs)
            return _wrapped
        setattr(messagebox, _name, _make(_original))
    messagebox._schoolpass_rtl_wrapped = True

_wrap_messageboxes_once()


class DisplayStringVar(StringVar):
    """StringVar for read-only labels; input variables must remain logical/unmodified."""
    def set(self, value):
        super().set(rtl_display(value))


class ComboStringVar(StringVar):
    """Store/read logical Arabic values while Tk displays shaped visual strings."""
    def __init__(self, values, master=None, value=''):
        self._logical_to_display = {str(item): rtl_display(item) for item in values}
        self._display_to_logical = {display: logical for logical, display in self._logical_to_display.items()}
        super().__init__(master=master, value=self._logical_to_display.get(str(value), rtl_display(value)))

    def get(self):
        value = super().get()
        return self._display_to_logical.get(value, value)

    def set(self, value):
        super().set(self._logical_to_display.get(str(value), rtl_display(value)))


def _install_rtl_widget_adapters():
    """Shape static labels/buttons, table text and read-only combo choices in Tk."""
    if getattr(ttk, '_schoolpass_rtl_installed', False):
        return

    for class_name in ('Label', 'Button', 'Checkbutton', 'Radiobutton'):
        if not hasattr(ttk, class_name):
            continue
        original = getattr(ttk, class_name)

        class ArabicTextWidget(original):
            def __init__(self, master=None, _is_label=(class_name == 'Label'), **kwargs):
                text = kwargs.get('text')
                if isinstance(text, str):
                    kwargs['text'] = rtl_display(text)
                    if _is_label and any(0x0600 <= ord(ch) <= 0x06FF for ch in text):
                        kwargs.setdefault('anchor', E)
                        kwargs.setdefault('justify', 'right')
                super().__init__(master, **kwargs)

            def configure(self, cnf=None, _is_label=(class_name == 'Label'), **kwargs):
                if isinstance(cnf, dict):
                    cnf = dict(cnf)
                    text = cnf.get('text')
                    if isinstance(text, str):
                        cnf['text'] = rtl_display(text)
                        if _is_label and any(0x0600 <= ord(ch) <= 0x06FF for ch in text):
                            cnf.setdefault('anchor', E)
                            cnf.setdefault('justify', 'right')
                text = kwargs.get('text')
                if isinstance(text, str):
                    kwargs['text'] = rtl_display(text)
                    if _is_label and any(0x0600 <= ord(ch) <= 0x06FF for ch in text):
                        kwargs.setdefault('anchor', E)
                        kwargs.setdefault('justify', 'right')
                return super().configure(cnf, **kwargs)

            config = configure

        ArabicTextWidget.__name__ = f'ArabicAware{class_name}'
        setattr(ttk, class_name, ArabicTextWidget)

    original_entry = ttk.Entry

    class ArabicAwareEntry(original_entry):
        def __init__(self, master=None, *args, **kwargs):
            kwargs.setdefault('justify', 'right')
            # ttk.Combobox inherits from the original ttk.Entry, but its
            # __init__ resolves ttk.Entry through the module at runtime.
            # Since ttk.Entry is replaced below, calling super() here would
            # reject a Combobox instance (it is not an ArabicAwareEntry).
            # Invoke the original Entry initializer directly instead.
            original_entry.__init__(self, master, *args, **kwargs)

    ttk.Entry = ArabicAwareEntry

    original_combo = ttk.Combobox

    class ArabicAwareCombobox(original_combo):
        def __init__(self, master=None, *args, **kwargs):
            kwargs.setdefault('justify', 'right')
            self._schoolpass_original_values = tuple(kwargs.get('values', ()))
            self._schoolpass_display_to_logical = {rtl_display(v): str(v) for v in self._schoolpass_original_values}
            self._schoolpass_logical_to_display = {str(v): rtl_display(v) for v in self._schoolpass_original_values}
            if 'values' in kwargs:
                kwargs['values'] = tuple(self._schoolpass_logical_to_display[str(v)] for v in self._schoolpass_original_values)
            super().__init__(master, *args, **kwargs)

        def get(self):
            value = super().get()
            return self._schoolpass_display_to_logical.get(value, value)

        def set(self, value):
            super().set(self._schoolpass_logical_to_display.get(str(value), rtl_display(value)))

    ttk.Combobox = ArabicAwareCombobox

    original_tree = ttk.Treeview

    class ArabicAwareTreeview(original_tree):
        def __init__(self, *args, **kwargs):
            self._schoolpass_logical_values = {}
            super().__init__(*args, **kwargs)

        def heading(self, column, option=None, **kwargs):
            text = kwargs.get('text')
            if isinstance(text, str):
                kwargs['text'] = rtl_display(text)
                if any(0x0600 <= ord(ch) <= 0x06FF for ch in text):
                    kwargs.setdefault('anchor', E)
            return super().heading(column, option, **kwargs)

        def insert(self, parent, index, iid=None, **kwargs):
            logical = tuple(kwargs.get('values', ()))
            if 'values' in kwargs:
                kwargs['values'] = tuple(rtl_display(v) if isinstance(v, str) else v for v in logical)
            result = super().insert(parent, index, iid=iid, **kwargs)
            self._schoolpass_logical_values[result] = logical
            return result

        def item(self, item, option=None, **kwargs):
            if 'values' in kwargs:
                logical = tuple(kwargs['values'])
                self._schoolpass_logical_values[item] = logical
                kwargs['values'] = tuple(rtl_display(v) if isinstance(v, str) else v for v in logical)
            result = super().item(item, option, **kwargs)
            if option == 'values':
                return self._schoolpass_logical_values.get(item, result)
            if option is None and isinstance(result, dict) and 'values' in result:
                result['values'] = self._schoolpass_logical_values.get(item, result['values'])
            return result

        def set(self, item, column=None, value=None):
            columns = tuple(self.cget('columns'))
            logical = list(self._schoolpass_logical_values.get(item, ()))
            if value is not None:
                display = rtl_display(value) if isinstance(value, str) else value
                result = super().set(item, column, display)
                try:
                    index = columns.index(column) if isinstance(column, str) else int(column)
                    while len(logical) <= index:
                        logical.append('')
                    logical[index] = value
                    self._schoolpass_logical_values[item] = tuple(logical)
                except (ValueError, TypeError):
                    pass
                return result
            if column is None:
                visual = super().set(item)
                return {name: self.set(item, name) for name in visual}
            try:
                index = columns.index(column) if isinstance(column, str) else int(column)
                if index < len(logical):
                    return logical[index]
            except (ValueError, TypeError):
                pass
            return super().set(item, column)

        def delete(self, *items):
            for item in items:
                self._schoolpass_logical_values.pop(item, None)
            return super().delete(*items)

    ttk._schoolpass_rtl_installed = True


_install_rtl_widget_adapters()


# One global wheel dispatcher prevents every scrollable dialog from installing
# another three all-widget bindings. Closed windows are released automatically.
_SCROLLABLE_FRAMES = weakref.WeakSet()
_SCROLL_WHEEL_INSTALLED = False


def _dispatch_scroll_wheel(event):
    frames = tuple(_SCROLLABLE_FRAMES)
    node = getattr(event, 'widget', None)
    # Walk from the pointer widget outward so nested scroll areas choose the
    # nearest owner rather than an arbitrary outer container.
    while node is not None:
        for frame in frames:
            if node is frame.inner or node is frame.canvas:
                return frame._on_mousewheel(event)
        try:
            node = node.master
        except Exception:
            node = None
    return None


class ScrollableFrame(ttk.Frame):
    """A width-following vertical content area with reliable Windows mouse-wheel scrolling."""
    def __init__(self, master, *, inner_style='TFrame', canvas_background=None, width=None, **kwargs):
        super().__init__(master, width=width, **kwargs)
        # A Canvas requests ~10 cm by default and Frame(width=) is ignored while children propagate size,
        # so an explicit width must be forwarded to the canvas or the pane stays ~400 px wide.
        canvas_options = {'width': int(width)} if width else {}
        self.canvas = Canvas(self, highlightthickness=0, bd=0, **canvas_options,
                             background=canvas_background or _window_background())
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side=RIGHT, fill=Y)
        self.canvas.pack(side=LEFT, fill=BOTH, expand=True)
        self.inner = ttk.Frame(self.canvas, style=inner_style)
        self._window_id = self.canvas.create_window((0, 0), window=self.inner, anchor='nw')
        self.inner.bind('<Configure>', self._update_scroll_region)
        self.canvas.bind('<Configure>', self._fit_inner_width)
        global _SCROLL_WHEEL_INSTALLED
        _SCROLLABLE_FRAMES.add(self)
        if not _SCROLL_WHEEL_INSTALLED:
            self.bind_all('<MouseWheel>', _dispatch_scroll_wheel, add='+')
            self.bind_all('<Button-4>', _dispatch_scroll_wheel, add='+')
            self.bind_all('<Button-5>', _dispatch_scroll_wheel, add='+')
            _SCROLL_WHEEL_INSTALLED = True

    def _update_scroll_region(self, _event=None):
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox('all'))
        except Exception:
            pass

    def _fit_inner_width(self, event=None):
        try:
            width = int(getattr(event, 'width', 0) or self.canvas.winfo_width())
            self.canvas.itemconfigure(self._window_id, width=max(1, width))
        except Exception:
            pass

    def set_canvas_background(self, color):
        try:
            self.canvas.configure(background=color)
        except Exception:
            pass

    def _on_mousewheel(self, event):
        # Only scroll the container under the pointer; leave tables, text boxes,
        # combo boxes and entries to their own native scrolling/selection behavior.
        node = getattr(event, 'widget', None)
        inside = False
        while node is not None:
            if node is self.inner or node is self.canvas:
                inside = True
                break
            try:
                parent = node.master
            except Exception:
                parent = None
            if callable(parent):
                parent = None
            node = parent
        if not inside:
            return None
        try:
            widget_class = str(event.widget.winfo_class()).lower()
        except Exception:
            widget_class = type(getattr(event, 'widget', None)).__name__.lower()
        if any(name in widget_class for name in ('treeview', 'entry', 'combobox', 'text', 'listbox', 'scrollbar')):
            return None
        number = getattr(event, 'num', None)
        if number == 4:
            units = -3
        elif number == 5:
            units = 3
        else:
            delta = int(getattr(event, 'delta', 0) or 0)
            if not delta:
                return None
            units = -int(delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        try:
            self.canvas.yview_scroll(units, 'units')
            return 'break'
        except Exception:
            return None


def show_error(parent, title: str, exc: Exception):
    messagebox.showerror(title, str(exc), parent=parent)


def ask_password(parent, title: str, prompt: str) -> str | None:
    dialog = Toplevel(parent)
    dialog.title(title)
    dialog.geometry('460x235')
    dialog.transient(parent)
    dialog.grab_set()
    add_dialog_header(dialog, title, "أدخل كلمة المرور للمتابعة")
    body = ttk.Frame(dialog, style='DialogCard.TFrame')
    body.pack(fill=BOTH, expand=True, padx=16, pady=14)
    ttk.Label(body, text=prompt, style='DialogPrompt.TLabel').pack(anchor=E, pady=(0, 9))
    result = {'value': None}
    v = StringVar()
    ent = ttk.Entry(body, textvariable=v, show='●', width=36, justify='right')
    ent.pack(fill=X, pady=5)

    def ok():
        result['value'] = v.get()
        dialog.destroy()
    bar = ttk.Frame(body, style='DialogCard.TFrame')
    bar.pack(fill=X, pady=(12, 0))
    ttk.Button(bar, text='متابعة', command=ok, style='Accent.TButton').pack(side=RIGHT, padx=5)
    ttk.Button(bar, text='إلغاء دون حفظ', command=dialog.destroy).pack(side=RIGHT, padx=5)
    ent.bind('<Return>', lambda _e: ok())
    ent.focus_set()
    parent.wait_window(dialog)
    return result['value']


def ask_text(parent, title: str, prompt: str) -> str | None:
    win = Toplevel(parent)
    win.title(title)
    win.geometry('500x255')
    win.transient(parent)
    win.grab_set()
    add_dialog_header(win, title, "أكمل الحقل التالي ثم أكد العملية")
    body = ttk.Frame(win, style='DialogCard.TFrame')
    body.pack(fill=BOTH, expand=True, padx=16, pady=14)
    ttk.Label(body, text=prompt, style='DialogPrompt.TLabel').pack(anchor=E, pady=(0, 9))
    value = StringVar()
    ent = ttk.Entry(body, textvariable=value, justify='right', width=48)
    ent.pack(fill=X, pady=5)
    result = {'value': None}

    def ok():
        result['value'] = value.get()
        win.destroy()
    bar = ttk.Frame(body, style='DialogCard.TFrame')
    bar.pack(fill=X, pady=(12, 0))
    ttk.Button(bar, text='تأكيد', command=ok, style='Accent.TButton').pack(side=RIGHT, padx=4)
    ttk.Button(bar, text='إلغاء', command=win.destroy).pack(side=RIGHT, padx=4)
    ent.bind('<Return>', lambda _e: ok())
    ent.focus_set()
    parent.wait_window(win)
    return result['value']


def show_recovery_code(parent, code: str):
    """Modal window that shows the one-time recovery code (copyable)."""
    win = Toplevel(parent)
    win.title('رمز استرداد حساب المدير')
    win.geometry('600x370')
    win.transient(parent)
    win.grab_set()
    add_dialog_header(win, 'رمز استرداد حساب المدير', 'احتفظ بهذا الرمز في مكان آمن؛ لا يظهر مرة أخرى بعد إغلاق هذه النافذة')
    body = ttk.Frame(win, style='DialogCard.TFrame')
    body.pack(fill=BOTH, expand=True, padx=16, pady=14)
    ttk.Label(body, text='رمز الاسترداد — يظهر مرة واحدة فقط',
              style='DialogPrompt.TLabel').pack(anchor=E, pady=(0, 7))
    ttk.Label(body, wraplength=520, justify='right',
              text='إذا نسيت كلمة مرور المدير فهذا الرمز هو الوسيلة الوحيدة لاستعادة الدخول دون فقدان البيانات. '
                   'اكتبه على ورقة واحتفظ بها في مكان آمن (مثل خزانة المدير)، ولا تحفظه في الحاسوب نفسه.',
              style='DialogHint.TLabel').pack(fill=X, pady=6)
    ent = ttk.Entry(body, justify='center', font=('Consolas', 15), width=34)
    ent.insert(0, code)
    ent.configure(state='readonly')
    ent.pack(fill=X, pady=14)

    def copy():
        win.clipboard_clear()
        win.clipboard_append(code)
    bar = ttk.Frame(body, style='DialogCard.TFrame')
    bar.pack(fill=X, pady=(8, 0))
    ttk.Button(bar, text='لقد دوّنته وحفظته', command=win.destroy,
               style='Accent.TButton').pack(side=RIGHT, padx=5)
    ttk.Button(bar, text='نسخ الرمز', command=copy, style='Gold.TButton').pack(side=RIGHT, padx=5)
    parent.wait_window(win)


class SetupDialog:
    def __init__(self, root: Tk):
        self.result = False
        win = Toplevel(root)
        win.title('الإعداد الأول — إنشاء المدير')
        win.geometry('520x390')
        win.transient(root)
        win.grab_set()
        add_dialog_header(win, 'مرحبًا بك في SchoolPass',
                          'أنشئ حساب المدير الأول. لا توجد كلمة مرور افتراضية، وكلمة المرور لا تُحفظ كنص واضح.')
        form = ttk.Frame(win, style='DialogCard.TFrame')
        form.pack(fill=X, padx=18, pady=14)
        self.user = StringVar(value='')
        self.name = StringVar(value='')
        self.password = StringVar()
        self.confirm = StringVar()
        rows = [('اسم الدخول (مثال: director)', self.user, ''), ('اسم المدير الظاهر', self.name, ''),
                ('كلمة المرور (8 أحرف على الأقل)', self.password, '●'), ('تأكيد كلمة المرور', self.confirm, '●')]
        for label, var, show in rows:
            row = ttk.Frame(form)
            row.pack(fill=X, pady=5)
            ttk.Label(row, text=label, width=27).pack(side=RIGHT)
            ttk.Entry(row, textvariable=var, show=show, justify='right', width=29).pack(side=RIGHT, fill=X, expand=True)

        def create():
            if self.password.get() != self.confirm.get():
                messagebox.showerror('عدم تطابق', 'كلمتا المرور غير متطابقتين.', parent=win)
                return
            try:
                _uid, code = core.bootstrap_admin(self.user.get(), self.name.get(), self.password.get())
            except USER_ERRORS as exc:
                show_error(win, 'تعذر إنشاء الحساب', exc)
                return
            self.result = True
            win.grab_release()
            show_recovery_code(win, code)
            win.destroy()
        ttk.Button(win, text='إنشاء حساب المدير', command=create, style='Accent.TButton').pack(pady=18)
        win.protocol('WM_DELETE_WINDOW', win.destroy)
        root.wait_window(win)


class RecoveryDialog:
    """Reset an admin password with the recovery code written down at first setup."""

    def __init__(self, parent):
        win = Toplevel(parent)
        win.title('استرداد حساب المدير')
        win.geometry('520x400')
        win.transient(parent)
        win.grab_set()
        add_dialog_header(win, 'استرداد كلمة مرور المدير',
                          'أدخل بيانات الحساب ورمز الاسترداد المسجل عند إعداد البرنامج')
        form = ttk.Frame(win, style='DialogCard.TFrame')
        form.pack(fill=X, padx=18, pady=14)
        vars_ = {k: StringVar() for k in ('user', 'code', 'pw', 'pw2')}
        for key, label, show in [('user', 'اسم دخول المدير', ''), ('code', 'رمز الاسترداد', ''),
                                 ('pw', 'كلمة المرور الجديدة', '●'), ('pw2', 'تأكيد كلمة المرور', '●')]:
            row = ttk.Frame(form)
            row.pack(fill=X, pady=5)
            ttk.Label(row, text=label, width=22).pack(side=RIGHT)
            ttk.Entry(row, textvariable=vars_[key], show=show, justify='right').pack(side=RIGHT, fill=X, expand=True)

        def go():
            if vars_['pw'].get() != vars_['pw2'].get():
                messagebox.showerror('عدم تطابق', 'كلمتا المرور غير متطابقتين.', parent=win)
                return
            try:
                new_code = core.recover_admin_password(vars_['user'].get(), vars_['code'].get(), vars_['pw'].get())
            except USER_ERRORS as exc:
                show_error(win, 'تعذر الاسترداد', exc)
                return
            messagebox.showinfo('تم', 'تم تغيير كلمة المرور. سيظهر الآن رمز استرداد جديد؛ الرمز القديم لم يعد صالحًا.', parent=win)
            win.grab_release()
            show_recovery_code(win, new_code)
            win.destroy()
        ttk.Button(win, text='تغيير كلمة المرور', command=go, style='Accent.TButton').pack(pady=16)
        parent.wait_window(win)


class LoginDialog:
    def __init__(self, root: Tk, lock_mode: bool = False, prefill: str = ''):
        self.user = None
        win = Toplevel(root)
        win.title('الجلسة مقفلة — SchoolPass' if lock_mode else 'تسجيل الدخول — SchoolPass')
        win.geometry('470x400')
        win.transient(root)
        win.grab_set()
        def close_login():
            if lock_mode:
                err.set('الجلسة مقفلة. أدخل كلمة المرور للمتابعة؛ لا يمكن إغلاق شاشة القفل.')
                return
            win.destroy()
        win.protocol('WM_DELETE_WINDOW', close_login)
        add_dialog_header(win, f'SchoolPass {APP_VERSION}',
                          'نظام إدارة رخص الدخول والخروج — ' + setting('school_name', SCHOOL_NAME))
        form = ttk.Frame(win, style='DialogCard.TFrame')
        form.pack(fill=X, padx=18, pady=14)
        self.username = StringVar(value=prefill or setting('last_username', ''))
        self.password = StringVar()
        ttk.Label(form, text='اسم المستخدم').pack(anchor=E)
        user_entry = ttk.Entry(form, textvariable=self.username, justify='right')
        user_entry.pack(fill=X, pady=(3, 12))
        ttk.Label(form, text='كلمة المرور').pack(anchor=E)
        pass_entry = ttk.Entry(form, textvariable=self.password, show='●', justify='right')
        pass_entry.pack(fill=X, pady=(3, 8))
        err = DisplayStringVar()
        ttk.Label(win, textvariable=err, foreground='#b42318', wraplength=380).pack(pady=4)

        def login():
            user, msg = core.authenticate(self.username.get(), self.password.get())
            if not user:
                err.set(msg)
                self.password.set('')
                pass_entry.focus_set()
                return
            self.user = user
            set_setting('last_username', user['username'])
            audit(user['id'], 'تسجيل الدخول' if not lock_mode else 'فتح الجلسة بعد القفل', 'user', user['id'], user['username'])
            win.destroy()
        ttk.Button(win, text='دخول', command=login, style='Accent.TButton').pack(pady=10)
        if not lock_mode:
            ttk.Button(win, text='نسيت كلمة مرور المدير؟', command=lambda: RecoveryDialog(win)).pack(pady=2)
        pass_entry.bind('<Return>', lambda _e: login())
        (pass_entry if self.username.get() else user_entry).focus_set()
        root.wait_window(win)


class StudentPicker:
    def __init__(self, parent, on_pick):
        self.on_pick = on_pick
        self.win = Toplevel(parent)
        self.win.title('اختيار التلميذ')
        self.win.geometry('720x510')
        self.win.transient(parent)
        self.win.grab_set()
        top = ttk.Frame(self.win)
        top.pack(fill=X, padx=12, pady=12)
        ttk.Label(top, text='ابحث بالاسم أو اللقب أو رقم التعريف أو القسم:').pack(side=RIGHT, padx=5)
        self.query = StringVar()
        ent = ttk.Entry(top, textvariable=self.query, justify='right')
        ent.pack(side=RIGHT, fill=X, expand=True)
        cols = ('student_key', 'name', 'class_name')
        self.tree = ttk.Treeview(self.win, columns=cols, show='headings')
        for col, title, width in [('student_key', 'رقم التعريف', 170), ('name', 'اسم التلميذ', 260), ('class_name', 'القسم', 250)]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor=E)
        table = ttk.Frame(self.win)
        table.pack(fill=BOTH, expand=True, padx=12, pady=(0, 6))
        tree_scroll = ttk.Scrollbar(table, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.pack(side=RIGHT, fill=Y)
        self.tree.pack(side=LEFT, fill=BOTH, expand=True)
        self.tree.bind('<Double-1>', self.pick_selected)
        bar = ttk.Frame(self.win)
        bar.pack(fill=X, padx=12, pady=10)
        ttk.Button(bar, text='اختيار', command=self.pick_selected, style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(bar, text='إغلاق', command=self.win.destroy).pack(side=RIGHT, padx=4)
        self._refresh_after_id = None
        self.query.trace_add('write', lambda *_: self._schedule_refresh())
        ent.bind('<Return>', lambda _e: self.pick_selected())
        self.refresh()
        ent.focus_set()

    def _schedule_refresh(self):
        """Debounce typing and avoid rebuilding unchanged student rows."""
        if self._refresh_after_id is not None:
            try:
                self.win.after_cancel(self._refresh_after_id)
            except Exception:
                pass
        self._refresh_after_id = self.win.after(260, self.refresh)

    def refresh(self):
        self._refresh_after_id = None
        q = self.query.get().strip()
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT * FROM students WHERE active=1 AND (student_key LIKE ? OR last_name LIKE ? OR first_name LIKE ? "
                "OR (last_name||' '||first_name) LIKE ? OR (first_name||' '||last_name) LIKE ? OR class_name LIKE ?) "
                "ORDER BY last_name,first_name LIMIT 180", (f'%{q}%',) * 6).fetchall()
        wanted = {str(s['id']) for s in rows}
        for item in self.tree.get_children():
            if item not in wanted:
                self.tree.delete(item)
        for student in rows:
            iid = str(student['id'])
            values = (student['student_key'], student_name(student), student['class_name'])
            if self.tree.exists(iid):
                self.tree.item(iid, values=values)
            else:
                self.tree.insert('', END, iid=iid, values=values)

    def pick_selected(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning('اختيار التلميذ', 'حدد تلميذًا من القائمة.', parent=self.win)
            return
        with db_connect() as conn:
            row = conn.execute("SELECT * FROM students WHERE id=?", (int(sel[0]),)).fetchone()
        if row:
            self.on_pick(row)
        self.win.destroy()


class DatePicker:
    """Mouse-only date selector. Future days are disabled; no free-typing is allowed."""
    def __init__(self, parent, variable: StringVar, on_change=None):
        self.parent = parent
        self.variable = variable
        self.on_change = on_change
        self.button = ttk.Button(parent, text='📅', width=4, command=self.open)

    def pack(self, **kwargs):
        self.button.pack(**kwargs)

    def open(self):
        try:
            selected = date.fromisoformat(core.normalize_digits(self.variable.get()).strip())
        except ValueError:
            selected = date.fromisoformat(date_today())
        today = date.fromisoformat(date_today())
        shown = {'year': selected.year, 'month': selected.month}
        win = Toplevel(self.parent.winfo_toplevel())
        win.title('اختيار التاريخ')
        win.geometry('310x300')
        win.resizable(False, False)
        win.transient(self.parent.winfo_toplevel())
        win.grab_set()
        outer = ttk.Frame(win, padding=9)
        outer.pack(fill=BOTH, expand=True)
        head = ttk.Frame(outer)
        head.pack(fill=X, pady=(0, 8))
        grid_frame = ttk.Frame(outer)
        grid_frame.pack(fill=BOTH, expand=True)

        def render():
            for child in (head.winfo_children() or []):
                child.destroy()
            for child in (grid_frame.winfo_children() or []):
                child.destroy()
            previous = ttk.Button(head, text='‹', width=4, command=lambda: move(-1))
            previous.pack(side=LEFT)
            month_names = ('', 'جانفي', 'فيفري', 'مارس', 'أفريل', 'ماي', 'جوان',
                           'جويلية', 'أوت', 'سبتمبر', 'أكتوبر', 'نوفمبر', 'ديسمبر')
            title = f"{month_names[shown['month']]} {shown['year']}"
            ttk.Label(head, text=title, anchor='center').pack(side=LEFT, fill=X, expand=True)
            next_btn = ttk.Button(head, text='›', width=4, command=lambda: move(1))
            next_btn.pack(side=RIGHT)
            if (shown['year'], shown['month']) >= (today.year, today.month):
                next_btn.configure(state='disabled')
            weekdays = ('أحد', 'إثنين', 'ثلاثاء', 'أربعاء', 'خميس', 'جمعة', 'سبت')
            for col, label in enumerate(weekdays):
                ttk.Label(grid_frame, text=label, anchor='center').grid(row=0, column=col, sticky='nsew', padx=1, pady=2)
                grid_frame.grid_columnconfigure(col, weight=1)
            cal = calendar_module.Calendar(firstweekday=6)
            weeks = cal.monthdayscalendar(shown['year'], shown['month'])
            for r, week in enumerate(weeks, start=1):
                for col, day_num in enumerate(week):
                    if not day_num:
                        ttk.Label(grid_frame, text='').grid(row=r, column=col, sticky='nsew', padx=1, pady=1)
                        continue
                    value = date(shown['year'], shown['month'], day_num)
                    state = 'disabled' if value > today else 'normal'
                    btn = ttk.Button(grid_frame, text=str(day_num), width=4, state=state,
                                     command=lambda value=value: choose(value))
                    if value == selected:
                        btn.configure(style='Accent.TButton')
                    btn.grid(row=r, column=col, sticky='nsew', padx=1, pady=1)

        def move(delta):
            m = shown['month'] + delta
            y = shown['year']
            if m < 1:
                m, y = 12, y - 1
            elif m > 12:
                m, y = 1, y + 1
            if (y, m) <= (today.year, today.month):
                shown.update(year=y, month=m)
                render()

        def choose(value):
            self.variable.set(value.isoformat())
            if callable(self.on_change):
                self.on_change()
            win.destroy()

        render()


class RecordForm:
    def __init__(self, app: 'SchoolPassApp', kind: str):
        self.app = app
        self.kind = kind
        self.student = None
        self._saving = False
        titles = {
            'late': 'إصدار رخصة الدخول — تأخر',
            'absence_return': 'إصدار رخصة الدخول — عودة بعد الغياب',
            'special_entry': 'إصدار رخصة الدخول — حالة خاصة',
            'exit_permit': 'إصدار رخصة خروج استثنائي',
        }
        self.title = titles[kind]
        self.win = Toplevel(app.root)
        self.win.title(self.title)
        self.win.geometry('780x760' if kind == 'absence_return' else '700x640')
        self.win.minsize(640, 560)
        self.win.transient(app.root)
        self.win.grab_set()
        ttk.Label(self.win, text=self.title, style='Title.TLabel').pack(pady=(12, 6))
        form_scroll = ScrollableFrame(self.win, inner_style='TFrame')
        form_scroll.pack(fill=BOTH, expand=True, padx=12, pady=4)
        form = form_scroll.inner
        self.vars: dict[str, StringVar] = {}
        self.check_vars: dict[str, BooleanVar] = {}

        def add_row(parent, key, label, value=''):
            row = ttk.Frame(parent)
            row.pack(fill=X, pady=5)
            ttk.Label(row, text=label, width=29, anchor=E).pack(side=RIGHT, padx=(4, 8))
            v = StringVar(value=value)
            self.vars[key] = v
            ent = ttk.Entry(row, textvariable=v, justify='right')
            ent.pack(side=RIGHT, fill=X, expand=True)
            return ent

        def add_combo_row(parent, key, label, values):
            row = ttk.Frame(parent)
            row.pack(fill=X, pady=5)
            ttk.Label(row, text=label, width=29, anchor=E).pack(side=RIGHT, padx=(4, 8))
            v = StringVar()
            self.vars[key] = v
            combo = ttk.Combobox(row, textvariable=v, values=tuple(values), state='normal', justify='right')
            combo.pack(side=RIGHT, fill=X, expand=True)
            return combo

        def add_date_row(parent, key, label, value=''):
            row = ttk.Frame(parent)
            row.pack(fill=X, pady=5)
            ttk.Label(row, text=label, width=29, anchor=E).pack(side=RIGHT, padx=(4, 8))
            v = StringVar(value=value or date_today())
            self.vars[key] = v
            ent = ttk.Entry(row, textvariable=v, justify='center', state='readonly', width=15)
            ent.pack(side=RIGHT, padx=4)
            picker = DatePicker(row, v, self._update_absence_rule if key == 'absence_start' else None)
            picker.pack(side=RIGHT, padx=3)
            return ent

        student_row = ttk.Frame(form)
        student_row.pack(fill=X, pady=6)
        ttk.Label(student_row, text='التلميذ', width=29, anchor=E).pack(side=RIGHT, padx=(4, 8))
        self.student_label = DisplayStringVar(value='لم يتم اختيار التلميذ')
        ttk.Label(student_row, textvariable=self.student_label, relief='sunken', anchor=E, padding=7).pack(side=RIGHT, fill=X, expand=True)
        ttk.Button(student_row, text='اختيار...', command=self.pick_student).pack(side=RIGHT, padx=6)

        if kind == 'late':
            ttk.Label(form, text='سبب التأخر', anchor=E).pack(fill=X, pady=(9, 3))
            late_options = ('التواجد في الاستشارة', 'التأخر بسبب انعدام النقل', 'التأخر في الالتحاق بالقسم')
            self.late_reason = ComboStringVar(late_options, value='')
            self.vars['reason'] = self.late_reason  # logical reason alias used by the form's save/validation path
            self.late_combo = ttk.Combobox(form, textvariable=self.late_reason, state='readonly', values=late_options, justify='right')
            self.late_combo.pack(fill=X, pady=3)
            add_row(form, 'reason_note', 'ملاحظة (اختياري)')
        elif kind == 'absence_return':
            add_date_row(form, 'absence_start', 'تاريخ بداية الغياب')
            row = ttk.Frame(form)
            row.pack(fill=X, pady=5)
            ttk.Label(row, text='تاريخ العودة (يُحدد تلقائيًا)', width=29, anchor=E).pack(side=RIGHT, padx=(4, 8))
            self.vars['return_date'] = StringVar(value=date_today())
            ttk.Entry(row, textvariable=self.vars['return_date'], justify='center', state='readonly', width=15).pack(side=RIGHT, padx=4)
            ttk.Label(form, text='يُحسب الغياب من تاريخ بدايته إلى اليوم السابق للعودة؛ يوم العودة غير محسوب.',
                      foreground='#526579', wraplength=600).pack(anchor=E, pady=3)
            add_row(form, 'reason', 'ملاحظة (اختياري)')
            rule_box = ttk.Frame(form, relief='groove', borderwidth=1)
            rule_box.pack(fill=X, pady=7)
            ttk.Label(rule_box, text='قاعدة قبول تبرير الغياب', font=(UI_FONT_FAMILY, 9, 'bold')).pack(anchor=E, padx=8, pady=(4, 0))
            self.rule_label = ttk.Label(rule_box, text='اختر تاريخ بداية الغياب لتحديد طريقة التبرير.', anchor=E, wraplength=560)
            self.rule_label.pack(fill=X, padx=10, pady=6)
            self.proof_choices = {
                'شهادة طبية': 'medical_certificate',
                'حضور ولي الأمر شخصيًا': 'guardian',
                'شهادة طبية + حضور ولي الأمر شخصيًا': 'medical_and_guardian',
                'تبرير آخر': 'other',
            }
            choice_labels = tuple(self.proof_choices)
            self.proof_method = ComboStringVar(choice_labels, value='شهادة طبية')
            method_row = ttk.Frame(form); method_row.pack(fill=X, pady=5)
            ttk.Label(method_row, text='طريقة تبرير الغياب', width=29, anchor=E).pack(side=RIGHT, padx=(4, 8))
            self.method_combo = ttk.Combobox(method_row, textvariable=self.proof_method, state='readonly',
                                              values=choice_labels, justify='right')
            self.method_combo.pack(side=RIGHT, fill=X, expand=True)
            self.medical_frame = ttk.Frame(form, relief='groove', borderwidth=1)
            self.check_vars['certificate_present'] = BooleanVar(value=False)
            ttk.Checkbutton(self.medical_frame, text='أؤكد استلام الشهادة الطبية والتحقق منها.',
                            variable=self.check_vars['certificate_present']).pack(anchor=E, padx=7, pady=6)
            self.guardian_frame = ttk.Frame(form, relief='groove', borderwidth=1)
            ttk.Label(self.guardian_frame, text='بيانات ولي الأمر — يجب أن يكون حاضرًا فعليًا', font=(UI_FONT_FAMILY, 9, 'bold')).pack(anchor=E, padx=6, pady=4)
            add_row(self.guardian_frame, 'guardian_name', 'الاسم الكامل لولي الأمر')
            add_row(self.guardian_frame, 'relationship', 'صلة القرابة')
            add_row(self.guardian_frame, 'national_id', 'رقم بطاقة الهوية الوطنية')
            self.check_vars['guardian_present'] = BooleanVar(value=False)
            ttk.Checkbutton(self.guardian_frame, text='أؤكد حضور ولي الأمر شخصيًا إلى الإدارة والتحقق من هويته.',
                            variable=self.check_vars['guardian_present']).pack(anchor=E, padx=7, pady=6)
            self.other_frame = ttk.Frame(form, relief='groove', borderwidth=1)
            ttk.Label(self.other_frame, text='تفاصيل التبرير الآخر', font=(UI_FONT_FAMILY, 9, 'bold')).pack(anchor=E, padx=6, pady=4)
            add_row(self.other_frame, 'other_reason', 'اكتب سبب التبرير')
            self.method_combo.bind('<<ComboboxSelected>>', lambda _e: self._refresh_absence_method())
            self._update_absence_rule()
        elif kind == 'special_entry':
            self.special_options = {'الطرد من الحصة': 'class_expulsion', 'التواجد في الإدارة': 'administration_visit'}
            self.special_reason = ComboStringVar(tuple(self.special_options), value='الطرد من الحصة')
            reason_row = ttk.Frame(form); reason_row.pack(fill=X, pady=7)
            ttk.Label(reason_row, text='سبب رخصة الدخول', width=29, anchor=E).pack(side=RIGHT, padx=(4, 8))
            self.special_combo = ttk.Combobox(reason_row, textvariable=self.special_reason, state='readonly',
                                               values=tuple(self.special_options), justify='right')
            self.special_combo.pack(side=RIGHT, fill=X, expand=True)
            self.expulsion_frame = ttk.Frame(form, relief='groove', borderwidth=1)
            ttk.Label(self.expulsion_frame, text='معلومات الطرد من الحصة', font=(UI_FONT_FAMILY, 9, 'bold')).pack(anchor=E, padx=6, pady=4)
            teacher_rows = core.get_teachers()
            teacher_names = sorted({r['teacher_name'] for r in teacher_rows}, key=str.casefold)
            subjects = sorted({r['subject'] for r in teacher_rows}, key=str.casefold)
            teacher_subjects = {}
            for teacher in teacher_names:
                matches = {r['subject'] for r in teacher_rows if r['teacher_name'] == teacher}
                if len(matches) == 1:
                    teacher_subjects[teacher] = next(iter(matches))
            teacher_combo = add_combo_row(self.expulsion_frame, 'teacher_name', 'اسم الأستاذ الذي طرد التلميذ', teacher_names)
            add_combo_row(self.expulsion_frame, 'subject', 'المادة الدراسية', subjects)
            teacher_combo.bind('<<ComboboxSelected>>', lambda _e: self.vars['subject'].set(
                teacher_subjects.get(self.vars['teacher_name'].get(), self.vars['subject'].get())))
            self.special_note = add_row(form, 'special_note', 'ملاحظة (اختياري)')
            self.special_combo.bind('<<ComboboxSelected>>', lambda _e: self._refresh_special_reason())
            self._refresh_special_reason()
        elif kind == 'exit_permit':
            add_row(form, 'reason', 'سبب الخروج')
            add_row(form, 'guardian_name', 'اسم ولي الأمر')
            add_row(form, 'relationship', 'صلة القرابة')
            add_row(form, 'national_id', 'رقم بطاقة الهوية الوطنية')
            ttk.Label(form, text='لن يُطبع رقم الهوية كاملًا ولن يوضع داخل رمز QR؛ سيظهر آخر 4 أرقام فقط على التصريح.',
                      foreground='#526579', wraplength=580).pack(anchor=E, pady=4)

        bar = ttk.Frame(self.win)
        bar.pack(fill=X, padx=25, pady=16)
        ttk.Button(bar, text='حفظ وإصدار الرخصة', command=self.save, style='Accent.TButton').pack(side=RIGHT, padx=5)
        ttk.Button(bar, text='إلغاء', command=self.win.destroy).pack(side=RIGHT, padx=5)

    def _absence_days_now(self):
        if self.kind != 'absence_return':
            return 0
        try:
            return core.absence_days(self.vars['absence_start'].get(), self.vars['return_date'].get())[2]
        except Exception:
            return 0

    def _update_absence_rule(self):
        if self.kind != 'absence_return':
            return
        try:
            days = core.absence_days(self.vars['absence_start'].get(), self.vars['return_date'].get())[2]
        except Exception:
            self.rule_label.configure(text='تاريخ البداية غير صالح أو يقع بعد تاريخ اليوم.', foreground='#A05A00')
            days = 0
        if days > core.ABSENCE_CERTIFICATE_MAX_DURATION_DAYS:
            self.rule_label.configure(text=f'مدة الغياب {days} يومًا قبل يوم العودة. حضور ولي الأمر شخصيًا إلزامي؛ اختر حضور الولي أو حضوره مع شهادة طبية.', foreground='#B42318')
        else:
            self.rule_label.configure(text=f'مدة الغياب {days} يومًا قبل يوم العودة. يمكن اختيار شهادة طبية أو حضور الولي أو تبرير آخر.', foreground='#18794E')
        self._refresh_absence_method()

    def _refresh_absence_method(self):
        if self.kind != 'absence_return':
            return
        days = self._absence_days_now()
        choices = tuple(self.proof_choices) if days <= core.ABSENCE_CERTIFICATE_MAX_DURATION_DAYS else (
            'حضور ولي الأمر شخصيًا', 'شهادة طبية + حضور ولي الأمر شخصيًا')
        current = self.proof_method.get()
        if current not in choices:
            self.proof_method.set('حضور ولي الأمر شخصيًا' if days > core.ABSENCE_CERTIFICATE_MAX_DURATION_DAYS else 'شهادة طبية')
        self.method_combo.configure(values=choices)
        method = self.proof_choices.get(self.proof_method.get(), '')
        self.medical_frame.pack_forget(); self.guardian_frame.pack_forget(); self.other_frame.pack_forget()
        if method in ('medical_certificate', 'medical_and_guardian'):
            self.medical_frame.pack(fill=X, pady=5)
        if method in ('guardian', 'medical_and_guardian'):
            self.guardian_frame.pack(fill=X, pady=5)
        if method == 'other':
            self.other_frame.pack(fill=X, pady=5)

    def _refresh_special_reason(self):
        if self.kind != 'special_entry':
            return
        if self.special_options.get(self.special_reason.get()) == 'class_expulsion':
            self.expulsion_frame.pack(fill=X, pady=7)
        else:
            self.expulsion_frame.pack_forget()

    def pick_student(self):
        with db_connect() as conn:
            count = conn.execute('SELECT COUNT(*) FROM students WHERE active=1').fetchone()[0]
        if not count:
            messagebox.showwarning('قائمة التلاميذ فارغة', 'استورد قائمة التلاميذ أولًا من قسم إدارة التلاميذ (يتطلب حساب المدير).', parent=self.win)
            return
        StudentPicker(self.win, self.set_student)

    def set_student(self, row):
        self.student = row
        self.student_label.set(f"{student_name(row)} — {row['class_name']} — {row['student_key']}")

    def save(self):
        if self._saving:
            return
        if not self.student:
            messagebox.showerror('بيانات ناقصة', 'يجب اختيار التلميذ أولًا.', parent=self.win)
            return
        if self.kind == 'late':
            threshold = int(core.setting('late_alert_threshold', '3') or '3')
            count = core.monthly_late_count(self.student['student_key'])
            if count + 1 >= threshold and not messagebox.askyesno(
                'إنذار التأخر المتكرر',
                f"ستُصدر رخصة التأخر رقم {count + 1} لهذا التلميذ خلال الشهر الحالي (حد التنبيه: {threshold}).\nهل تريد المتابعة؟",
                parent=self.win,
            ):
                return
        open_exit = core.find_open_exit_for_student(self.student['student_key'])
        if open_exit:
            if self.kind == 'exit_permit':
                messagebox.showwarning('رخصة خروج سابقة غير مغلقة',
                    f"لدى هذا التلميذ رخصة خروج ما زالت مفتوحة: {open_exit['record_no']} بتاريخ {open_exit['issued_at'] or open_exit['created_at']}.\n\nسجّل عودته أولًا قبل إصدار رخصة خروج جديدة.", parent=self.win)
                return
            if not messagebox.askyesno('تنبيه: رخصة خروج سابقة غير مغلقة',
                f"يوجد تصريح خروج سابق لم تُسجل عودته ({open_exit['record_no']}).\n\nتحقق من عودة التلميذ فعليًا قبل إصدار رخصة دخول جديدة. هل تريد المتابعة؟", parent=self.win):
                return
        recent = core.find_recent_duplicate(self.student['student_key'], self.kind)
        if recent and not messagebox.askyesno(
            'تنبيه: رخصة مشابهة حديثة',
            f"توجد رخصة من النوع نفسه للتلميذ خلال آخر 5 دقائق:\n{recent['record_no']} — {recent['created_at']}\n\nهل تريد المتابعة وإصدار سجل جديد؟",
            parent=self.win,
        ):
            return
        g = lambda k: self.vars[k].get().strip() if k in self.vars else ''  # noqa: E731
        uid = self.app.current_user['id']
        self._saving = True
        try:
            if self.kind == 'late':
                selected_reason = self.late_reason.get().strip()
                if not selected_reason:
                    raise ValueError('اختر سبب التأخر قبل إصدار الرخصة.')
                row = core.create_late_slip(self.student, uid, selected_reason, g('reason_note'))
            elif self.kind == 'absence_return':
                proof_method = self.proof_choices[self.proof_method.get()]
                row = core.create_absence_return(
                    self.student, uid, g('absence_start'), g('return_date'), g('reason'),
                    proof_method=proof_method, certificate_present=self.check_vars['certificate_present'].get(),
                    guardian_name=g('guardian_name'), relationship=g('relationship'), national_id=g('national_id'),
                    guardian_present=self.check_vars['guardian_present'].get(), other_reason=g('other_reason'))
            elif self.kind == 'special_entry':
                entry_reason = self.special_options[self.special_reason.get()]
                row = core.create_special_entry(self.student, uid, entry_reason, g('teacher_name'), g('subject'), g('special_note'))
            else:
                row = core.create_exit_permit(self.student, uid, g('reason'), g('guardian_name'), g('relationship'), g('national_id'))
        except USER_ERRORS as exc:
            self._saving = False
            show_error(self.win, 'تعذر إنشاء السجل', exc)
            return
        self.win.destroy()
        self.app.refresh_records()
        self.app.show_record(row['id'], offer_print=True)


class UserAddDialog:
    def __init__(self, parent):
        self.result = False
        self.username = self.display_name = self.password = ''
        self.role = 'supervisor'
        win = Toplevel(parent)
        win.title('إضافة مستخدم')
        win.geometry('480x420')
        win.transient(parent)
        win.grab_set()
        form = ttk.Frame(win)
        form.pack(fill=BOTH, expand=True, padx=28, pady=25)
        vars_ = {'username': StringVar(), 'display_name': StringVar(), 'password': StringVar(), 'confirm': StringVar(), 'role': ComboStringVar(['مشرف', 'مدير'], value='مشرف')}
        for key, label, show in [('username', 'اسم المستخدم', ''), ('display_name', 'الاسم الظاهر', ''),
                                 ('password', 'كلمة المرور (8 أحرف على الأقل)', '●'), ('confirm', 'تأكيد كلمة المرور', '●')]:
            row = ttk.Frame(form)
            row.pack(fill=X, pady=7)
            ttk.Label(row, text=label, width=28, anchor=E).pack(side=RIGHT, padx=5)
            ttk.Entry(row, textvariable=vars_[key], show=show, justify='right').pack(side=RIGHT, fill=X, expand=True)
        row = ttk.Frame(form)
        row.pack(fill=X, pady=7)
        ttk.Label(row, text='الدور', width=28, anchor=E).pack(side=RIGHT, padx=5)
        ttk.Combobox(row, textvariable=vars_['role'], values=['مشرف', 'مدير'], state='readonly', justify='right').pack(side=RIGHT, fill=X, expand=True)

        def save():
            if not all(vars_[k].get().strip() for k in ('username', 'display_name', 'password', 'confirm')):
                messagebox.showerror('بيانات ناقصة', 'أكمل جميع الحقول.', parent=win)
                return
            if vars_['password'].get() != vars_['confirm'].get():
                messagebox.showerror('عدم تطابق', 'كلمتا المرور غير متطابقتين.', parent=win)
                return
            self.username, self.display_name = vars_['username'].get().strip(), vars_['display_name'].get().strip()
            self.password = vars_['password'].get()
            self.role = 'admin' if vars_['role'].get() == 'مدير' else 'supervisor'
            self.result = True
            win.destroy()
        ttk.Button(win, text='إنشاء الحساب', command=save, style='Accent.TButton').pack(pady=8)
        parent.wait_window(win)



def _log_recoverable_error(context: str, exc: BaseException) -> None:
    """Persist recoverable platform/fallback errors without interrupting the main workflow."""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open('a', encoding='utf-8') as log:
            log.write(f"\n[{now_iso()}] RECOVERABLE ERROR [{context}]: {type(exc).__name__}: {exc}\n")
    except OSError:
        pass


def _windows_printer_list() -> tuple[list[str], str]:
    """Enumerate Windows printers without making pywin32 a mandatory dependency."""
    if os.name != 'nt':
        return [], ''
    try:
        import win32print  # optional acceleration when installed
        names = [item[2] for item in win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)]
        default = win32print.GetDefaultPrinter() if names else ''
        return sorted(set(names), key=str.casefold), default
    except Exception as exc:
        _log_recoverable_error('Windows printer enumeration API', exc)
    try:
        import subprocess
        script = "$OutputEncoding=[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + \
                 "Get-Printer | Sort-Object Name | ForEach-Object { $_.Name }; " + \
                 "Write-Output '---DEFAULT---'; " + \
                 "(Get-Printer | Where-Object {$_.Default} | Select-Object -First 1 -ExpandProperty Name)"
        proc = subprocess.run(['powershell.exe', '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=8,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if proc.returncode == 0:
            lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            if '---DEFAULT---' in lines:
                split = lines.index('---DEFAULT---')
                names = lines[:split]
                default = next((line for line in lines[split+1:] if line), '')
                return sorted(set(names), key=str.casefold), default
    except Exception as exc:
        _log_recoverable_error('PowerShell printer enumeration fallback', exc)
    return [], ''


def _shell_print_to(path: Path, printer: str) -> None:
    """Ask the registered PDF handler to print to a named Windows printer."""
    if os.name != 'nt':
        raise RuntimeError('الإرسال المباشر إلى الطابعة متاح في Windows فقط؛ افتح معاينة PDF للطباعة.')
    import ctypes
    result = ctypes.windll.shell32.ShellExecuteW(None, 'printto', str(path), f'"{printer}"', str(path.parent), 0)
    if int(result) <= 32:
        raise OSError(f'رفض Windows أمر الطباعة المباشر (ShellExecute={result}).')

def _launcher_layout_columns(width: int) -> int:
    """Responsive column count for the large home-screen task tiles."""
    value = max(1, int(width or 1))
    return 4 if value >= 980 else (3 if value >= 760 else (2 if value >= 520 else 1))


class SchoolPassApp:
    def __init__(self, root: Tk, user):
        self.root = root
        self.current_user = user
        self._update_check_running = False
        self.last_activity = time.time()
        self._locked = False
        self._critical_operation = False
        configure_window(root, f"SchoolPass — {setting('school_name', SCHOOL_NAME)}", '1180x760')
        try:
            sw = int(root.winfo_screenwidth() or 1366)
            sh = int(root.winfo_screenheight() or 768)
        except (TypeError, ValueError):
            sw, sh = 1366, 768
        root.minsize(min(900, max(680, sw - 80)), min(560, max(440, sh - 120)))
        root.resizable(True, True)
        self._windowed_geometry = '1180x760'
        self._fullscreen_mode = False
        make_style(root)
        self.build_ui()
        self.root.bind_all('<F1>', lambda _e: self.show_help())
        self.root.bind_all('<F5>', lambda _e: self.refresh_all())
        self.root.bind_all('<Control-Key-1>', lambda _e: self.open_record_form('late'))
        self.root.bind_all('<Control-Key-2>', lambda _e: self.open_record_form('absence_return'))
        self.root.bind_all('<Control-Key-3>', lambda _e: self.open_record_form('exit_permit'))
        self.root.bind_all('<Control-Key-4>', lambda _e: self.open_record_form('special_entry'))
        self.root.bind_all('<Control-Key-f>', lambda _e: self.focus_search())
        self.root.bind_all('<Control-Shift-Key-p>', lambda _e: self.daily_summary())
        self.root.bind_all('<Control-Alt-Key-d>', lambda _e: self.toggle_theme())
        # Windows sometimes ignores a maximize request made before mapping.
        self.root.after(180, self._maximize_on_start)
        self.root.bind('<F11>', lambda _e: self.toggle_fullscreen())
        self.root.bind('<Escape>', lambda _e: self.leave_fullscreen())
        role = 'مدير النظام' if user['role'] == 'admin' else 'مشرف'
        self.base_status = f"المستخدم: {user['display_name']} ({role})  |  قاعدة البيانات محلية  |  رمز QR ثابت ويعمل دون اتصال بالإنترنت"
        self.status_text.set(self.base_status)
        self.refresh_records()
        self.root.bind_all('<Key>', self.touch)
        self.root.bind_all('<Button>', self.touch)
        self.root.bind('<Configure>', lambda _e: self._sync_window_button() if hasattr(self, 'maximize_button') else None)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(5000, self.check_inactivity)
        self.root.after(60 * 60 * 1000, self.periodic_backup)


    def _maximize_on_start(self):
        """Maximize the main window after Windows has mapped it."""
        try:
            if os.name == 'nt':
                self.root.state('zoomed')
            else:
                try:
                    self.root.attributes('-zoomed', True)
                except Exception:
                    self.root.geometry(f"{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}+0+0")
            self._sync_window_button()
        except Exception as exc:
            try:
                self.status_text.set(f"تعذر تكبير النافذة تلقائيًا: {exc}")
            except Exception:
                pass

    def _sync_window_button(self):
        if not hasattr(self, 'maximize_button') or not self.maximize_button.winfo_exists():
            return
        try:
            zoomed = self.root.state() == 'zoomed' or self._fullscreen_mode
        except Exception:
            zoomed = self._fullscreen_mode
        self.maximize_button.configure(text='▣  استعادة الحجم' if zoomed else '□  تكبير الشاشة')

    def toggle_maximize(self):
        """Toggle standard window maximize/restore (not kiosk fullscreen)."""
        try:
            if self._fullscreen_mode:
                self.leave_fullscreen()
                return
            if self.root.state() == 'zoomed':
                self.root.state('normal')
                self.root.geometry(self._windowed_geometry)
            else:
                self._windowed_geometry = self.root.geometry()
                if os.name == 'nt':
                    self.root.state('zoomed')
                else:
                    try:
                        self.root.attributes('-zoomed', True)
                    except Exception:
                        self.root.geometry(f"{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}+0+0")
            self._sync_window_button()
        except Exception as exc:
            show_error(self.root, 'تعذر تغيير حجم النافذة', exc)

    def toggle_fullscreen(self):
        try:
            self._fullscreen_mode = not self._fullscreen_mode
            self.root.attributes('-fullscreen', self._fullscreen_mode)
            self._sync_window_button()
        except Exception as exc:
            self._fullscreen_mode = False
            show_error(self.root, 'تعذر تفعيل ملء الشاشة', exc)

    def leave_fullscreen(self):
        if self._fullscreen_mode:
            self._fullscreen_mode = False
            try:
                self.root.attributes('-fullscreen', False)
            except Exception:
                pass
            self._sync_window_button()

    def refresh_all(self):
        """Refresh the dashboard and recent-records table together."""
        self.refresh_records()

    def check_for_updates(self):
        """Check GitHub Releases without freezing the school-office interface."""
        if self._update_check_running:
            messagebox.showinfo('البحث عن التحديثات', 'البحث جارٍ بالفعل؛ انتظر ظهور النتيجة.', parent=self.root)
            return
        repo = core.setting('github_repository', '').strip()
        if not repo:
            dialog = Toplevel(self.root)
            configure_window(dialog, 'إعداد مصدر التحديثات', '560x250')
            dialog.transient(self.root)
            dialog.grab_set()
            ttk.Label(dialog, text='إعداد مستودع التحديثات الرسمي', style='Title.TLabel').pack(pady=(22, 8))
            ttk.Label(dialog, text='أدخل اسم المستودع العام بصيغة owner/repository.\nمثال: schoolname/SchoolPass',
                      justify='center').pack(pady=4)
            repo_var = StringVar()
            repo_entry = ttk.Entry(dialog, textvariable=repo_var, width=48, justify='center')
            repo_entry.pack(pady=10)
            result = {'value': None}
            def accept_repo():
                result['value'] = repo_var.get().strip()
                dialog.destroy()
            buttons = ttk.Frame(dialog)
            buttons.pack(pady=8)
            ttk.Button(buttons, text='حفظ ومتابعة', command=accept_repo, style='Accent.TButton').pack(side=RIGHT, padx=5)
            ttk.Button(buttons, text='إلغاء', command=dialog.destroy).pack(side=RIGHT, padx=5)
            repo_entry.focus_set()
            self.root.wait_window(dialog)
            repo = result['value']
            if not repo:
                return
            repo = repo.replace('https://github.com/', '').strip('/')
            if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
                messagebox.showerror('صيغة غير صحيحة', 'أدخل اسم المستودع بصيغة owner/repository.', parent=self.root)
                return
            core.set_setting('github_repository', repo)
        repo = repo.replace('https://github.com/', '').strip('/')
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
            messagebox.showerror('مصدر التحديثات غير صحيح', 'راجع إعداد مستودع GitHub.', parent=self.root)
            return

        self._update_repo = repo
        self._update_check_running = True
        self.status_text.set(self.base_status + ' | جارٍ البحث عن التحديثات عبر GitHub…')
        self.root.update_idletasks()

        def worker():
            result = None
            error = None
            try:
                api = f'https://api.github.com/repos/{repo}/releases?per_page=100'
                request = Request(api, headers={
                    'Accept': 'application/vnd.github+json',
                    'User-Agent': f'SchoolPass/{APP_VERSION}',
                    'X-GitHub-Api-Version': '2022-11-28',
                })
                with urlopen(request, timeout=12) as response:
                    raw = response.read(2_000_000)
                result = json.loads(raw.decode('utf-8'))
                if not isinstance(result, list):
                    raise ValueError('استجابة GitHub غير مفهومة.')
                result = self._select_release_for_current_major(result, APP_VERSION)
            except Exception as exc:  # forwarded to the UI thread
                error = exc
            try:
                self.root.after(0, lambda: self._finish_update_check(repo, result, error))
            except Exception:
                pass  # the main window may have been closed during the request

        import threading
        threading.Thread(target=worker, name='SchoolPassUpdateCheck', daemon=True).start()

    @staticmethod
    def _version_parts(value: str) -> tuple[int, ...]:
        text = str(value or '').strip().lstrip('vV')
        if not re.fullmatch(r'\d+(?:\.\d+){1,3}', text):
            raise ValueError('صيغة رقم الإصدار المنشور غير صحيحة.')
        return tuple(int(part) for part in text.split('.'))

    @classmethod
    def _select_release_for_current_major(cls, releases, current_version):
        """Ignore archived releases from other major lines (e.g. old 4.x releases)."""
        current_major = cls._version_parts(current_version)[0]
        candidates = []
        for item in releases or []:
            if not isinstance(item, dict) or item.get('draft') or item.get('prerelease'):
                continue
            try:
                parts = cls._version_parts(item.get('tag_name', ''))
            except ValueError:
                continue
            if parts[0] == current_major:
                candidates.append((parts, item))
        return max(candidates, key=lambda pair: pair[0])[1] if candidates else None

    def _finish_update_check(self, repo: str, release, error):
        """Render the result of the background release lookup on the Tk main thread."""
        self._update_check_running = False
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        if error is not None:
            if isinstance(error, HTTPError):
                detail = f'أعاد GitHub رمز HTTP {error.code}. تأكد من صحة المستودع العام وأنه يحتوي على إصدار منشور.'
            elif isinstance(error, URLError):
                detail = f'تعذر الاتصال بـ GitHub: {error.reason}'
            else:
                detail = f'تحقق من الإنترنت ومستودع GitHub.\nالتفاصيل: {error}'
            messagebox.showerror('تعذر البحث عن التحديثات', detail, parent=self.root)
            self.status_text.set(self.base_status)
            return
        try:
            if not release:
                messagebox.showinfo('البحث عن التحديثات',
                    f'نسختك الحالية: {APP_VERSION}\nلا يوجد إصدار مستقر من سلسلة 4.x منشور بعد.',
                    parent=self.root)
                return
            tag = str(release.get('tag_name', '')).strip()
            latest_parts = self._version_parts(tag)
            current_parts = self._version_parts(APP_VERSION)
            latest = '.'.join(str(part) for part in latest_parts)
            if latest_parts <= current_parts:
                messagebox.showinfo('البحث عن التحديثات',
                    f'نسختك الحالية: {APP_VERSION}\nأحدث إصدار منشور: {tag}\n\nلا يوجد تحديث أحدث من النسخة المثبتة.',
                    parent=self.root)
                return
            assets = release.get('assets') or []
            setup_asset = next((a for a in assets if str(a.get('name', '')).casefold() == 'schoolpass_setup.exe'), None)
            release_page = f'https://github.com/{repo}/releases/tag/{tag}'
            if not setup_asset:
                messagebox.showwarning('التحديث منشور دون ملف تثبيت',
                    f'وجد البرنامج الإصدار {tag}، لكن ملف SchoolPass_Setup.exe غير مرفق به.\n'
                    'لن يتم توجيهك إلى تنزيل ناقص. على مسؤول المستودع إرفاق ملف المثبّت أولًا.', parent=self.root)
                return
            size = int(setup_asset.get('size') or 0)
            size_text = f'{size / (1024 * 1024):.1f} MB' if size else 'الحجم غير محدد'
            notes = str(release.get('body') or '').strip()[:1600]
            answer = messagebox.askyesno('يتوفر تحديث جديد',
                f'النسخة الحالية: {APP_VERSION}\nالإصدار الجديد: {tag}\nحجم المثبّت: {size_text}\n\n'
                f'ملاحظات الإصدار:\n{notes or "لا توجد ملاحظات إضافية."}\n\n'
                'سيُنزل البرنامج ملف التحديث ويتحقق من سلامته، ثم يشغّل التثبيت تلقائيًا. '
                'سيُغلق SchoolPass أثناء التثبيت وتبقى قاعدة البيانات كما هي.\n\nمتابعة التحديث؟',
                parent=self.root)
            if answer:
                self._download_and_install_update(setup_asset, tag)
        except Exception as exc:
            messagebox.showerror('تعذر قراءة الإصدار', f'بيانات الإصدار على GitHub غير صالحة.\n{exc}', parent=self.root)
        finally:
            self.status_text.set(self.base_status)

    def _download_and_install_update(self, asset, tag):
        """Download and verify the installer before handing off to Inno Setup."""
        import threading
        url = str(asset.get('browser_download_url') or '').strip()
        if not url.startswith('https://'):
            messagebox.showerror('رابط تحديث غير صالح', 'لم يقدّم GitHub رابط تنزيل آمنًا.', parent=self.root)
            return
        self.status_text.set(self.base_status + ' | جارٍ تنزيل التحديث…')
        self.root.update_idletasks()

        def worker():
            installer_path = None
            try:
                request = Request(url, headers={'User-Agent': f'SchoolPass/{APP_VERSION}'})
                with urlopen(request, timeout=90) as response:
                    payload = response.read(250 * 1024 * 1024 + 1)
                if not payload or len(payload) > 250 * 1024 * 1024:
                    raise ValueError('حجم ملف التحديث غير مقبول.')
                digest = hashlib.sha256(payload).hexdigest()
                api = f'https://api.github.com/repos/{self._update_repo}/releases/tags/{tag}'
                req = Request(api, headers={'Accept': 'application/vnd.github+json',
                    'User-Agent': f'SchoolPass/{APP_VERSION}', 'X-GitHub-Api-Version': '2022-11-28'})
                with urlopen(req, timeout=20) as response:
                    release_data = json.loads(response.read(2_000_000).decode('utf-8'))
                checksum_asset = next((x for x in release_data.get('assets', [])
                    if str(x.get('name', '')).casefold() == 'schoolpass_setup.exe.sha256'), None)
                if not checksum_asset:
                    raise ValueError('ملف SHA-256 غير مرفق بالإصدار؛ أُلغي التحديث.')
                checksum_req = Request(checksum_asset['browser_download_url'],
                    headers={'User-Agent': f'SchoolPass/{APP_VERSION}'})
                with urlopen(checksum_req, timeout=20) as response:
                    checksum_text = response.read(4096).decode('ascii', errors='strict')
                expected = checksum_text.strip().split()[0].lower()
                if not re.fullmatch(r'[0-9a-f]{64}', expected) or digest != expected:
                    raise ValueError('فشل التحقق من SHA-256؛ أُلغي التحديث لحماية البرنامج.')
                import tempfile
                fd, installer_path = tempfile.mkstemp(prefix='SchoolPass_Update_', suffix='.exe')
                os.close(fd)
                with open(installer_path, 'wb') as stream:
                    stream.write(payload)
                self.root.after(0, lambda: self._launch_update_installer(installer_path))
            except Exception as exc:
                detail = str(exc)
                try:
                    if installer_path and os.path.exists(installer_path):
                        os.remove(installer_path)
                except OSError:
                    pass
                self.root.after(0, lambda msg=detail: self._update_download_failed(msg))
        threading.Thread(target=worker, name='SchoolPassUpdateDownload', daemon=True).start()

    def _launch_update_installer(self, installer_path):
        try:
            import subprocess
            subprocess.Popen([installer_path, '/SILENT', '/CLOSEAPPLICATIONS',
                '/RESTARTAPPLICATIONS', '/SUPPRESSMSGBOXES'], close_fds=True)
            self.status_text.set('يجري تثبيت التحديث…')
            self.root.after(900, self.close)
        except Exception as exc:
            messagebox.showerror('تعذر بدء التثبيت', f'تم تنزيل التحديث والتحقق منه، لكن تعذر تشغيل المثبّت.\n{exc}',
                parent=self.root)
            self.status_text.set(self.base_status)

    def _update_download_failed(self, detail):
        self.status_text.set(self.base_status)
        messagebox.showerror('فشل تنزيل التحديث أو التحقق منه',
            f'لم يتم تثبيت أي ملف.\n\nالتفاصيل: {detail}', parent=self.root)

    def periodic_backup(self):
        """Refresh local and configured external backups hourly during a long session."""
        if not self.root.winfo_exists():
            return
        self._critical_operation = True
        try:
            core.automatic_backup_if_due(self.current_user['id'])
            error = core.setting('external_backup_last_error', '')
            if error:
                self.status_text.set(self.base_status + ' | تحذير: النسخة الخارجية لم تُحدّث؛ افحص USB/القرص.')
        except Exception as exc:
            try:
                with LOG_PATH.open('a', encoding='utf-8') as log:
                    log.write(f"\n[{now_iso()}] PERIODIC BACKUP ERROR: {exc}\n")
            except OSError:
                pass
        finally:
            self._critical_operation = False
        self.root.after(60 * 60 * 1000, self.periodic_backup)

    def touch(self, _event=None):
        self.last_activity = time.time()

    def build_ui(self):
        """Professional dashboard shell: RTL navigation, six KPIs, charts, alerts and recent activity."""
        shell = ttk.Frame(self.root)
        shell.pack(fill=BOTH, expand=True)

        dark_sidebar = core.setting('theme', 'light') == 'dark'
        palette = getattr(self.root, '_schoolpass_palette', {})
        sidebar_bg = palette.get('green', '#0F766E' if dark_sidebar else '#116B5B')
        sidebar_scroll = ScrollableFrame(shell, inner_style='Sidebar.TFrame',
                                         canvas_background=sidebar_bg, width=250)
        sidebar_scroll.pack(side=RIGHT, fill=Y)
        sidebar_scroll.configure(width=250)
        self.sidebar_scroll = sidebar_scroll
        sidebar = sidebar_scroll.inner
        nav_text = '#FFFFFF'
        nav_hover = '#205B53' if dark_sidebar else '#1A7869'
        brand = ttk.Frame(sidebar, style='Sidebar.TFrame')
        brand.pack(fill=X, padx=16, pady=(22, 16))
        ttk.Label(brand, text='SchoolPass', style='SidebarTitle.TLabel').pack(anchor=E)
        ttk.Label(brand, text='إدارة رخص الدخول والخروج', style='SidebarSub.TLabel').pack(anchor=E, pady=(5, 0))
        ttk.Frame(sidebar, height=1, style='Sidebar.TFrame').pack(fill=X, padx=14, pady=(0, 12))

        def rounded_nav(label, command, *, parent=None, group=False, indent=0):
            """Native Canvas pill button: reliable rounded shape and Arabic text on Windows."""
            height = 44
            canvas = Canvas(parent or sidebar, width=1, height=height, highlightthickness=0, bd=0,
                            background=sidebar_bg, cursor='hand2')
            canvas.pack(fill=X, padx=(10 + indent, 10), pady=3)
            state = {'hover': False, 'open': False}
            shape = canvas.create_polygon(10, 1, 220, 1, 229, 1, 238, 10, 238, 32,
                                          229, 41, 10, 41, 1, 32, 1, 10,
                                          smooth=True, splinesteps=18, fill=sidebar_bg, outline='')
            text_id = canvas.create_text(220, 21, text=rtl_display(label), fill=nav_text,
                                         anchor='e', font=(UI_FONT_FAMILY, 10, 'bold'))
            def redraw(event=None):
                width = max(170, int(event.width) if event else int(canvas.winfo_width() or 230))
                points = [10,1,width-10,1,width-2,8,width-2,34,width-10,41,10,41,2,34,2,8]
                canvas.coords(shape, *points)
                canvas.coords(text_id, width-17, 21)
                canvas.itemconfigure(shape, fill=nav_hover if state['hover'] else sidebar_bg)
            def enter(_event=None):
                state['hover'] = True
                redraw()
            def leave(_event=None):
                state['hover'] = False
                redraw()
            def click(_event=None):
                command()
                return 'break'
            canvas.bind('<Configure>', redraw)
            canvas.bind('<Enter>', enter)
            canvas.bind('<Leave>', leave)
            canvas.bind('<Button-1>', click)
            canvas.bind('<Return>', click)
            canvas.bind('<space>', click)
            return canvas

        rounded_nav('لوحة التحكم', self.refresh_all)
        self.nav_groups = {}
        def add_group(key, title, entries, expanded=False):
            holder = ttk.Frame(sidebar, style='Sidebar.TFrame')
            holder.pack(fill=X, padx=0, pady=(2, 3))
            body = ttk.Frame(holder, style='Sidebar.TFrame')
            state = {'open': bool(expanded)}
            def toggle():
                state['open'] = not state['open']
                if state['open']:
                    body.pack(fill=X, pady=(1, 2))
                else:
                    body.pack_forget()
                header_label = ('-  ' if state['open'] else '+  ') + title
                header.itemconfigure(header_text, text=rtl_display(header_label))
            header = Canvas(holder, width=1, height=43, highlightthickness=0, bd=0,
                            background=sidebar_bg, cursor='hand2')
            header.pack(fill=X, padx=10, pady=2)
            header_shape = header.create_polygon(10,1,220,1,229,9,229,34,220,42,10,42,1,34,1,9,
                                                 smooth=True, splinesteps=18, fill='#315B4B', outline='')
            header_text = header.create_text(212,21,text=rtl_display(('-  ' if expanded else '+  ')+title),
                                             fill='#FFFFFF',anchor='e',font=(UI_FONT_FAMILY,10,'bold'))
            def header_resize(event):
                w=max(170,int(event.width)); header.coords(header_shape,10,1,w-10,1,w-2,9,w-2,34,w-10,42,10,42,2,34,2,9)
                header.coords(header_text,w-17,21)
            header.bind('<Configure>',header_resize)
            header.bind('<Button-1>',lambda _e:toggle())
            header.bind('<Enter>',lambda _e:header.itemconfigure(header_shape,fill=nav_hover))
            header.bind('<Leave>',lambda _e:header.itemconfigure(header_shape,fill='#315B4B'))
            for label, command in entries:
                rounded_nav(label, command, parent=body, indent=12)
            if expanded:
                body.pack(fill=X, pady=(1,2))
            self.nav_groups[key] = {'header':header,'body':body,'state':state,'toggle':toggle}

        add_group('permits','إصدار الرخص',[
            ('رخصة دخول — تأخر',lambda:self.open_record_form('late')),
            ('عودة بعد الغياب',lambda:self.open_record_form('absence_return')),
            ('دخول خاص — طرد / إدارة',lambda:self.open_record_form('special_entry')),
            ('خروج استثنائي',lambda:self.open_record_form('exit_permit')),
        ],expanded=True)
        add_group('students','إدارة التلاميذ',[
            ('ملفات التلاميذ',self.manage_students),
        ])
        add_group('followup','المتابعة والتقارير',[
            ('مركز التقارير والقوالب',self.report_center),
            ('المساعدة ودليل الاستخدام (F1)',self.show_help),
            ('تحليل الغياب والتأخر المتكرر',self.show_student_attention),
            ('مقارنة فترتين وتقارير فصلية',self.show_period_comparison),
            ('سجل العمليات والتصفية',self.open_logs),
            ('الإحصاءات والرسوم',self.show_stats),
            ('التقارير الشهرية',self.monthly_report),
            ('حالات الخروج المفتوحة',self.show_open_exits),
        ])
        if self.current_user['role'] == 'admin':
            add_group('admin','إدارة النظام',[
                ('التقرير اليومي التفصيلي (A4)',self.daily_summary),
                ('إدارة الأساتذة والمواد',self.manage_teachers),
                ('المستخدمون والصلاحيات',self.manage_users),
                ('النسخ الاحتياطي والاستعادة',self.backup_db),
                ('إعدادات المؤسسة والطباعة',self.settings_dialog),
                ('سجل الأنشطة الإدارية',self.audit_view),
                ('حالة النظام والنسخ الاحتياطية',self.show_system_health),
            ])
        ttk.Frame(sidebar, style='Sidebar.TFrame').pack(fill=BOTH, expand=True)
        ttk.Label(sidebar, text=f'الإصدار الرسمي {APP_VERSION}', style='SidebarSub.TLabel').pack(anchor=E, padx=16, pady=14)

        content_outer = ttk.Frame(shell)
        content_outer.pack(side=LEFT, fill=BOTH, expand=True)
        main_scroll = ScrollableFrame(content_outer, inner_style='TFrame', canvas_background=_window_background())
        main_scroll.pack(fill=BOTH, expand=True)
        self.main_scroll = main_scroll
        content = main_scroll.inner
        self.content_frame = content
        content.bind('<Configure>', lambda event: self._adapt_dashboard_layout(event.width), add='+')  # add='+' keeps ScrollableFrame's scroll-region updater
        header = ttk.Frame(content)
        header.pack(fill=X, padx=18, pady=(14, 7))
        right_head = ttk.Frame(header)
        right_head.pack(fill=X, expand=True)
        ttk.Label(right_head, text=setting('school_name', SCHOOL_NAME), style='Title.TLabel').pack(anchor=E)
        ttk.Label(right_head, text='منصة تسيير رخص التلاميذ ومتابعة الدخول والخروج',
                  style='Subtitle.TLabel').pack(anchor=E, pady=(3, 0))
        toolbar = ttk.Frame(header)
        toolbar.pack(fill=X, pady=(7, 0))
        controls = ttk.Frame(toolbar)
        controls.pack(side=LEFT, anchor='w')
        self.maximize_button = ttk.Button(controls, text='□  استعادة / تكبير', command=self.toggle_maximize)
        self.maximize_button.pack(side=LEFT, padx=2)
        self.refresh_button = ttk.Button(controls, text='⟳  تحديث البيانات', command=self.refresh_all)
        self.refresh_button.pack(side=LEFT, padx=2)
        self.update_button = ttk.Button(controls, text='التحقق من وجود تحديثات', command=self.check_for_updates)
        self.update_button.pack(side=LEFT, padx=2)
        self.theme_button = ttk.Button(controls, text=('☀  الوضع النهاري' if core.setting('theme', 'light') == 'dark' else '☾  الوضع الليلي'), command=self.toggle_theme)
        self.theme_button.pack(side=LEFT, padx=2)
        self.user_badge = ttk.Label(toolbar, text=f"{self.current_user['display_name']}  •  {'مدير النظام' if self.current_user['role']=='admin' else 'مشرف'}",
                                    style='Badge.TLabel')
        self.user_badge.pack(side=RIGHT, padx=(0, 6), anchor='center')

        # Large, keyboard-accessible launch tiles inspired by modern school command centers.
        # These are shortcuts only: every tile calls the existing, permission-checked workflow.
        launcher = ttk.Frame(content)
        launcher.pack(fill=X, padx=18, pady=(2, 10))
        launcher_head = ttk.Frame(launcher)
        launcher_head.pack(fill=X, pady=(0, 6))
        ttk.Label(launcher_head, text='الوصول السريع', style='Section.TLabel').pack(side=RIGHT, padx=(0, 10))
        if self.current_user['role'] == 'admin':
            self.customize_button = ttk.Button(
                launcher_head, text='⚙  تخصيص لوحة القيادة',
                command=self.customize_dashboard, style='Accent.TButton')
            self.customize_button.pack(side=RIGHT, padx=8)
        ttk.Label(launcher_head, text='رتّب البطاقات، وأظهر ما تحتاج إليه، وأخفِ ما لا تستخدمه',
                  style='Hint.TLabel').pack(side=LEFT)

        # Keep the grid-managed tiles in their own child frame. The launcher
        # header above uses pack(), and Tkinter forbids mixing pack/grid in
        # the same parent container.
        tile_grid = ttk.Frame(launcher)
        tile_grid.pack(fill=X, expand=True)
        self.launcher_frame = tile_grid

        dark_mode = core.setting('theme', 'light') == 'dark'
        tile_specs = [
            ('＋', 'رخصة دخول — تأخر', 'إصدار رخصة وتسجيل الحالة',
             lambda: self.open_record_form('late'), '#EAF4FF', '#D6E8FF', '#244F7A'),
            ('↗', 'تصريح خروج', 'إصدار التصريح وتسجيل العودة',
             lambda: self.open_record_form('exit_permit'), '#E8F7F0', '#C9EBDD', '#176342'),
            ('↩', 'عودة بعد الغياب', 'تسجيل عودة التلميذ',
             lambda: self.open_record_form('absence_return'), '#FFF4E5', '#F9E2BD', '#805018'),
            ('⚑', 'دخول خاص', 'حالات الطرد أو الدخول لأسباب إدارية',
             lambda: self.open_record_form('special_entry'), '#F2EDFF', '#E0D5FF', '#573A91'),
            ('⌕', 'سجل العمليات', 'عرض السجلات والبحث والتصفية',
             self.open_logs, '#E7F8FA', '#C8EDF0', '#17616B'),
            ('▤', 'الإحصاءات', 'مؤشرات الأداء وتحليل النتائج',
             self.show_stats, '#FFF0F1', '#F9D5DA', '#8B3341'),
        ]
        if self.current_user['role'] == 'admin':
            tile_specs.extend([
                ('▦', 'إدارة التلاميذ', 'استيراد القائمة والبحث فيها',
                 self.manage_students, '#EEF5E8', '#D8E8C8', '#3D642B'),
                ('◷', 'التقرير اليومي', 'إنشاء تقرير يومي للطباعة A4',
                 self.daily_summary, '#FFF0F1', '#F9D5DA', '#8B3341'),
                ('♙', 'الأساتذة والمواد', 'إدارة قائمة الأساتذة واستيرادها',
                 self.manage_teachers, '#EEF5E8', '#D8E8C8', '#3D642B'),
                ('⚙', 'إعدادات المؤسسة', 'النسخ الاحتياطي والطباعة والصلاحيات',
                 self.settings_dialog, '#F0F2F7', '#DCE2EF', '#394A70'),
            ])
        try:
            self.dashboard_preferences = json.loads(core.setting('dashboard_preferences', '{}') or '{}')
            if not isinstance(self.dashboard_preferences, dict):
                self.dashboard_preferences = {}
        except (TypeError, ValueError):
            self.dashboard_preferences = {}
        prefs = self.dashboard_preferences
        saved_order = prefs.get('order', [])
        order_map = {name: index for index, name in enumerate(saved_order)}
        tile_specs.sort(key=lambda item: order_map.get(item[1], 999))
        hidden = set(prefs.get('hidden', [])) if self.current_user['role'] == 'admin' else set()
        tile_specs = [item for item in tile_specs if item[1] not in hidden]
        self.launcher_tiles = []
        self.launcher_tile_records = []
        for symbol, original_title, description, command, light_bg, light_border, light_ink in tile_specs:
            title = prefs.get('labels', {}).get(original_title, original_title)
            custom_color = prefs.get('colors', {}).get(original_title)
            if custom_color and re.fullmatch(r'#[0-9A-Fa-f]{6}', custom_color):
                light_bg = custom_color
                light_border = _shade(custom_color, 0.82)
                light_ink = core.text_color_for(custom_color)
            tile_bg = '#202D40' if dark_mode else '#FFFFFF'
            tile_border = '#3B5365' if dark_mode else '#E3E9EF'
            tile_ink = '#F3F6FA' if dark_mode else '#263746'
            tile = Canvas(tile_grid, height=112, highlightthickness=0, bd=0,
                          background=_window_background(), cursor='hand2', takefocus=True)
            tile.grid(sticky='nsew', padx=4, pady=4)
            shape = tile.create_polygon(14, 2, 260, 2, 270, 12, 270, 100, 260, 110,
                                        14, 110, 4, 100, 4, 12, smooth=True,
                                        splinesteps=20, fill=tile_bg, outline=tile_border, width=2)
            icon = tile.create_oval(0, 0, 38, 38, fill=tile_border, outline='')
            icon_text = tile.create_text(19, 19, text=symbol, fill=tile_ink,
                                          font=(UI_FONT_FAMILY, 17, 'bold'))
            title_id = tile.create_text(0, 59, text=rtl_display(title), fill=tile_ink,
                                        font=(UI_FONT_FAMILY, 11, 'bold'), anchor='center')
            desc_id = tile.create_text(0, 80, text=rtl_display(description), fill=tile_ink,
                                       font=(UI_FONT_FAMILY, 8), anchor='center')
            tile_state = {'hover': False}
            def resize_tile(event, canvas=tile, ids=(shape, icon, icon_text, title_id, desc_id)):
                w = max(190, int(event.width))
                canvas.coords(ids[0], 14, 2, w-14, 2, w-4, 12, w-4, 100, w-14, 110,
                              14, 110, 4, 100, 4, 12)
                cx = w // 2
                canvas.coords(ids[1], cx-20, 8, cx+20, 48)
                canvas.coords(ids[2], cx, 28)
                canvas.coords(ids[3], cx, 66)
                canvas.coords(ids[4], cx, 88)
            tile.bind('<Configure>', resize_tile)
            def enter_tile(_event=None, canvas=tile, state=tile_state, shape_id=shape, border=tile_border):
                state['hover'] = True
                canvas.itemconfigure(shape_id, fill=('#294B52' if dark_mode else '#F0F7F5'))
            def leave_tile(_event=None, canvas=tile, state=tile_state, shape_id=shape, bg=tile_bg):
                state['hover'] = False
                canvas.itemconfigure(shape_id, fill=bg)
            def activate_tile(_event=None, callback=command):
                callback()
                return 'break'
            tile.bind('<Enter>', enter_tile)
            tile.bind('<Leave>', leave_tile)
            tile.bind('<Button-1>', activate_tile)
            tile.bind('<Return>', activate_tile)
            tile.bind('<space>', activate_tile)
            self.launcher_tiles.append(tile)
            self.launcher_tile_records.append({'key': original_title, 'widget': tile})

        # KPI cards remain the live operational summary below the task launcher.
        cards = ttk.Frame(content)
        cards.pack(fill=X, padx=18, pady=(2, 8))
        self.card_values = {}
        card_specs = [
            ('students', 'إجمالي التلاميذ النشطين'), ('today_entry', 'التلاميذ الحاصلون على رخصة الدخول اليوم'), ('today_exit', 'التلاميذ الحاصلون على رخصة الخروج اليوم'),
            ('late', 'التلاميذ المتأخرون اليوم'), ('absence', 'العائدون بعد الغياب اليوم'), ('open', 'خروج دون تسجيل العودة')
        ]
        self.cards_frame = cards
        self.kpi_cards = []
        for col in range(3):
            cards.grid_columnconfigure(col, weight=1, uniform='kpi')
        for idx, (key, label) in enumerate(card_specs):
            card = ttk.Frame(cards, style='Surface.TFrame', padding=(11, 7))
            self.kpi_cards.append(card)
            card.grid(row=idx // 3, column=2 - (idx % 3), sticky='nsew', padx=4, pady=3)
            title_label = ttk.Label(card, text=label, style='CardTitle.TLabel', wraplength=260, justify='right')
            title_label.pack(anchor=E)
            value = ttk.Label(card, text='—', style='CardValue.TLabel')
            value.pack(anchor=E, pady=(3, 0))
            self.card_values[key] = value
            detail_keys = {'today_entry': 'today_entry', 'today_exit': 'today_exit', 'late': 'today_late',
                           'absence': 'today_absence', 'open': 'open_exits'}
            if key in detail_keys:
                for clickable in (card, title_label, value):
                    clickable.bind('<Button-1>', lambda _e, metric=detail_keys[key]: self.open_dashboard_details(metric))
                    try: clickable.configure(cursor='hand2')
                    except Exception: pass

        intervention = ttk.Frame(content, style='Surface.TFrame', padding=(15, 10))
        intervention.pack(fill=X, padx=18, pady=(2, 8))
        intervention_head = ttk.Frame(intervention, style='Surface.TFrame')
        intervention_head.pack(fill=X)
        ttk.Label(intervention_head, text='حالات تحتاج تدخلاً', style='Section.TLabel').pack(side=RIGHT)
        ttk.Button(intervention_head, text='الخروج المتأخر', command=self.show_open_exits).pack(side=LEFT, padx=3)
        ttk.Button(intervention_head, text='رخص لم تُطبع', command=lambda: self.show_intervention_list('unprinted')).pack(side=LEFT, padx=3)
        ttk.Button(intervention_head, text='التأخر المتكرر', command=lambda: self.show_intervention_list('repeated_late')).pack(side=LEFT, padx=3)
        self.intervention_text = DisplayStringVar(value='جارٍ فحص الحالات المفتوحة...')
        ttk.Label(intervention, textvariable=self.intervention_text, style='Subtitle.TLabel',
                  justify='right', wraplength=900).pack(fill=X, anchor=E, pady=(5, 0))

        activity = ttk.Frame(content, style='Surface.TFrame', padding=(15, 12))
        activity.pack(fill=X, padx=18, pady=(3, 12))
        activity_header = ttk.Frame(activity, style='Surface.TFrame')
        activity_header.pack(fill=X, pady=(0, 9))
        ttk.Label(activity_header, text='آخر العمليات المسجلة', style='Section.TLabel').pack(side=RIGHT)
        self.home_activity_count = DisplayStringVar(value='آخر 8 عمليات')
        ttk.Label(activity_header, textvariable=self.home_activity_count, style='Hint.TLabel').pack(side=RIGHT, padx=12)
        ttk.Button(activity_header, text='فتح سجل العمليات بالكامل', command=self.open_logs,
                   style='Accent.TButton').pack(side=LEFT, padx=3)
        search_row = ttk.Frame(activity, style='Surface.TFrame')
        search_row.pack(fill=X, pady=(0, 8))
        self.home_search_var = StringVar()
        search_entry = ttk.Entry(search_row, textvariable=self.home_search_var,
                                 justify='right', font=(UI_FONT_FAMILY, 12, 'bold'))
        search_entry.pack(side=RIGHT, fill=X, expand=True, padx=(0, 7))
        search_entry.bind('<Return>', lambda _e: self.open_logs(self.home_search_var.get().strip()))
        ttk.Button(search_row, text='بحث في السجل',
                   command=lambda: self.open_logs(self.home_search_var.get().strip()),
                   style='Gold.TButton').pack(side=LEFT, padx=3)
        columns = ('seq', 'record_no', 'kind', 'student', 'class_name', 'issued', 'status')
        self.home_activity_tree = ttk.Treeview(activity, columns=columns, show='headings', height=7)
        for col, label, width in (
            ('seq', 'م', 48), ('record_no', 'رقم الرخصة', 135), ('kind', 'نوع العملية', 170),
            ('student', 'التلميذ', 210), ('class_name', 'القسم', 150),
            ('issued', 'التاريخ والوقت', 155), ('status', 'الحالة', 100)
        ):
            self.home_activity_tree.heading(col, text=label)
            self.home_activity_tree.column(col, width=width, minwidth=55, anchor=E, stretch=True)
        home_scroll = ttk.Scrollbar(activity, orient='vertical', command=self.home_activity_tree.yview)
        self.home_activity_tree.configure(yscrollcommand=home_scroll.set)
        home_scroll.pack(side=LEFT, fill=Y)   # scrollbar first: the expanding table must not push it out of view
        self.home_activity_tree.pack(side=RIGHT, fill=BOTH, expand=True)
        self.home_activity_tree.bind('<Double-1>', self.open_home_record)
        self._apply_home_activity_tags()

        self.status_text = DisplayStringVar(value='')
        status = ttk.Label(content_outer, textvariable=self.status_text, style='Status.TLabel')
        status.pack(fill=X, side='bottom')
        self.root.after_idle(lambda: self._adapt_dashboard_layout(self.content_frame.winfo_width()))

    def customize_dashboard(self):
        """Admin-only customization of shortcut order, visibility, labels and colors."""
        if self.current_user['role'] != 'admin':
            messagebox.showwarning('صلاحيات غير كافية', 'هذه الوظيفة متاحة لمدير النظام فقط.', parent=self.root)
            return
        win = Toplevel(self.root)
        win.title('مركز تخصيص لوحة القيادة')
        win.geometry('820x620')
        win.minsize(700, 540)
        win.transient(self.root)
        win.grab_set()
        prefs = json.loads(json.dumps(getattr(self, 'dashboard_preferences', {})))
        prefs.setdefault('order', [])
        prefs.setdefault('hidden', [])
        prefs.setdefault('labels', {})
        prefs.setdefault('colors', {})
        keys = ['رخصة دخول — تأخر', 'تصريح خروج', 'عودة بعد الغياب', 'دخول خاص',
                'سجل العمليات', 'الإحصاءات', 'إدارة التلاميذ', 'التقرير اليومي',
                'الأساتذة والمواد', 'إعدادات المؤسسة']
        order = prefs.get('order', [])
        keys.sort(key=lambda key: order.index(key) if key in order else 999)
        ttk.Label(win, text='مركز التحكم بالواجهة: اختر بطاقة ثم عدّل اسمها ولونها وترتيبها أو أخفها. التغييرات لا تمس بيانات التلاميذ.',
                  style='Subtitle.TLabel').pack(anchor=E, padx=18, pady=(16, 8))
        body = ttk.Frame(win)
        body.pack(fill=BOTH, expand=True, padx=16, pady=8)
        listing = ttk.Treeview(body, columns=('card',), show='tree', height=14, selectmode='browse')
        listing.pack(side=RIGHT, fill=BOTH, expand=True, padx=(8, 0))
        buttons = ttk.Frame(body)
        buttons.pack(side=LEFT, fill=Y)
        def selected():
            value = listing.selection()
            return int(value[0]) if value else None
        def render(index=0):
            for child in listing.get_children(''):
                listing.delete(child)
            for position, key in enumerate(keys):
                marker = '✓' if key not in prefs['hidden'] else '—'
                listing.insert('', END, iid=str(position), text=marker + '   ' + prefs['labels'].get(key, key))
            if keys:
                listing.selection_set(str(max(0, min(index, len(keys)-1))))
        def move(delta):
            index = selected()
            if index is None:
                return
            target = index + delta
            if 0 <= target < len(keys):
                keys[index], keys[target] = keys[target], keys[index]
                render(target)
        def toggle():
            index = selected()
            if index is None:
                return
            key = keys[index]
            if key in prefs['hidden']:
                prefs['hidden'].remove(key)
            else:
                prefs['hidden'].append(key)
            render(index)
        def rename():
            index = selected()
            if index is None:
                return
            key = keys[index]
            value = name_var.get().strip()
            if not value:
                messagebox.showwarning('اسم غير صالح', 'اكتب اسماً للبطاقة أولاً.', parent=win)
                return
            prefs['labels'][key] = value[:48]
            render(index)
        def choose_color():
            index = selected()
            if index is None:
                return
            key = keys[index]
            result = colorchooser.askcolor(parent=win, title='لون البطاقة')
            if result and result[1]:
                prefs['colors'][key] = result[1]
                messagebox.showinfo('لون البطاقة', 'تم اختيار اللون؛ احفظ التخصيص لتطبيقه.', parent=win)
        ttk.Button(buttons, text='↑ للأعلى', command=lambda: move(-1)).pack(fill=X, pady=3)
        ttk.Button(buttons, text='↓ للأسفل', command=lambda: move(1)).pack(fill=X, pady=3)
        ttk.Button(buttons, text='إظهار البطاقة / إخفاؤها', command=toggle).pack(fill=X, pady=3)
        ttk.Button(buttons, text='تغيير لون البطاقة', command=choose_color).pack(fill=X, pady=3)
        name_var = StringVar()
        row = ttk.Frame(win)
        row.pack(fill=X, padx=18, pady=8)
        ttk.Label(row, text='اسم البطاقة:', style='Hint.TLabel').pack(side=RIGHT, padx=5)
        ttk.Entry(row, textvariable=name_var, justify='right').pack(side=RIGHT, fill=X, expand=True)
        ttk.Button(row, text='تطبيق الاسم', command=rename).pack(side=LEFT, padx=4)
        def save():
            prefs['order'] = keys[:]
            try:
                core.set_setting('dashboard_preferences', json.dumps(prefs, ensure_ascii=False))
                self.dashboard_preferences = prefs
                audit(self.current_user['id'], 'تخصيص لوحة القيادة', 'settings', 'dashboard_preferences',
                      'تغيير ترتيب البطاقات وظهورها وتسمياتها وألوانها')
                win.destroy()
                self._rebuild_dashboard_view()
            except USER_ERRORS as exc:
                show_error(win, 'تعذر حفظ التخصيص', exc)
        footer = ttk.Frame(win)
        footer.pack(fill=X, padx=16, pady=(4, 14))
        def reset():
            prefs.update({'order': [], 'hidden': [], 'labels': {}, 'colors': {}})
            keys[:] = ['رخصة دخول — تأخر', 'تصريح خروج', 'عودة بعد الغياب', 'دخول خاص',
                       'سجل العمليات', 'الإحصاءات', 'إدارة التلاميذ', 'التقرير اليومي',
                       'الأساتذة والمواد', 'إعدادات المؤسسة']
            render()
        ttk.Button(footer, text='استعادة التصميم الأصلي', command=reset).pack(side=RIGHT)
        ttk.Button(footer, text='حفظ تصميمي', command=save, style='Accent.TButton').pack(side=LEFT)
        ttk.Button(footer, text='إلغاء', command=win.destroy).pack(side=LEFT, padx=5)
        render()

    def _rebuild_dashboard_view(self):
        """Recreate the presentation after changing dashboard preferences."""
        try:
            for child in self.root.winfo_children():
                child.destroy()
            make_style(self.root)
            self.build_ui()
            self.status_text.set(self.base_status)
            self.refresh_records()
        except Exception as exc:
            show_error(self.root, 'تعذر تطبيق تخصيص لوحة القيادة', exc)

    def toggle_theme(self):
        """Persist and apply the light/dark theme without changing school data."""
        try:
            current = core.setting('theme', 'light')
            selected = 'dark' if current != 'dark' else 'light'
            core.set_setting('theme', selected)
            make_style(self.root)
            self._apply_home_activity_tags()
            palette = getattr(self.root, '_schoolpass_palette', {})
            surface_background = palette.get('bg', '#111827' if selected == 'dark' else '#F3F5F7')
            sidebar_background = palette.get('green', '#0F766E' if selected == 'dark' else '#116B5B')
            if hasattr(self, 'main_scroll'):
                self.main_scroll.set_canvas_background(surface_background)
            if hasattr(self, 'sidebar_scroll'):
                self.sidebar_scroll.set_canvas_background(sidebar_background)
            if hasattr(self, 'launcher_tiles'):
                self._rebuild_dashboard_view()
            if hasattr(self, 'theme_button'):
                self.theme_button.configure(text='☀  الوضع النهاري' if selected == 'dark' else '☾  الوضع الليلي')
            self.root.update_idletasks()
        except Exception as exc:
            show_error(self.root, 'تعذر تغيير المظهر', exc)

    def _adapt_dashboard_layout(self, available_width: int):
        """Reflow dashboard cards and controls as the available width changes."""
        width = max(1, int(available_width or 1))
        if hasattr(self, 'kpi_cards'):
            columns = 3 if width >= 1050 else (2 if width >= 650 else 1)
            for index, card in enumerate(self.kpi_cards):
                card.grid_configure(row=index // columns, column=columns - 1 - (index % columns))
            for col in range(3):
                self.cards_frame.grid_columnconfigure(col, weight=1 if col < columns else 0,
                                                      uniform='kpi' if col < columns else '')
        launcher_columns = _launcher_layout_columns(width)
        if hasattr(self, 'launcher_tiles') and hasattr(self, 'launcher_frame'):
            for col in range(4):
                self.launcher_frame.grid_columnconfigure(col, weight=1 if col < launcher_columns else 0,
                                                          uniform='launcher' if col < launcher_columns else '')
            for index, tile in enumerate(self.launcher_tiles):
                tile.grid_configure(row=index // launcher_columns, column=index % launcher_columns,
                                    sticky='nsew')
        compact = width < 900
        if hasattr(self, 'maximize_button'):
            self.maximize_button.configure(text='□ تكبير' if compact else '□ استعادة / تكبير')
            self.refresh_button.configure(text='⟳ تحديث' if compact else '⟳ تحديث البيانات')
            self.update_button.configure(text='تحديثات' if compact else 'التحقق من وجود تحديثات')
            self.theme_button.configure(text=('☀ نهاري' if compact else '☀ الوضع النهاري') if core.setting('theme', 'light') == 'dark'
                                        else ('☾ ليلي' if compact else '☾ الوضع الليلي'))
        if hasattr(self, 'customize_button'):
            self.customize_button.configure(text='تخصيص' if compact else 'تخصيص لوحة القيادة')

    def _sort_main_tree(self, column):
        data = [(self.tree.set(item, column), item) for item in self.tree.get_children('')]
        reverse = getattr(self, '_main_sort_reverse', {}).get(column, False)
        data.sort(key=lambda item: str(item[0]).casefold(), reverse=reverse)
        for index, (_value, item) in enumerate(data):
            self.tree.move(item, '', index)
        if not hasattr(self, '_main_sort_reverse'):
            self._main_sort_reverse = {}
        self._main_sort_reverse[column] = not reverse

    def _apply_home_activity_tags(self):
        if not hasattr(self, 'home_activity_tree'):
            return
        dark = core.setting('theme', 'light') == 'dark'
        self.home_activity_tree.tag_configure('late', background='#4A3D23' if dark else '#FFF7E6')
        self.home_activity_tree.tag_configure('absence', background='#253C4B' if dark else '#EDF6FF')
        self.home_activity_tree.tag_configure('exit', background='#263F34' if dark else '#ECF6F0')
        self.home_activity_tree.tag_configure('special', background='#4A302B' if dark else '#FFF0EB')
        self.home_activity_tree.tag_configure('cancelled', foreground='#FF9C9C' if dark else '#A12D2D')

    def refresh_home_activity(self):
        if not hasattr(self, 'home_activity_tree'):
            return
        try:
            with db_connect() as conn:
                rows = conn.execute(
                    "SELECT r.id,r.record_no,r.kind,r.student_name,r.class_name,"
                    "COALESCE(NULLIF(r.issued_at,''),r.created_at) AS issued_at,r.status "
                    "FROM records r ORDER BY r.id DESC LIMIT 8"
                ).fetchall()
            for item in self.home_activity_tree.get_children(''):
                self.home_activity_tree.delete(item)
            for number, row in enumerate(rows, 1):
                tag = 'late' if row['kind'] == 'late' else (
                    'absence' if row['kind'] == 'absence_return' else (
                    'special' if row['kind'] == 'special_entry' else 'exit'))
                if row['status'] == 'cancelled':
                    tag = 'cancelled'
                self.home_activity_tree.insert(
                    '', END, iid=str(row['id']),
                    values=(number, row['record_no'], kind_label(row['kind']),
                            row['student_name'], row['class_name'], row['issued_at'],
                            status_label(row['status'])), tags=(tag,))
            if hasattr(self, 'home_activity_count'):
                self.home_activity_count.set(f'{len(rows)} عمليات حديثة')
        except Exception:
            if hasattr(self, 'home_activity_count'):
                self.home_activity_count.set('تعذر تحديث آخر العمليات')

    def open_home_record(self, _event=None):
        if not hasattr(self, 'home_activity_tree'):
            return
        selection = self.home_activity_tree.selection()
        if selection:
            self.show_record(int(selection[0]))

    def refresh_dashboard(self):
        """Refresh only the live KPI cards and the compact operational status line."""
        metrics = core.dashboard_metrics()
        today = metrics['today']
        intervention = core.dashboard_intervention_items()
        if hasattr(self, 'intervention_text'):
            exit_status = (
                f"خروج متأخر: {intervention['overdue_count']} من أصل {intervention['open_count']} حالة مفتوحة "
                f"(حد التنبيه {intervention['overdue_minutes']} دقيقة)"
                if intervention['overdue_count'] else
                f"لا يوجد خروج تجاوز حد التنبيه ({intervention['overdue_minutes']} دقيقة)"
            )
            self.intervention_text.set(
                f"{exit_status} | رخص غير مطبوعة: {intervention['unprinted_count']} | "
                f"تلاميذ بتأخر متكرر: {intervention['repeated_late_count']} "
                f"(الحد {intervention['late_threshold']} مرات هذا الشهر)."
            )
        values = {
            'students': metrics['students_active'],
            'today_entry': today['entry_students'],
            'today_exit': today['exit_students'],
            'late': today['late_students'],
            'absence': today['absence_students'],
            'open': metrics['open_exits'],
        }
        for key, value in values.items():
            widget = getattr(self, 'card_values', {}).get(key)
            if widget is not None:
                widget.configure(text=str(value))
        if hasattr(self, 'status_text'):
            self.status_text.set(
                self.base_status +
                f"  |  دخول اليوم: {today['entry_students']}  |  تأخر: {today['late_students']}" +
                f"  |  خروج: {today['exit_students']}  |  حالات خروج مفتوحة: {metrics['open_exits']}"
            )

    def open_dashboard_details(self, key: str):
        try:
            rows = core.dashboard_detail_records(key)
        except USER_ERRORS as exc:
            show_error(self.root, 'تعذر عرض تفاصيل الإحصائية', exc)
            return
        labels = {
            'today_entry': 'التلاميذ الحاصلون على رخصة الدخول اليوم',
            'today_late': 'التلاميذ المتأخرون اليوم',
            'today_absence': 'العائدون بعد الغياب اليوم',
            'today_exit': 'التلاميذ الحاصلون على رخصة الخروج اليوم',
            'today_all': 'جميع الرخص الصادرة اليوم',
            'week_all': 'الرخص الصادرة خلال آخر 7 أيام',
            'month_all': 'الرخص الصادرة منذ بداية الشهر',
            'open_exits': 'تصاريح الخروج التي لم تُسجل عودتها',
        }
        win = Toplevel(self.root)
        win.title(labels.get(key, 'تفاصيل الإحصائية'))
        win.geometry('1080x560')
        win.minsize(820, 440)
        win.transient(self.root)
        ttk.Label(win, text=labels.get(key, 'تفاصيل الإحصائية'), style='Title.TLabel').pack(anchor=E, padx=16, pady=(14, 5))
        distinct = len({r['student_key'] for r in rows})
        ttk.Label(win, text=f"عدد السجلات: {len(rows)}    |    عدد التلاميذ: {distinct}", style='Subtitle.TLabel').pack(anchor=E, padx=18, pady=(0, 7))
        cols = ('record_no', 'time', 'kind', 'student', 'class', 'supervisor', 'status')
        wrap = ttk.Frame(win); wrap.pack(fill=BOTH, expand=True, padx=12, pady=8)
        tree = ttk.Treeview(wrap, columns=cols, show='headings')
        for col, title, width in [('record_no','رقم الرخصة',125),('time','التاريخ والوقت',155),('kind','نوع الرخصة',190),
                                  ('student','التلميذ',190),('class','القسم',130),('supervisor','المشرف',125),('status','الحالة',100)]:
            tree.heading(col, text=title); tree.column(col, width=width, anchor=E)
        sy = ttk.Scrollbar(wrap, orient='vertical', command=tree.yview)
        sx = ttk.Scrollbar(wrap, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        sx.pack(side='bottom', fill=X); sy.pack(side=RIGHT, fill=Y); tree.pack(side=LEFT, fill=BOTH, expand=True)
        for r in rows:
            tree.insert('', END, iid=str(r['id']), values=(r['record_no'], r.get('issued_at') or r.get('created_at'),
                kind_label(r['kind']), r['student_name'], r['class_name'], r.get('supervisor') or '—', status_label(r['status'])))
        tree.bind('<Double-1>', lambda _e: self.show_record(int(tree.selection()[0])) if tree.selection() else None)
        ttk.Button(win, text='عرض تفاصيل السجل المحدد', command=lambda: self.show_record(int(tree.selection()[0])) if tree.selection() else messagebox.showinfo('اختيار', 'حدد سجلًا أولًا.', parent=win), style='Accent.TButton').pack(side='bottom', pady=(0, 12), before=wrap)

    def daily_summary(self):
        """Generate the director-ready A4 daily handover report and open print options."""
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        path = core.DATA_DIR / 'prints' / f'SchoolPass_Daily_Report_{date_today()}_{stamp}.pdf'
        try:
            out = core.create_daily_report_pdf(path, date_today(), self.current_user['id'])
        except (USER_ERRORS + (ImportError,)) as exc:
            show_error(self.root, 'تعذر إنشاء التقرير اليومي', exc)
            return
        self._show_print_options(out, self.root, title='التقرير اليومي — ورقة A4 للمدير')

    def show_intervention_list(self, kind):
        data = core.dashboard_intervention_items()
        if kind == 'unprinted':
            rows = data['unprinted']
            title = 'الرخص والسجلات التي لم تُطبع'
            cols = ('record_no', 'student', 'class', 'kind', 'issued')
            headings = [('record_no', 'رقم الرخصة', 130), ('student', 'التلميذ', 200),
                        ('class', 'القسم', 130), ('kind', 'النوع', 150), ('issued', 'تاريخ الإصدار', 160)]
            values = lambda row: (row['record_no'], row['student_name'], row['class_name'],
                                  {'late':'تأخر','absence_return':'عودة بعد غياب','special_entry':'دخول خاص','exit_permit':'خروج'}.get(row['kind'], row['kind']),
                                  row['issued'])
        elif kind == 'repeated_late':
            rows = data['repeated_late']
            title = 'التلاميذ ذوو التأخر المتكرر هذا الشهر'
            cols = ('student', 'class', 'count')
            headings = [('student', 'التلميذ', 240), ('class', 'القسم', 180), ('count', 'مرات التأخر', 130)]
            values = lambda row: (row['student_name'], row['class_name'], row['late_count'])
        else:
            return
        win = Toplevel(self.root)
        win.title(title)
        win.geometry('820x480')
        win.minsize(640, 360)
        win.transient(self.root)
        ttk.Label(win, text=title, style='Title.TLabel').pack(anchor=E, padx=14, pady=10)
        wrap = ttk.Frame(win)
        wrap.pack(fill=BOTH, expand=True, padx=12, pady=8)
        tree = ttk.Treeview(wrap, columns=cols, show='headings')
        for col, heading, width in headings:
            tree.heading(col, text=heading)
            tree.column(col, width=width, anchor=E)
        scroll = ttk.Scrollbar(wrap, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=LEFT, fill=Y)
        tree.pack(side=RIGHT, fill=BOTH, expand=True)
        for row in rows:
            tree.insert('', END, values=values(row))
        ttk.Label(win, text=f'عدد الحالات: {len(rows)}', style='Status.TLabel').pack(fill=X, side='bottom')

    def show_period_comparison(self):
        today = date.today()
        current_start = today.replace(day=1)
        previous_end = current_start - timedelta(days=1)
        previous_start = previous_end.replace(day=1)
        win = Toplevel(self.root)
        win.title('مقارنة فترتين — SchoolPass')
        win.geometry('860x520')
        win.minsize(680, 420)
        win.transient(self.root)
        top = ttk.Frame(win, padding=14)
        top.pack(fill=X)
        ttk.Label(top, text='مقارنة التقارير بين فترتين', style='Title.TLabel').pack(anchor=E)
        ttk.Label(top, text='أدخل تاريخ البداية والنهاية لكل فترة بصيغة YYYY-MM-DD. المقارنة تشمل السجلات غير الملغاة.',
                  style='Subtitle.TLabel', wraplength=820, justify='right').pack(anchor=E, pady=(3, 8))
        a_start, a_end = StringVar(value=previous_start.isoformat()), StringVar(value=previous_end.isoformat())
        b_start, b_end = StringVar(value=current_start.isoformat()), StringVar(value=today.isoformat())
        def period_row(label, start_var, end_var):
            row = ttk.Frame(top)
            row.pack(fill=X, pady=3)
            ttk.Label(row, text=label, width=14).pack(side=RIGHT)
            ttk.Label(row, text='من').pack(side=RIGHT, padx=3)
            ttk.Entry(row, textvariable=start_var, width=13, justify='center').pack(side=RIGHT, padx=3)
            ttk.Label(row, text='إلى').pack(side=RIGHT, padx=3)
            ttk.Entry(row, textvariable=end_var, width=13, justify='center').pack(side=RIGHT, padx=3)
        period_row('الفترة الأولى', a_start, a_end)
        period_row('الفترة الثانية', b_start, b_end)
        columns = ('metric', 'a', 'b', 'delta')
        tree = ttk.Treeview(win, columns=columns, show='headings', height=10)
        for col, title, width in [('metric','المؤشر',280),('a','الفترة الأولى',150),
                                  ('b','الفترة الثانية',150),('delta','الفرق (الثانية - الأولى)',180)]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=E)
        scroll = ttk.Scrollbar(win, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=LEFT, fill=Y, padx=(10, 0), pady=8)
        tree.pack(side=RIGHT, fill=BOTH, expand=True, padx=10, pady=8)
        status = DisplayStringVar(value='')
        ttk.Label(win, textvariable=status, style='Status.TLabel').pack(fill=X, side='bottom')
        def compare():
            try:
                result = core.compare_reporting_periods(a_start.get(), a_end.get(), b_start.get(), b_end.get())
            except USER_ERRORS as exc:
                show_error(win, 'تعذر مقارنة الفترتين', exc)
                return
            tree.delete(*tree.get_children())
            first, second = result['period_a'], result['period_b']
            metrics = [('إجمالي العمليات', first['permits'], second['permits']),
                       ('عدد التلاميذ المختلفين', first['students'], second['students']),
                       ('رخص التأخر', first['by_kind']['late'], second['by_kind']['late']),
                       ('العودة بعد الغياب', first['by_kind']['absence_return'], second['by_kind']['absence_return']),
                       ('الدخول الخاص', first['by_kind']['special_entry'], second['by_kind']['special_entry']),
                       ('تصاريح الخروج', first['by_kind']['exit_permit'], second['by_kind']['exit_permit']),
                       ('تسجيل العودة', first['by_kind']['exit_return'], second['by_kind']['exit_return'])]
            for label, value_a, value_b in metrics:
                tree.insert('', END, values=(label, value_a, value_b, f'{value_b - value_a:+d}'))
            status.set(f"الأولى: {first['start']} إلى {first['end']} | الثانية: {second['start']} إلى {second['end']}")
        ttk.Button(top, text='تنفيذ المقارنة', command=compare, style='Accent.TButton').pack(anchor=E, pady=(7, 0))
        compare()

    def show_student_attention(self):
        win = Toplevel(self.root)
        win.title('تحليل الغياب والتأخر المتكرر')
        win.geometry('920x560')
        win.minsize(720, 420)
        win.transient(self.root)
        header = ttk.Frame(win, padding=14)
        header.pack(fill=X)
        ttk.Label(header, text='التلاميذ الذين يحتاجون إلى متابعة', style='Title.TLabel').pack(anchor=E)
        ttk.Label(header, text='تحليل شهري للسجلات المسجلة فقط؛ النتائج مؤشرات للمراجعة وليست قرارات آلية.',
                  style='Subtitle.TLabel', wraplength=850, justify='right').pack(anchor=E, pady=(3, 8))
        controls = ttk.Frame(header)
        controls.pack(fill=X, pady=4)
        month = StringVar(value=date.today().strftime('%Y-%m'))
        min_lates = StringVar(value='3')
        min_absence = StringVar(value='3')
        ttk.Label(controls, text='الشهر YYYY-MM').pack(side=RIGHT, padx=4)
        ttk.Entry(controls, textvariable=month, width=10, justify='center').pack(side=RIGHT, padx=4)
        ttk.Label(controls, text='حد التأخر').pack(side=RIGHT, padx=4)
        ttk.Entry(controls, textvariable=min_lates, width=5, justify='center').pack(side=RIGHT, padx=4)
        ttk.Label(controls, text='حد أيام الغياب').pack(side=RIGHT, padx=4)
        ttk.Entry(controls, textvariable=min_absence, width=5, justify='center').pack(side=RIGHT, padx=4)
        cols = ('student', 'class', 'late', 'absence_events', 'absence_days')
        tree = ttk.Treeview(win, columns=cols, show='headings')
        for col, title, width in [
            ('student', 'التلميذ', 220), ('class', 'القسم', 150),
            ('late', 'مرات التأخر', 110), ('absence_events', 'فترات الغياب', 110),
            ('absence_days', 'أيام الغياب', 110)
        ]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=E)
        scroll = ttk.Scrollbar(win, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=LEFT, fill=Y, padx=(10, 0), pady=8)
        tree.pack(side=RIGHT, fill=BOTH, expand=True, padx=10, pady=8)
        status = DisplayStringVar(value='')
        ttk.Label(win, textvariable=status, style='Status.TLabel').pack(fill=X, side='bottom')
        def refresh():
            try:
                rows = core.student_attention_report(month.get().strip(), min_lates.get(), min_absence.get())
            except (USER_ERRORS + (TypeError,)):
                messagebox.showerror('تعذر التحليل', 'تحقق من الشهر YYYY-MM، وحدود التأخر وأيام الغياب.', parent=win)
                return
            tree.delete(*tree.get_children())
            for row in rows:
                tree.insert('', END, iid=str(row['student_key']),
                            values=(row['student_name'], row['class_name'], row['late_count'],
                                    row['absence_events'], row['absence_days']))
            status.set(f'عدد الحالات التي تجاوزت أحد الحدين: {len(rows)}')
        def summon_guardian():
            selected = tree.selection()
            if not selected:
                messagebox.showinfo('اختيار التلميذ', 'حدد تلميذًا من القائمة أولًا.', parent=win)
                return
            path = filedialog.asksaveasfilename(parent=win, title='حفظ استدعاء ولي الأمر',
                defaultextension='.pdf', initialfile=f"استدعاء_ولي_أمر_{selected[0]}_{month.get()}.pdf",
                filetypes=[('PDF', '*.pdf')])
            if not path:
                return
            try:
                out = core.create_guardian_summons_pdf(path, selected[0], self.current_user['id'], month.get().strip())
                self._show_print_options(out, win, title='استدعاء ولي أمر — PDF')
            except USER_ERRORS as exc:
                show_error(win, 'تعذر إنشاء الاستدعاء', exc)
        actions = ttk.Frame(win)
        actions.pack(fill=X, side='bottom', padx=12, pady=10)
        ttk.Button(actions, text='إنشاء استدعاء ولي الأمر (PDF)', command=summon_guardian,
                   style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(controls, text='تحليل', command=refresh, style='Accent.TButton').pack(side=LEFT, padx=4)
        refresh()

    def show_help(self):
        win = Toplevel(self.root)
        win.title('المساعدة ودليل استخدام SchoolPass')
        win.geometry('780x650')
        win.minsize(640, 480)
        win.transient(self.root)
        body = ttk.Frame(win, padding=18)
        body.pack(fill=BOTH, expand=True)
        ttk.Label(body, text='دليل الاستخدام السريع', style='Title.TLabel').pack(anchor=E)
        ttk.Label(body, text='يمكن فتح هذه النافذة في أي وقت بالضغط على F1.',
                  style='Subtitle.TLabel').pack(anchor=E, pady=(3, 10))
        content = (
            'إصدار الرخص والمتابعة\\n'
            '• استخدم الوصول السريع أو القائمة الجانبية لإصدار رخصة دخول أو خروج.\\n'
            '• ابحث عن التلميذ بالاسم أو رقم التعريف، ثم راجع بياناته قبل الحفظ.\\n'
            '• سجّل عودة التلميذ من نافذة تفاصيل رخصة الخروج؛ لا تصدر رخصة خروج ثانية قبل إغلاق السابقة.\\n\\n'
            'البحث والتنقل\\n'
            '• Ctrl+F: الانتقال إلى البحث السريع.\\n'
            '• Ctrl+1: رخصة دخول بسبب التأخر.\\n'
            '• Ctrl+2: عودة بعد الغياب.\\n'
            '• Ctrl+3: تصريح خروج.\\n'
            '• Ctrl+4: دخول خاص.\\n'
            '• F5: تحديث البيانات.\\n'
            '• F11: ملء الشاشة.\\n'
            '• F1: فتح هذا الدليل.\\n\\n'
            'الأمان والنسخ الاحتياطي\\n'
            '• تُقفل الجلسة تلقائيًا بعد 10 دقائق من الخمول افتراضيًا؛ يمكن للمدير تغيير المدة من إعدادات المؤسسة.\\n'
            '• بعد خمس محاولات دخول خاطئة يبدأ قفل مؤقت متدرج.\\n'
            '• راجع النسخ الاحتياطي دوريًا، واحتفظ بنسخة على قرص أو USB منفصل.\\n'
            '• شاشة «صحة النظام» تعرض سلامة قاعدة البيانات وحالة أحدث نسخة احتياطية ومساحة القرص.\\n\\n'
            'رموز QR\\n'
            '• البرنامج ينشئ رموز QR ويطبعها، لكنه لا يمسحها بالكاميرا حاليًا.\\n'
            '• لا تعتمد على الرمز وحده؛ تحقق من بيانات الرخصة ووقت انتهائها.'
        )
        help_wrap = ttk.Frame(body)
        help_wrap.pack(fill=BOTH, expand=True)
        text_box = Text(help_wrap, wrap='word', height=22, font=(UI_FONT_FAMILY, 10),
                        background=getattr(self.root, '_schoolpass_palette', {}).get('surface', '#FFFFFF'),
                        foreground=getattr(self.root, '_schoolpass_palette', {}).get('ink', '#243244'),
                        relief='flat', padx=12, pady=10)
        help_scroll = ttk.Scrollbar(help_wrap, orient='vertical', command=text_box.yview)
        text_box.configure(yscrollcommand=help_scroll.set)
        help_scroll.pack(side=RIGHT, fill=Y)
        text_box.pack(side=LEFT, fill=BOTH, expand=True)
        text_box.insert('1.0', rtl_display(content))
        text_box.tag_configure('rtl', justify='right', lmargin1=8, lmargin2=8, rmargin=8)
        text_box.configure(state='disabled')
        ttk.Button(body, text='إغلاق', command=win.destroy).pack(anchor=E, pady=(10, 0))

    def show_system_health(self):
        if self.current_user['role'] != 'admin':
            return
        win = Toplevel(self.root)
        win.title('صحة النظام — SchoolPass')
        win.geometry('760x540')
        win.minsize(620, 440)
        win.transient(self.root)
        body = ttk.Frame(win, padding=18)
        body.pack(fill=BOTH, expand=True)
        ttk.Label(body, text='حالة النظام والنسخ الاحتياطية', style='Title.TLabel').pack(anchor=E)
        ttk.Label(body, text='فحص محلي للقاعدة والنسخ الاحتياطية ومساحة القرص؛ لا يحتاج إلى إنترنت.',
                  style='Subtitle.TLabel', wraplength=680, justify='right').pack(anchor=E, pady=(3, 12))
        report = ttk.Frame(body, style='Surface.TFrame', padding=12)
        report.pack(fill=BOTH, expand=True)
        result_text = DisplayStringVar(value='اضغط «إجراء الفحص» لقراءة حالة النظام.')
        ttk.Label(report, textvariable=result_text, justify='right', anchor='ne',
                  wraplength=660).pack(fill=BOTH, expand=True, anchor=E)
        def run_check():
            try:
                data = core.system_health_snapshot()
                integrity_label = 'سليم' if data['integrity'].lower() == 'ok' else data['integrity']
                backup_label = 'سليم وتم التحقق منه' if data['backup_ok'] else ('لا توجد نسخة احتياطية' if not data['latest_backup'] else 'تعذر التحقق')
                free_mb = data['free_bytes'] / (1024 * 1024)
                db_mb = data['database_size'] / (1024 * 1024)
                lines = [
                    f"إصدار البرنامج: {data['app_version']}",
                    f"سلامة قاعدة البيانات: {integrity_label}",
                    f"حجم قاعدة البيانات: {db_mb:.2f} MB",
                    f"المساحة الحرة على القرص: {free_mb:.0f} MB",
                    f"عدد التلاميذ: {data['counts']['students']} | السجلات: {data['counts']['records']} | المستخدمون: {data['counts']['users']}",
                    f"عدد النسخ اليومية: {data['backup_count']}",
                    f"آخر نسخة احتياطية: {data['latest_backup'] or 'غير متوفرة'}",
                    f"حالة آخر نسخة: {backup_label}",
                    f"مجلد البيانات: {data['data_dir']}",
                    f"حالة النسخ الخارجي: {data['external_backup_error'] or 'لا توجد أخطاء مسجلة'}",
                ]
                if data['backup_error']:
                    lines.append(f"تفاصيل فشل النسخة: {data['backup_error']}")
                result_text.set('\n'.join(lines))
            except Exception as exc:
                result_text.set(f"تعذر إكمال الفحص: {exc}")
        ttk.Button(body, text='إجراء الفحص الآن', command=run_check,
                   style='Accent.TButton').pack(anchor=E, pady=(12, 0))
        run_check()

    def show_open_exits(self):
        with db_connect() as conn:
            rows = conn.execute("""SELECT r.id,r.record_no,r.student_name,r.class_name,r.issued_at,r.created_at,
                r.details_json,u.display_name AS supervisor FROM records r LEFT JOIN users u ON u.id=r.user_id
                WHERE r.kind='exit_permit' AND r.status='valid' ORDER BY r.issued_at""").fetchall()
        win = Toplevel(self.root)
        win.title('رخص الخروج التي لم تُسجل عودتها')
        win.geometry('1050x520')
        win.transient(self.root)
        cols = ('record_no','student','class','issued','guardian','supervisor')
        tree = ttk.Treeview(win, columns=cols, show='headings')
        for col,title,width in [('record_no','الرقم المرجعي',145),('student','التلميذ',190),('class','القسم',150),
                                ('issued','توقيت الخروج',160),('guardian','ولي الأمر',170),('supervisor','المشرف',130)]:
            tree.heading(col,text=title); tree.column(col,width=width,anchor=E)
        tree.pack(fill=BOTH,expand=True,padx=12,pady=12)
        for r in rows:
            d=json.loads(r['details_json'] or '{}')
            tree.insert('',END,iid=str(r['id']),values=(r['record_no'],r['student_name'],r['class_name'],r['issued_at'] or r['created_at'],d.get('guardian_name','—'),r['supervisor'] or '—'))
        # Bottom controls are packed before the expanding table (before=tree) so a short window cannot squeeze them out.
        count_label = ttk.Label(win,text=f"عدد التلاميذ الذين لم تُسجل عودتهم: {len(rows)}",font=(UI_FONT_FAMILY,10,'bold'))
        count_label.pack(side='bottom',pady=(0,8),before=tree)
        ttk.Button(win,text='عرض الرخصة المحددة',command=lambda: self.show_record(int(tree.selection()[0])) if tree.selection() else messagebox.showinfo('اختيار', 'حدد رخصة أولًا.', parent=win)).pack(side='bottom',pady=(0,10),before=count_label)

    def open_record_form(self, kind):
        """Open an issue form once: a repeated click/shortcut focuses the open form instead of stacking duplicates."""
        forms = self.__dict__.setdefault('_record_forms', {})
        for key, form in list(forms.items()):
            try:
                if form.win.winfo_exists():
                    form.win.lift()
                    form.win.focus_force()
                    return form
            except Exception:
                pass
            forms.pop(key, None)
        form = RecordForm(self, kind)
        forms[kind] = form
        return form

    def focus_search(self):
        """Ctrl+F: the home page no longer has a quick-search box, so open the searchable operations log."""
        entry = getattr(self, 'quick_search_entry', None)
        if entry is not None:
            entry.focus_set()
            return
        self.open_logs()

    def _schedule_record_filter(self):
        """Filter cached records after a brief pause in typing."""
        if getattr(self, '_record_filter_after_id', None) is not None:
            try:
                self.root.after_cancel(self._record_filter_after_id)
            except Exception:
                pass
        self._record_filter_after_id = self.root.after(220, self._apply_record_filter)

    def _apply_record_filter(self):
        self._record_filter_after_id = None
        if not hasattr(self, 'tree'):
            return
        query = self.quick_search_var.get().strip().casefold() if hasattr(self, 'quick_search_var') else ''
        for item in self.tree.get_children():
            self.tree.delete(item)
        for r in getattr(self, '_records_cache', []):
            values = (r['record_no'], kind_label(r['kind']), r['student_name'], r['class_name'],
                      (r['issued_at'] or r['created_at']), r['supervisor'] or '—', status_label(r['status']))
            if query and query not in ' '.join(str(v or '') for v in values).casefold():
                continue
            tag = 'late' if r['kind'] == 'late' else ('absence' if r['kind'] == 'absence_return' else ('special' if r['kind'] == 'special_entry' else 'exit'))
            tags = ('cancelled',) if r['status'] == 'cancelled' else (tag,)
            self.tree.insert('', END, iid=str(r['id']), values=values, tags=tags)

    def refresh_records(self):
        with db_connect() as conn:
            rows = conn.execute("SELECT r.*,u.display_name AS supervisor FROM records r LEFT JOIN users u ON r.user_id=u.id "
                                "ORDER BY r.id DESC LIMIT 150").fetchall()
        self._records_cache = rows
        self._apply_record_filter()
        self.refresh_dashboard()
        self.refresh_home_activity()

    def selected_id(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def _need_selection(self, msg='حدد سجلًا من الجدول أولًا.'):
        rid = self.selected_id()
        if not rid:
            messagebox.showinfo('اختر سجلًا', msg, parent=self.root)
        return rid

    def show_record(self, record_id: int, offer_print: bool = False):
        row = record_by_id(record_id)
        if not row:
            return
        details = json.loads(row['details_json'] or '{}')
        win = Toplevel(self.root)
        win.title(f"تفاصيل {row['record_no']}")
        win.geometry('640x600')
        win.transient(self.root)
        ttk.Label(win, text=kind_label(row['kind']), style='Title.TLabel').pack(pady=(18, 5))
        body_scroll = ScrollableFrame(
            win, inner_style='TFrame',
            canvas_background=getattr(self.root, '_schoolpass_palette', {}).get('bg', _window_background())
        )
        body_scroll.pack(fill=BOTH, expand=True, padx=25, pady=10)
        body = body_scroll.inner
        creator = get_user(row['user_id']) if row['user_id'] is not None else None
        lines = [f"الرقم المرجعي: {row['record_no']}", f"الحالة: {status_label(row['status'])}", f"اسم التلميذ: {row['student_name']}",
                 f"القسم: {row['class_name']}", f"تاريخ ووقت الإصدار: {row['issued_at'] if row['issued_at'] else row['created_at']}", f"المشرف: {creator['display_name'] if creator else '—'}",
                 f"السبب: {row['reason'] or '—'}", f"عدد مرات الطباعة المسجل: {row['printed_count']}"]
        if row['kind'] == 'absence_return':
            proof_labels = {'guardian': 'حضور ولي الأمر شخصيًا', 'medical_certificate': 'شهادة طبية',
                            'medical_and_guardian': 'شهادة طبية + حضور ولي الأمر شخصيًا', 'other': 'تبرير آخر'}
            lines += [f"بداية الغياب: {details.get('absence_start', '—')}", f"تاريخ العودة: {details.get('return_date', '—')}",
                      f"أيام الغياب (دون احتساب يوم العودة): {details.get('days_count', '—')} يومًا",
                      f"طريقة التبرير: {proof_labels.get(details.get('proof_method'), '—')}"]
            if details.get('proof_method') == 'other':
                lines.append(f"تفاصيل التبرير الآخر: {details.get('other_proof_reason', '—')}")
            if details.get('medical_certificate_confirmed'):
                lines.append(f"الشهادة الطبية: تم الاستلام والتحقق ({details.get('medical_certificate_verified_at', '—')})")
            if details.get('guardian_present'):
                lines += [f"ولي الأمر: {details.get('guardian_name', '—')}", f"صلة القرابة: {details.get('relationship', '—')}",
                          f"رقم الهوية (مقنّع؛ الأصل مشفّر): {core.mask_national_id(details)}",
                          f"وقت تأكيد الحضور: {details.get('guardian_verified_at', '—')}"]
        if row['kind'] == 'special_entry':
            lines += [f"سبب الدخول: {details.get('entry_reason_label', 'حالة خاصة')}"]
            if details.get('entry_reason') == 'class_expulsion':
                lines += [f"الأستاذ الذي قام بالطرد: {details.get('expelling_teacher', '—')}",
                          f"المادة: {details.get('subject', '—')}"]
            if details.get('note'):
                lines.append(f"ملاحظة: {details.get('note')}")
        if row['kind'] == 'exit_return':
            lines.append(f"مرجع تصريح الخروج: {details.get('permit_no', '—')}")
        if row['kind'] == 'exit_permit':
            lines += [f"ولي الأمر: {details.get('guardian_name', '—')}", f"صلة القرابة: {details.get('relationship', '—')}",
                      f"رقم الهوية (مقنّع؛ الأصل مشفّر): {core.mask_national_id(details)}"]
            if row['status'] == 'returned':
                lines.append(f"وقت العودة: {row['returned_at'] or '—'}")
        if row['status'] == 'cancelled':
            who = get_user(row['cancelled_by']) if row['cancelled_by'] is not None else None
            lines += [f"سبب الإلغاء: {row['cancelled_reason'] or '—'}", f"وقت الإلغاء: {row['cancelled_at'] or '—'}",
                      f"نفّذ الإلغاء: {who['display_name'] if who else '—'}"]
        for line in lines:
            ttk.Label(body, text=line, anchor=E, wraplength=560).pack(fill=X, pady=3)
        bar = ttk.Frame(win)
        bar.pack(fill=X, padx=20, pady=15)
        ttk.Button(bar, text='طباعة / إعادة طباعة الرخصة', command=lambda: self._reprint_by_id(record_id, win)).pack(side=RIGHT, padx=4)
        if row['status'] == 'valid':
            if row['kind'] == 'exit_permit':
                ttk.Button(bar, text='تسجيل عودة التلميذ', command=lambda: self._return_exit(record_id, win)).pack(side=RIGHT, padx=4)
            ttk.Button(bar, text='إلغاء السجل', command=lambda: self._cancel_record(record_id, win)).pack(side=RIGHT, padx=4)
        if row['kind'] in ('exit_permit', 'absence_return') and self.current_user['role'] == 'admin' and json.loads(row['details_json'] or '{}').get('national_id_enc'):
            ttk.Button(bar, text='إظهار رقم الهوية (للمدير)', command=lambda: self._reveal_nid(record_id, win)).pack(side=RIGHT, padx=4)
        ttk.Button(bar, text='إغلاق', command=win.destroy).pack(side=RIGHT, padx=4)
        if offer_print:
            win.after(500, lambda: self._ask_initial_print(record_id, win))

    def _reveal_nid(self, record_id, parent):
        try:
            value = core.reveal_national_id(record_id, self.current_user['id'])
        except USER_ERRORS as exc:
            show_error(parent, 'تعذر إظهار الرقم', exc)
            return
        messagebox.showinfo('رقم الهوية الكامل', f'{value}\n\n(سُجّل هذا الاطلاع في سجل التدقيق)', parent=parent)

    def _ask_initial_print(self, record_id, win):
        if not win.winfo_exists():
            return
        if messagebox.askyesno('طباعة الرخصة', 'تم حفظ السجل. هل تريد إنشاء ملف الرخصة الآن؟\nعند فتح نافذة الطباعة اختر الطابعة وورق A6 والحجم الفعلي 100%. رخصة الدخول بتنسيق A6.', parent=win):
            self._reprint_by_id(record_id, win)

    def _reprint_by_id(self, record_id, parent):
        """Create a reprint of the SAME numbered permit, then offer preview/printer selection."""
        try:
            paths = core.print_record(record_id, self.current_user['id'], launch=False)
        except USER_ERRORS + (ImportError,) as exc:
            show_error(parent, 'تعذرت الطباعة', exc)
            return
        self.refresh_records()
        self._show_print_options(paths[0], parent, title='معاينة وطباعة الرخصة')

    def _show_print_options(self, pdf_path: Path, parent, title='معاينة وطباعة'):
        win = Toplevel(parent)
        win.title(title)
        win.geometry('560x300')
        win.minsize(460, 250)
        win.transient(parent)
        ttk.Label(win, text=title, style='Title.TLabel').pack(pady=(18, 6))
        ttk.Label(win, text=f'الملف: {pdf_path.name}', wraplength=500).pack(pady=4)
        printers, default_printer = _windows_printer_list()
        ttk.Label(win, text='اختر الطابعة (أو افتح المعاينة واخترها من عارض PDF):').pack(anchor=E, padx=25, pady=(10, 3))
        printer_var = StringVar(value=default_printer or (printers[0] if printers else 'اختيار الطابعة من عارض PDF'))
        values = printers or ['اختيار الطابعة من عارض PDF']
        combo = ttk.Combobox(win, textvariable=printer_var, values=values, state='readonly', justify='right')
        combo.pack(fill=X, padx=25, pady=4)
        note = 'سيبقى رقم الرخصة الأصلي كما هو، وستُسجّل إعادة الطباعة في سجل التدقيق.'
        ttk.Label(win, text=note, wraplength=500, foreground='#526579').pack(pady=7)
        def preview():
            if core.open_pdf(pdf_path):
                self.status_text.set(self.base_status + f' | المعاينة جاهزة: {pdf_path.name}')
            else:
                messagebox.showwarning('المعاينة', f'تعذر فتح الملف تلقائيًا. افتحه يدويًا من:\n{pdf_path}', parent=win)
        def send_to_printer():
            selected = printer_var.get()
            if not printers or selected not in printers:
                preview()
                messagebox.showinfo('اختيار الطابعة', 'اختر الطابعة من نافذة عارض PDF ثم تحقق من حجم الورق والاتجاه قبل الطباعة.', parent=win)
                return
            try:
                _shell_print_to(pdf_path, selected)
                messagebox.showinfo('تم إرسال أمر الطباعة', f'أُرسل الملف إلى الطابعة:\n{selected}\n\nقد تظهر نافذة عارض PDF حسب البرنامج الافتراضي. تحقق من المقاس والاتجاه قبل تأكيد الطباعة.', parent=win)
            except Exception as exc:
                preview()
                messagebox.showwarning('تعذر الإرسال المباشر', f'لم يقبل عارض PDF أمر الطباعة المباشر. فُتحت المعاينة لتختار الطابعة يدويًا.\n\nالتفاصيل: {exc}', parent=win)
        bar=ttk.Frame(win);bar.pack(fill=X,padx=20,pady=(8,15))
        ttk.Button(bar,text='فتح المعاينة',command=preview,style='Accent.TButton').pack(side=RIGHT,padx=4)
        ttk.Button(bar,text='إرسال إلى الطابعة المختارة',command=send_to_printer).pack(side=RIGHT,padx=4)
        ttk.Button(bar,text='إغلاق',command=win.destroy).pack(side=LEFT,padx=4)

    def _cancel_record(self, record_id, parent=None):
        reason = ask_text(self.root, 'إلغاء السجل', 'أدخل سبب الإلغاء (إلزامي):')
        if reason is None:
            return
        try:
            core.cancel_record(record_id, self.current_user['id'], reason)
        except USER_ERRORS as exc:
            show_error(parent or self.root, 'لا يمكن الإلغاء', exc)
            return
        self.refresh_records()
        if parent is not None and parent.winfo_exists():
            parent.destroy()
        messagebox.showinfo('تم الإلغاء', 'تم إلغاء السجل مع الاحتفاظ به وبأثر التدقيق.', parent=self.root)

    def _return_exit(self, record_id, parent=None):
        try:
            slip = core.return_from_exit(record_id, self.current_user['id'])
        except USER_ERRORS as exc:
            show_error(parent or self.root, 'لا يمكن تسجيل العودة', exc)
            return
        self.refresh_records()
        if parent is not None and parent.winfo_exists():
            parent.destroy()
        self.show_record(slip['id'], offer_print=True)

    def manage_students(self):
        if self.current_user['role'] != 'admin':
            messagebox.showwarning('صلاحيات محدودة', 'إدارة قائمة التلاميذ واستيرادها متاحة لمدير النظام فقط.', parent=self.root)
            return
        win = Toplevel(self.root)
        win.title('إدارة التلاميذ')
        win.geometry('930x600')
        win.transient(self.root)
        ttk.Label(win, text='قائمة التلاميذ', style='Title.TLabel').pack(pady=(16, 4))
        ttk.Label(win, text='يستورد التطبيق ملف Excel/CSV أو ملف HTML المُصدّر من Excel؛ السجلات السابقة لا تُحذف عند تحديث القائمة.', wraplength=800).pack(pady=5)
        top = ttk.Frame(win)
        top.pack(fill=X, padx=18, pady=10)
        ttk.Button(top, text='استيراد / تحديث القائمة', command=lambda: self._import_students(win, refresh), style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(top, text='تصدير القائمة إلى CSV', command=self.export_students).pack(side=RIGHT, padx=4)
        q = StringVar()
        ttk.Label(top, text='بحث:').pack(side=RIGHT, padx=(18, 4))
        ent = ttk.Entry(top, textvariable=q, justify='right')
        ent.pack(side=RIGHT, fill=X, expand=True)
        cols = ('student_key', 'name', 'class_name', 'gender', 'active')
        tree = ttk.Treeview(win, columns=cols, show='headings')
        sort_state = {'column': None, 'reverse': False}
        def sort_students(column):
            items = [(tree.set(item, column), item) for item in tree.get_children('')]
            reverse = sort_state['reverse'] if sort_state['column'] == column else False
            items.sort(key=lambda pair: str(pair[0]).casefold(), reverse=reverse)
            for index, (_value, item) in enumerate(items): tree.move(item, '', index)
            sort_state.update(column=column, reverse=not reverse)
        for col, title, width in [('student_key', 'رقم التعريف', 160), ('name', 'اسم التلميذ', 250), ('class_name', 'القسم', 300), ('gender', 'الجنس', 90), ('active', 'الحالة', 80)]:
            tree.heading(col, text=title, command=lambda c=col: sort_students(c))
            tree.column(col, width=width, anchor=E)
        table_wrap = ttk.Frame(win)
        table_wrap.pack(fill=BOTH, expand=True, padx=18, pady=(0, 6))
        table_scroll = ttk.Scrollbar(table_wrap, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=table_scroll.set)
        table_scroll.pack(side=RIGHT, fill=Y)
        tree.pack(side=LEFT, fill=BOTH, expand=True)
        bottom = ttk.Frame(win)
        bottom.pack(fill=X, padx=18, pady=(0, 12))

        def profile():
            if not tree.selection():
                messagebox.showinfo('اختر تلميذًا', 'حدد تلميذًا من الجدول أولًا.', parent=win)
                return
            self.show_student_profile(int(tree.selection()[0]))
        ttk.Button(bottom, text='ملف التلميذ الشامل', command=profile).pack(side=RIGHT, padx=4)
        def edit_selected():
            if not tree.selection():
                messagebox.showinfo('اختر تلميذًا', 'حدد تلميذًا لتعديل بياناته.', parent=win)
                return
            self.edit_student(int(tree.selection()[0]), refresh)
        ttk.Button(bottom, text='تعديل بيانات التلميذ', command=edit_selected, style='Accent.TButton').pack(side=RIGHT, padx=4)

        def refresh(*_):
            for it in tree.get_children():
                tree.delete(it)
            term = f'%{q.get().strip()}%'
            with db_connect() as conn:
                rows = conn.execute("SELECT * FROM students WHERE student_key LIKE ? OR last_name LIKE ? OR first_name LIKE ? OR class_name LIKE ? "
                                    "ORDER BY last_name,first_name LIMIT 1000", (term,) * 4).fetchall()
            for s in rows:
                tree.insert('', END, iid=str(s['id']), values=(s['student_key'], student_name(s), s['class_name'], s['gender'], 'نشط' if s['active'] else 'غير نشط'))
        tree.bind('<Double-1>', lambda _e: profile())
        student_search_state = {'after': None}
        def schedule_student_refresh(*_):
            if student_search_state['after'] is not None:
                try: win.after_cancel(student_search_state['after'])
                except Exception: pass
            student_search_state['after'] = win.after(220, refresh)
        q.trace_add('write', schedule_student_refresh)
        ent.bind('<Return>', lambda _e: refresh())
        refresh()

    def _import_students(self, parent, after):
        default_dir = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
        path = filedialog.askopenfilename(parent=parent, title='اختر قائمة التلاميذ', initialdir=str(default_dir),
                                          filetypes=[('قوائم التلاميذ', '*.xlsx *.xls *.csv *.html *.htm'), ('كل الملفات', '*.*')])
        if not path:
            return
        full = messagebox.askyesno('نوع القائمة', 'هل هذه القائمة الكاملة لجميع التلاميذ الحاليين؟\n\n'
                                   'نعم: التلاميذ غير الموجودين فيها يصبحون «غير نشطين» (لا يُحذفون وتبقى سجلاتهم).\n'
                                   'لا: تُضاف/تُحدَّث الأسماء فقط دون إيقاف أحد (مثلًا قائمة قسم واحد).', parent=parent)
        try:
            rep = core.import_students(path, self.current_user['id'], deactivate_missing=full)
        except USER_ERRORS as exc:
            show_error(parent, 'تعذر استيراد الملف', exc)
            return
        msg = f'أضيف {rep.inserted} تلميذًا جديدًا.\nحُدّثت بيانات {rep.updated} تلميذًا.\n'
        if full:
            msg += f'أُوقف {rep.deactivated} تلميذًا غير موجود في القائمة.\n'
        if rep.renamed:
            msg += f'تنبيه: تغيّر اسم {rep.renamed} تلميذًا مع بقاء رقم التعريف؛ راجع سجل التدقيق.\n'
        if rep.skipped_no_id:
            msg += f'تنبيه: تُجوهل {rep.skipped_no_id} صفًا بلا رقم تعريف.\n'
        if rep.duplicate_rows:
            msg += f'تنبيه: تُجوهل {rep.duplicate_rows} صفًا مكررًا متطابقًا.\n'
        messagebox.showinfo('اكتمل الاستيراد', msg + 'لم تُحذف سجلات الوصول والتصاريح القديمة.', parent=parent)
        after()
        self.refresh_dashboard()

    def export_students(self):
        path = filedialog.asksaveasfilename(parent=self.root, title='تصدير قائمة التلاميذ', defaultextension='.xlsx', filetypes=[('Excel Workbook', '*.xlsx'), ('CSV UTF-8', '*.csv')])
        if not path:
            return
        try:
            n = core.export_students_csv(path, self.current_user['id'])
            messagebox.showinfo('تم التصدير', f'حُفظت القائمة ({n} تلميذًا).', parent=self.root)
        except USER_ERRORS as exc:
            show_error(self.root, 'خطأ في التصدير', exc)

    def edit_student(self, student_id: int, on_saved=None):
        if self.current_user['role'] != 'admin':
            messagebox.showwarning('صلاحيات محدودة', 'تعديل بيانات التلاميذ متاح لمدير النظام فقط.', parent=self.root)
            return
        with db_connect() as conn:
            student = conn.execute('SELECT * FROM students WHERE id=?', (int(student_id),)).fetchone()
        if not student:
            messagebox.showwarning('التلميذ غير موجود', 'تعذر العثور على بيانات التلميذ.', parent=self.root)
            return
        win=Toplevel(self.root); win.title('تعديل بيانات التلميذ'); win.geometry('620x560'); win.minsize(500,470); win.transient(self.root)
        ttk.Label(win,text='تعديل بيانات التلميذ',style='Title.TLabel').pack(pady=(16,5))
        ttk.Label(win,text=f"رقم التعريف الثابت: {student['student_key']} (لا يمكن تغييره من هنا)").pack(pady=(0,10))
        form=ttk.Frame(win);form.pack(fill=BOTH,expand=True,padx=28,pady=8)
        fields=[('last_name','اللقب'),('first_name','الاسم'),('class_name','القسم'),('gender','الجنس'),('year','السنة'),('branch','الشعبة'),('section','رمز القسم')]
        variables={}
        for key,label in fields:
            row=ttk.Frame(form);row.pack(fill=X,pady=6)
            ttk.Label(row,text=label,width=20,anchor=E).pack(side=RIGHT,padx=5)
            variables[key]=StringVar(value=str(student[key] or ''))
            ttk.Entry(row,textvariable=variables[key],justify='right').pack(side=RIGHT,fill=X,expand=True)
        def save():
            try:
                core.update_student_as(self.current_user['id'],student_id,{k:v.get() for k,v in variables.items()})
            except USER_ERRORS as exc:
                show_error(win,'تعذر حفظ التعديل',exc);return
            win.destroy()
            if on_saved:on_saved()
            self.refresh_dashboard()
            messagebox.showinfo('تم التعديل','حُدثت بيانات التلميذ مع تسجيل التعديل في سجل التدقيق. بقي رقم التعريف وسجلات الرخص كما هي.',parent=self.root)
        bar=ttk.Frame(win);bar.pack(fill=X,padx=22,pady=14)
        ttk.Button(bar,text='حفظ التعديلات',command=save,style='Accent.TButton').pack(side=RIGHT,padx=4)
        ttk.Button(bar,text='إلغاء',command=win.destroy).pack(side=RIGHT,padx=4)

    def manage_guardian_contacts(self, student_key: str):
        """Manage the verified contact details linked to the selected pupil."""
        win = Toplevel(self.root)
        configure_window(win, 'إدارة بيانات أولياء الأمور', '900x610')
        win.transient(self.root)
        add_dialog_header(win, 'بيانات أولياء الأمور',
                          f'التلميذ: {student_key} — تُحفظ البيانات محليًا وتُسجل كل التعديلات في سجل العمليات')
        body = ttk.Frame(win, style='DialogBody.TFrame')
        body.pack(fill=BOTH, expand=True, padx=16, pady=12)
        cols = ('name','relationship','phone','email','notes')
        tree = ttk.Treeview(body, columns=cols, show='headings', height=9)
        for col,title,width in [('name','اسم الولي',180),('relationship','صلة القرابة',110),
                                ('phone','رقم الهاتف',140),('email','البريد الإلكتروني',180),('notes','ملاحظات',190)]:
            tree.heading(col,text=title); tree.column(col,width=width,anchor=E)
        tree.pack(fill=BOTH,expand=True,pady=(0,10))
        form = ttk.LabelFrame(body,text='إضافة / تعديل بيانات ولي',padding=10)
        form.pack(fill=X)
        fields = [('name','الاسم الكامل'),('relationship','صلة القرابة'),('phone','رقم الهاتف'),
                  ('email','البريد الإلكتروني'),('notes','ملاحظات')]
        variables = {key:StringVar() for key,_ in fields}
        for index,(key,label) in enumerate(fields):
            row = ttk.Frame(form); row.grid(row=index//2,column=index%2,sticky='ew',padx=6,pady=4)
            ttk.Label(row,text=label,width=17,anchor=E).pack(side=RIGHT)
            ttk.Entry(row,textvariable=variables[key],justify='right').pack(side=RIGHT,fill=X,expand=True)
        form.columnconfigure(0,weight=1); form.columnconfigure(1,weight=1)
        selected_id = {'value':None}
        def clear():
            selected_id['value']=None
            for value in variables.values(): value.set('')
            tree.selection_remove(tree.selection())
        def refresh():
            tree.delete(*tree.get_children())
            try:
                rows=core.list_guardian_contacts(student_key,self.current_user['id'])
            except USER_ERRORS as exc:
                show_error(win,'تعذر تحميل البيانات',exc);return
            for row in rows:
                tree.insert('',END,iid=str(row['id']),values=(row['guardian_name'],row['relationship'],
                    row['phone'],row['email'] or '—',row['notes'] or '—'))
        def load_selected(_event=None):
            chosen=tree.selection()
            if not chosen:return
            selected_id['value']=int(chosen[0])
            values=tree.item(chosen[0],'values')
            for key,value in zip(('name','relationship','phone','email','notes'),values):
                variables[key].set('' if value=='—' else value)
        def save():
            try:
                core.save_guardian_contact(student_key,self.current_user['id'],
                    variables['name'].get(),variables['relationship'].get(),variables['phone'].get(),
                    variables['email'].get(),variables['notes'].get(),selected_id['value'])
            except USER_ERRORS as exc:
                show_error(win,'تعذر حفظ بيانات ولي الأمر',exc);return
            clear();refresh()
            messagebox.showinfo('تم الحفظ','حُفظت بيانات ولي الأمر وسُجلت العملية.',parent=win)
        def deactivate():
            chosen=tree.selection()
            if not chosen:
                messagebox.showinfo('اختيار','حدد ولي الأمر أولًا.',parent=win);return
            if not messagebox.askyesno('تأكيد الإيقاف','سيتم إخفاء جهة الاتصال من القائمة مع الاحتفاظ بسجلها. متابعة؟',parent=win):
                return
            try: core.deactivate_guardian_contact(int(chosen[0]),self.current_user['id'])
            except USER_ERRORS as exc:
                show_error(win,'تعذر إيقاف البيانات',exc);return
            clear();refresh()
        tree.bind('<<TreeviewSelect>>',load_selected)
        actions=ttk.Frame(body);actions.pack(fill=X,pady=(10,0))
        ttk.Button(actions,text='حفظ البيانات',command=save,style='Accent.TButton').pack(side=RIGHT,padx=4)
        ttk.Button(actions,text='جهة اتصال جديدة',command=clear).pack(side=RIGHT,padx=4)
        ttk.Button(actions,text='إيقاف جهة الاتصال المحددة',command=deactivate).pack(side=RIGHT,padx=4)
        def open_contact_log():
            chosen = tree.selection()
            if not chosen:
                messagebox.showinfo('اختيار','حدد ولي الأمر أولًا لعرض سجل التواصل.',parent=win)
                return
            self.manage_guardian_contact_log(int(chosen[0]), student_key)
        ttk.Button(actions,text='سجل التواصل',command=open_contact_log).pack(side=RIGHT,padx=4)
        ttk.Button(actions,text='إغلاق',command=win.destroy).pack(side=LEFT,padx=4)
        refresh()

    def manage_guardian_contact_log(self, contact_id: int, student_key: str):
        """Display and append the permanent communication history for one guardian."""
        win = Toplevel(self.root)
        configure_window(win, 'سجل التواصل مع ولي الأمر', '900x560')
        win.transient(self.root)
        add_dialog_header(win, 'سجل التواصل',
                          f'التلميذ: {student_key} — السجل محفوظ محليًا ولا يمكن حذف قيوده بعد تسجيلها')
        body = ttk.Frame(win, style='DialogBody.TFrame')
        body.pack(fill=BOTH, expand=True, padx=16, pady=12)
        columns = ('date', 'channel', 'summary', 'author')
        tree = ttk.Treeview(body, columns=columns, show='headings', height=12)
        for col, title, width in [('date','تاريخ التواصل',155),('channel','الطريقة',130),
                                  ('summary','ملخص التواصل',420),('author','سجلها',130)]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=E)
        tree.pack(fill=BOTH, expand=True, pady=(0, 10))
        form = ttk.LabelFrame(body, text='إضافة تواصل جديد', padding=10)
        form.pack(fill=X)
        channel = StringVar(value='مكالمة هاتفية')
        summary = StringVar()
        ttk.Label(form, text='طريقة التواصل').pack(side=RIGHT, padx=5)
        ttk.Combobox(form, textvariable=channel,
                     values=('مكالمة هاتفية','لقاء مباشر','رسالة','أخرى'),
                     state='readonly', width=18).pack(side=RIGHT, padx=5)
        ttk.Label(form, text='ملخص التواصل').pack(side=RIGHT, padx=5)
        ttk.Entry(form, textvariable=summary, justify='right').pack(side=RIGHT, fill=X, expand=True, padx=5)
        def refresh():
            tree.delete(*tree.get_children())
            try:
                rows = core.list_guardian_contact_logs(contact_id, self.current_user['id'])
            except USER_ERRORS as exc:
                show_error(win, 'تعذر تحميل سجل التواصل', exc)
                return
            for item in rows:
                tree.insert('', END, iid=str(item['id']), values=(
                    item['happened_at'], item['channel'], item['summary'], item.get('author') or '—'))
        def save():
            try:
                core.add_guardian_contact_log(contact_id, self.current_user['id'],
                                              channel.get(), summary.get())
            except USER_ERRORS as exc:
                show_error(win, 'تعذر حفظ سجل التواصل', exc)
                return
            summary.set('')
            refresh()
            messagebox.showinfo('تم الحفظ', 'أُضيفت واقعة التواصل إلى السجل.', parent=win)
        actions = ttk.Frame(body)
        actions.pack(fill=X, pady=(10, 0))
        ttk.Button(actions, text='حفظ التواصل', command=save, style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(actions, text='إغلاق', command=win.destroy).pack(side=LEFT, padx=4)
        refresh()

    def show_student_profile(self, student_id: int):
        with db_connect() as conn:
            student = conn.execute('SELECT * FROM students WHERE id=?', (student_id,)).fetchone()
            if not student:
                return
            records = conn.execute("SELECT r.*,u.display_name AS supervisor FROM records r LEFT JOIN users u ON u.id=r.user_id WHERE r.student_key=? ORDER BY r.id DESC",
                                   (student['student_key'],)).fetchall()
        total_absence_days = 0
        late_count = 0
        return_after_absence = 0
        exit_count = 0
        open_exit_count = 0
        special_entry_count = 0
        for r in records:
            if r['status'] == 'cancelled':
                continue
            if r['kind'] == 'late': late_count += 1
            elif r['kind'] == 'absence_return':
                return_after_absence += 1
                try: total_absence_days += int(json.loads(r['details_json'] or '{}').get('days_count', 0) or 0)
                except (ValueError, TypeError): pass
            elif r['kind'] == 'special_entry':
                special_entry_count += 1
            elif r['kind'] == 'exit_permit':
                exit_count += 1
                if r['status'] == 'valid': open_exit_count += 1
        win = Toplevel(self.root)
        win.title('الملف الشامل للتلميذ')
        win.geometry('1120x700')
        win.minsize(850, 550)
        win.transient(self.root)
        ttk.Label(win, text=student_name(student), style='Title.TLabel').pack(pady=(14, 3))
        ttk.Label(win, text=f"رقم التعريف: {student['student_key']}   |   القسم: {student['class_name']}   |   الحالة: {'نشط' if student['active'] else 'غير نشط'}").pack(pady=(0, 8))
        cards = ttk.Frame(win); cards.pack(fill=X, padx=12, pady=6)
        metrics = [('عدد العمليات', len(records)), ('مرات التأخر', late_count), ('العودة بعد الغياب', return_after_absence),
                   ('دخول خاص (طرد / إدارة)', special_entry_count), ('أيام الغياب المدخلة', total_absence_days),
                   ('تصاريح الخروج', exit_count), ('خروج دون عودة', open_exit_count)]
        for title, val in metrics:
            box = ttk.Frame(cards, style='Surface.TFrame', padding=(8, 7)); box.pack(side=RIGHT, fill=X, expand=True, padx=3)
            ttk.Label(box, text=title, style='CardTitle.TLabel').pack(anchor=E)
            ttk.Label(box, text=str(val), style='CardValue.TLabel').pack(anchor=E)
        ttk.Label(win, text='السجل الزمني الكامل لرخص الدخول والخروج والإلغاءات وإثباتات العودة', style='Section.TLabel').pack(anchor=E, padx=16, pady=(8, 4))
        cols = ('record_no', 'kind', 'created_at', 'reason', 'status', 'supervisor')
        tree = ttk.Treeview(win, columns=cols, show='headings')
        heads = [('record_no','رقم الرخصة',135),('kind','نوع العملية',195),('created_at','التاريخ والوقت',155),('reason','السبب / الملاحظة',260),('status','الحالة',85),('supervisor','المشرف',130)]
        for col,title,width in heads:
            tree.heading(col,text=title); tree.column(col,width=width,anchor=E)
        dark_profile = core.setting('theme', 'light') == 'dark'
        tree.tag_configure('late', background='#453A25' if dark_profile else '#FFF8E8')
        tree.tag_configure('absence', background='#253C4B' if dark_profile else '#EEF7FF')
        tree.tag_configure('exit', background='#263F34' if dark_profile else '#F0F7F2')
        tree.tag_configure('special', background='#4A302B' if dark_profile else '#FFF1EC')
        tree.tag_configure('cancelled', foreground='#FF9C9C' if dark_profile else '#A12D2D')
        history_wrap = ttk.Frame(win)
        history_wrap.pack(fill=BOTH, expand=True, padx=12, pady=6)
        history_y = ttk.Scrollbar(history_wrap, orient='vertical', command=tree.yview)
        history_x = ttk.Scrollbar(history_wrap, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=history_y.set, xscrollcommand=history_x.set)
        history_x.pack(side='bottom', fill=X)
        history_y.pack(side=RIGHT, fill=Y)
        tree.pack(side=LEFT, fill=BOTH, expand=True)
        for r in records:
            typetag = 'late' if r['kind']=='late' else ('absence' if r['kind']=='absence_return' else ('special' if r['kind']=='special_entry' else 'exit'))
            tags = ('cancelled',) if r['status']=='cancelled' else (typetag,)
            tree.insert('', END, iid=str(r['id']), values=(r['record_no'], kind_label(r['kind']), r['issued_at'] or r['created_at'], r['reason'] or '—', status_label(r['status']), r['supervisor'] or '—'), tags=tags)
        tree.bind('<Double-1>', lambda _e: self.show_record(int(tree.selection()[0])) if tree.selection() else None)
        profile_note = ttk.Label(win, text='مدة الغياب التراكمية محسوبة من فترات العودة بعد الغياب التي أدخلها المشرف يدويًا، وليست سجل غياب يوميًا تلقائيًا.', wraplength=1000)
        profile_note.pack(side='bottom', pady=(4, 9), before=history_wrap)   # bottom bars precede the expanding table
        bar = ttk.Frame(win); bar.pack(side='bottom', fill=X, padx=12, pady=(0, 12), before=profile_note)
        ttk.Button(bar, text='إدارة أولياء الأمور', command=lambda: self.manage_guardian_contacts(student['student_key'])).pack(side=RIGHT, padx=4)
        ttk.Button(bar, text='عرض تفاصيل العملية المحددة', command=lambda: self.show_record(int(tree.selection()[0])) if tree.selection() else messagebox.showinfo('اختيار', 'حدد عملية أولًا.', parent=win), style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(bar, text='إغلاق', command=win.destroy).pack(side=RIGHT, padx=4)

    # ------------------------------------------------------------ logs / stats
    def report_center(self):
        """Central catalogue of practical, print-ready Arabic report templates."""
        win = Toplevel(self.root)
        configure_window(win, 'مركز التقارير والقوالب', '900x590')
        win.transient(self.root)
        add_dialog_header(win, 'مركز التقارير والقوالب',
                          'اختر النموذج المناسب؛ التقارير تحمل ترويسة المؤسسة وترقيم الصفحات وتُفتح للمعاينة قبل الطباعة')
        body = ttk.Frame(win, style='DialogBody.TFrame')
        body.pack(fill=BOTH, expand=True, padx=18, pady=16)
        cards = [
            ('كشف سجل العمليات المصفّى', 'تقرير A4 أفقي لنتائج البحث مع الأرقام المرجعية والتواريخ والحالات',
             self.open_logs, 'فتح السجل والتصفية'),
            ('التقرير الشهري', 'ملخص شهري مع توزيع العمليات حسب القسم والمشرف وسجل مفصل متعدد الصفحات',
             self.monthly_report, 'إنشاء التقرير الشهري'),
            ('كشف حالات الخروج المفتوحة', 'قائمة مستقلة بالتلاميذ الذين لم تُسجل عودتهم بعد',
             self.create_open_exits_report, 'إنشاء كشف الخروج المفتوح'),
            ('لوحة الإحصاءات', 'مؤشرات يومية وأسبوعية وشهرية ورسوم بيانية',
             self.show_stats, 'عرض الإحصاءات'),
        ]
        if self.current_user['role'] == 'admin':
            cards.append(('التقرير اليومي التفصيلي', 'نموذج إداري A4 يتضمن تفاصيل الرخص الصادرة في اليوم',
                          self.daily_summary, 'إنشاء التقرير اليومي'))
        for index, (title, description, action, button_text) in enumerate(cards):
            card = ttk.Frame(body, style='DialogCard.TFrame')
            card.grid(row=index // 2, column=1 - (index % 2), sticky='nsew', padx=7, pady=7)
            ttk.Label(card, text=title, style='DialogPrompt.TLabel').pack(anchor=E, pady=(2, 7))
            ttk.Label(card, text=description, style='DialogHint.TLabel',
                      wraplength=330, justify='right').pack(anchor=E, fill=X, pady=(0, 12))
            ttk.Button(card, text=button_text, command=action,
                       style='Accent.TButton').pack(anchor=E)
        body.grid_columnconfigure(0, weight=1, uniform='reports')
        body.grid_columnconfigure(1, weight=1, uniform='reports')
        body.grid_rowconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)
        footer = ttk.Frame(win)
        footer.pack(fill=X, padx=18, pady=(0, 14))
        ttk.Label(footer, text='الخطوط واضحة وعريضة، ومقاسات الصفحات A4/A6 محفوظة بحسب نوع النموذج.',
                  style='Hint.TLabel').pack(side=RIGHT)
        ttk.Button(footer, text='إغلاق', command=win.destroy).pack(side=LEFT)

    def create_open_exits_report(self):
        path = filedialog.asksaveasfilename(
            parent=self.root, title='حفظ كشف حالات الخروج المفتوحة',
            initialfile=f"كشف_الخروج_المفتوح_{date_today()}.pdf",
            defaultextension='.pdf', filetypes=[('تقرير PDF', '*.pdf')])
        if not path:
            return
        try:
            out = core.create_open_exits_report_pdf(path, self.current_user['id'])
        except USER_ERRORS + (ImportError,) as exc:
            show_error(self.root, 'تعذر إنشاء كشف الخروج المفتوح', exc)
            return
        core.open_pdf(out)
        messagebox.showinfo('اكتمل التقرير', f'تم إنشاء التقرير وفتحه للمعاينة:\n{out}', parent=self.root)

    def open_logs(self, initial_query=''):
        win = Toplevel(self.root)
        win.title('سجل العمليات — البحث والتصفية والتقارير')
        win.geometry('1300x760')
        win.minsize(920, 580)
        win.transient(self.root)
        search_frame = ttk.Frame(win); search_frame.pack(fill=X, padx=14, pady=(12, 5))
        q = StringVar(value=str(initial_query or ''))
        ttk.Label(search_frame, text='بحث بالرقم أو اسم التلميذ أو رقم التعريف أو السبب أو المشرف:').pack(side=RIGHT, padx=5)
        ent = ttk.Entry(search_frame, textvariable=q, justify='right'); ent.pack(side=RIGHT, fill=X, expand=True)
        filters = ttk.Frame(win); filters.pack(fill=X, padx=14, pady=(0, 8))
        date_from, date_to = StringVar(), StringVar()
        kinds = {'late': 'رخصة الدخول — تأخر', 'absence_return': 'رخصة الدخول — عودة بعد الغياب',
                 'special_entry': 'رخصة الدخول — حالة خاصة', 'exit_permit': 'رخصة خروج استثنائي',
                 'exit_return': 'إثبات عودة من خروج استثنائي'}
        kind = ComboStringVar(['الكل'] + list(kinds.values()), value='الكل')
        status = ComboStringVar(['الكل', 'ساري', 'ملغى', 'تمت العودة'], value='الكل')
        ttk.Label(filters, text='النوع:').pack(side=RIGHT, padx=(6, 2))
        ttk.Combobox(filters, textvariable=kind, values=['الكل'] + list(kinds.values()), state='readonly', width=22, justify='right').pack(side=RIGHT, padx=3)
        ttk.Label(filters, text='الحالة:').pack(side=RIGHT, padx=(6, 2))
        ttk.Combobox(filters, textvariable=status, values=['الكل', 'ساري', 'ملغى', 'تمت العودة'], state='readonly', width=10, justify='right').pack(side=RIGHT, padx=3)
        with db_connect() as conn:
            user_rows = conn.execute('SELECT id,username,display_name FROM users ORDER BY display_name').fetchall()
            class_rows = conn.execute("SELECT class_name FROM (SELECT DISTINCT class_name FROM students UNION SELECT DISTINCT class_name FROM records) WHERE TRIM(class_name)<>'' ORDER BY class_name").fetchall()
        supervisor_map = {'الكل': None}
        for u in user_rows: supervisor_map[f"{u['display_name']} ({u['username']})"] = int(u['id'])
        supervisor = ComboStringVar(list(supervisor_map), value='الكل')
        ttk.Label(filters, text='المشرف:').pack(side=RIGHT, padx=(6, 2))
        ttk.Combobox(filters, textvariable=supervisor, values=list(supervisor_map), state='readonly', width=18, justify='right').pack(side=RIGHT, padx=3)
        class_values = ['الكل'] + [r['class_name'] for r in class_rows]
        class_filter = ComboStringVar(class_values, value='الكل')
        ttk.Label(filters, text='القسم:').pack(side=RIGHT, padx=(6, 2))
        ttk.Combobox(filters, textvariable=class_filter, values=class_values, state='readonly', width=16, justify='right').pack(side=RIGHT, padx=3)
        row2 = ttk.Frame(win); row2.pack(fill=X, padx=14, pady=(0, 7))
        ttk.Label(row2, text='من:').pack(side=RIGHT, padx=(5, 2)); ttk.Entry(row2, textvariable=date_from, width=12, justify='center').pack(side=RIGHT, padx=3)
        ttk.Label(row2, text='إلى:').pack(side=RIGHT, padx=(5, 2)); ttk.Entry(row2, textvariable=date_to, width=12, justify='center').pack(side=RIGHT, padx=3)
        ttk.Button(row2, text='تطبيق الفلاتر', command=lambda: apply_filters(), style='Accent.TButton').pack(side=RIGHT, padx=8)
        ttk.Button(row2, text='مسح الفلاتر', command=lambda: clear_filters()).pack(side=RIGHT, padx=3)
        result_count = DisplayStringVar(value='')
        ttk.Label(row2, textvariable=result_count).pack(side=LEFT, padx=8)
        cols = ('record_no', 'kind', 'student_name', 'class_name', 'created_at', 'supervisor', 'status', 'printed_count')
        tree = ttk.Treeview(win, columns=cols, show='headings')
        headings = [('record_no', 'الرقم المرجعي', 135), ('kind', 'نوع الرخصة', 185), ('student_name', 'التلميذ', 190), ('class_name', 'القسم', 145),
                    ('created_at', 'التاريخ والوقت', 145), ('supervisor', 'المشرف', 115), ('status', 'الحالة', 85), ('printed_count', 'الطباعة', 65)]
        for col,title,width in headings:
            tree.heading(col,text=title,command=lambda c=col: sort_tree(c)); tree.column(col,width=width,anchor=E,stretch=True)
        tree.tag_configure('late', background='#FFF8E8'); tree.tag_configure('absence', background='#EEF7FF')
        tree.tag_configure('exit', background='#F0F7F2'); tree.tag_configure('special', background='#FFF1EC'); tree.tag_configure('cancelled', foreground='#A12D2D')
        yscroll=ttk.Scrollbar(win,orient='vertical',command=tree.yview)
        xscroll=ttk.Scrollbar(win,orient='horizontal',command=tree.xview)
        tree.configure(yscrollcommand=yscroll.set,xscrollcommand=xscroll.set)
        # Pack order matters: bottom bars first, then the right scrollbar, then the expanding tree.
        # Otherwise the later action bar is squeezed into the thin strip between tree and scrollbar.
        xscroll.pack(side='bottom',fill=X,padx=14,pady=(0,4))
        yscroll.pack(side=RIGHT,fill=Y,padx=(0,14),pady=(0,8))
        tree.pack(side=LEFT,fill=BOTH,expand=True,padx=(14,0),pady=(0,8))
        state = {'rows': [], 'sort': {}, 'page': 0, 'page_size': 200, 'total': 0, 'search_after': None}
        page_text = DisplayStringVar(value='')
        ttk.Label(row2, textvariable=page_text).pack(side=LEFT, padx=8)

        def current_filters():
            return {'query': q.get().strip(), 'kind': {v:k for k,v in kinds.items()}.get(kind.get()),
                    'status': {'ساري':'valid','ملغى':'cancelled','تمت العودة':'returned'}.get(status.get()),
                    'user_id': supervisor_map.get(supervisor.get()),
                    'class_name': None if class_filter.get()=='الكل' else class_filter.get(),
                    'date_from': core.normalize_digits(date_from.get()).strip(), 'date_to': core.normalize_digits(date_to.get()).strip()}
        def refresh():
            try:
                result = core.query_records_page(self.current_user['id'], current_filters(),
                                                 limit=state['page_size'], offset=state['page'] * state['page_size'])
                rows = result['rows']
                state['total'] = result['total']
            except ValueError as exc:
                messagebox.showwarning('تحقق من الفلاتر', str(exc), parent=win); return
            state['rows'] = rows
            for item in tree.get_children(): tree.delete(item)
            for r in rows:
                tag = 'late' if r['kind']=='late' else ('absence' if r['kind']=='absence_return' else ('special' if r['kind']=='special_entry' else 'exit'))
                tags = ('cancelled',) if r['status']=='cancelled' else (tag,)
                tree.insert('',END,iid=str(r['id']),values=(r['record_no'],kind_label(r['kind']),r['student_name'],r['class_name'],
                    r['issued_at'] or r['created_at'],r.get('supervisor') or '—',status_label(r['status']),r['printed_count']),tags=tags)
            start_no = state['page'] * state['page_size'] + (1 if rows else 0)
            end_no = state['page'] * state['page_size'] + len(rows)
            result_count.set(f"عدد النتائج: {state['total']}")
            page_text.set(f"عرض {start_no}–{end_no} من {state['total']}")
            previous_button.configure(state='normal' if state['page'] > 0 else 'disabled')
            next_button.configure(state='normal' if end_no < state['total'] else 'disabled')
        def apply_filters():
            state['page'] = 0
            refresh()
        def clear_filters():
            state['page'] = 0
            q.set(''); kind.set('الكل'); status.set('الكل'); supervisor.set('الكل'); class_filter.set('الكل'); date_from.set(''); date_to.set(''); refresh()
        def change_page(delta):
            state['page'] = max(0, state['page'] + int(delta))
            refresh()
        def schedule_search(_event=None):
            if state.get('search_after'):
                try: win.after_cancel(state['search_after'])
                except Exception: pass
            state['page'] = 0
            state['search_after'] = win.after(260, refresh)
        def sort_tree(column):
            values=[(tree.set(item,column),item) for item in tree.get_children('')]
            reverse=state['sort'].get(column,False)
            values.sort(key=lambda pair: str(pair[0]).casefold(),reverse=reverse)
            for i,(_v,item) in enumerate(values): tree.move(item,'',i)
            state['sort'][column]=not reverse
        def selected_details(_event=None):
            if not tree.selection():
                messagebox.showinfo('اختر سجلًا','حدد سجلًا من الجدول أولًا.',parent=win); return
            self.show_record(int(tree.selection()[0]))
        def export_filtered_csv():
            path=filedialog.asksaveasfilename(parent=win,title='تصدير النتائج المصفاة',defaultextension='.csv',filetypes=[('CSV','*.csv')])
            if not path:return
            try: n=core.export_filtered_records_csv(path,self.current_user['id'],current_filters())
            except Exception as exc: show_error(win,'تعذر التصدير',exc); return
            messagebox.showinfo('تم التصدير',f'تم تصدير {n} سجلًا بعد تطبيق الفلاتر.',parent=win)
        def export_filtered_pdf():
            path=filedialog.asksaveasfilename(parent=win,title='إنشاء تقرير PDF للنتائج المصفاة',defaultextension='.pdf',filetypes=[('PDF','*.pdf')])
            if not path:return
            try: out=core.create_filtered_records_report_pdf(path,current_filters(),self.current_user['id'])
            except Exception as exc: show_error(win,'تعذر إنشاء التقرير',exc); return
            core.open_pdf(out)
        bar=ttk.Frame(win); bar.pack(side='bottom',fill=X,padx=14,pady=(0,12),before=xscroll)
        previous_button = ttk.Button(bar, text='الصفحة السابقة', command=lambda: change_page(-1))
        previous_button.pack(side=RIGHT, padx=3)
        next_button = ttk.Button(bar, text='الصفحة التالية', command=lambda: change_page(1))
        next_button.pack(side=RIGHT, padx=3)
        ttk.Button(bar,text='عرض التفاصيل',command=selected_details,style='Accent.TButton').pack(side=RIGHT,padx=3)
        ttk.Button(bar,text='إعادة طباعة',command=lambda: self._reprint_by_id(int(tree.selection()[0]),win) if tree.selection() else messagebox.showinfo('اختيار','حدد رخصة أولًا.',parent=win)).pack(side=RIGHT,padx=3)
        ttk.Button(bar,text='تصدير النتائج CSV',command=export_filtered_csv).pack(side=LEFT,padx=3)
        ttk.Button(bar,text='تقرير PDF قابل للطباعة',command=export_filtered_pdf).pack(side=LEFT,padx=3)
        ttk.Button(bar,text='تصدير كل السجل',command=self.export_records).pack(side=LEFT,padx=3)
        tree.bind('<Double-1>',selected_details); ent.bind('<Return>',lambda _e:apply_filters()); ent.bind('<KeyRelease>',schedule_search)
        refresh()
        ent.focus_set()

    def export_records(self):
        path = filedialog.asksaveasfilename(parent=self.root, title='تصدير سجل العمليات', defaultextension='.csv', filetypes=[('CSV', '*.csv')])
        if not path:
            return
        try:
            n = core.export_records_csv(path, self.current_user['id'])
            messagebox.showinfo('التصدير', f'تم تصدير {n} سجلًا.', parent=self.root)
        except USER_ERRORS as exc:
            show_error(self.root, 'خطأ', exc)

    def monthly_report(self):
        month = date.today()
        suggested = f"SchoolPass_Report_{month:%Y_%m}.pdf"
        path = filedialog.asksaveasfilename(parent=self.root, title='حفظ التقرير الشهري',
                                            initialfile=suggested, defaultextension='.pdf',
                                            filetypes=[('تقرير PDF', '*.pdf')])
        if not path:
            return
        try:
            out = core.create_monthly_report_pdf(path, month.year, month.month, self.current_user['id'])
        except Exception as exc:
            show_error(self.root, 'تعذر إنشاء التقرير', exc)
            return
        core.open_pdf(out)
        messagebox.showinfo('التقرير الشهري جاهز', f'تم إنشاء التقرير وحفظه في:\n{out}\n\nفُتح الملف للمعاينة والطباعة.', parent=self.root)

    def open_expulsion_report(self):
        """Browse and export class-expulsion records by teacher and date interval."""
        today_text = date_today()
        today_value = date.fromisoformat(today_text)
        start_var = StringVar(value=today_value.replace(day=1).isoformat())
        end_var = StringVar(value=today_text)
        win = Toplevel(self.root)
        win.title('إحصائيات الطرد من الحصة حسب الأستاذ')
        win.geometry('1180x690')
        win.minsize(900, 560)
        win.transient(self.root)
        ttk.Label(win, text='تقرير حالات الطرد من الحصة حسب الأستاذ', style='Title.TLabel').pack(pady=(14, 6))

        filters = ttk.Frame(win)
        filters.pack(fill=X, padx=16, pady=8)
        def date_control(parent, caption, variable):
            group = ttk.Frame(parent)
            group.pack(side=RIGHT, padx=5)
            ttk.Label(group, text=caption).pack(side=RIGHT, padx=4)
            entry = ttk.Entry(group, textvariable=variable, state='readonly', width=12, justify='center')
            entry.pack(side=RIGHT, padx=2)
            DatePicker(group, variable).pack(side=RIGHT, padx=2)
        date_control(filters, 'من تاريخ:', start_var)
        date_control(filters, 'إلى تاريخ:', end_var)

        teacher_names = set()
        with db_connect() as conn:
            stored = conn.execute("SELECT details_json FROM records WHERE kind='special_entry'").fetchall()
        for item in stored:
            try:
                details = json.loads(item['details_json'] or '{}')
            except (TypeError, json.JSONDecodeError):
                continue
            if details.get('entry_reason') == 'class_expulsion':
                name = str(details.get('expelling_teacher') or '').strip()
                if name:
                    teacher_names.add(name)
        teacher_values = ['الكل'] + sorted(teacher_names, key=str.casefold)
        teacher_var = ComboStringVar(teacher_values, value='الكل')
        ttk.Label(filters, text='الأستاذ:').pack(side=RIGHT, padx=(12, 3))
        ttk.Combobox(filters, textvariable=teacher_var, values=teacher_values, state='readonly', width=28, justify='right').pack(side=RIGHT, padx=3)

        summary = DisplayStringVar(value='حدد الفترة والأستاذ ثم اضغط عرض النتائج.')
        ttk.Label(win, textvariable=summary, style='Badge.TLabel').pack(anchor=E, padx=18, pady=(2, 6))
        columns = ('issued', 'teacher', 'subject', 'student', 'class_name', 'supervisor', 'record_no')
        tree = ttk.Treeview(win, columns=columns, show='headings')
        headings = [('issued', 'تاريخ ووقت الطرد', 155), ('teacher', 'الأستاذ', 175), ('subject', 'المادة', 120),
                    ('student', 'التلميذ', 185), ('class_name', 'القسم', 140), ('supervisor', 'المشرف الذي أصدر الرخصة', 175),
                    ('record_no', 'رقم الرخصة', 130)]
        for col, title, width in headings:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=E, stretch=True)
        tree.pack(fill=BOTH, expand=True, padx=14, pady=8)

        state = {'report': None}
        def refresh():
            try:
                report = core.get_expulsion_report(start_var.get(), end_var.get(), teacher_var.get())
            except USER_ERRORS as exc:
                messagebox.showwarning('تحقق من الفترة', str(exc), parent=win)
                return
            state['report'] = report
            for item_id in tree.get_children():
                tree.delete(item_id)
            for row in report['records']:
                tree.insert('', END, iid=str(row['id']), values=(row['issued_at_text'], row['expelling_teacher'],
                    row['subject'], row['student_name'], row['class_name'], row.get('supervisor') or '—', row['record_no']))
            distinct = len({row['student_key'] for row in report['records']})
            summary.set(f"الفترة: {report['start_date']} ← {report['end_date']}  |  الأستاذ: {report['teacher']}  |  عدد حالات الطرد: {report['total']}  |  عدد التلاميذ المختلفين: {distinct}")

        def export_pdf():
            if not state['report']:
                refresh()
                if not state['report']:
                    return
            initial = f"SchoolPass_Expulsions_{start_var.get()}_{end_var.get()}.pdf"
            path = filedialog.asksaveasfilename(parent=win, title='حفظ تقرير الطرد حسب الأستاذ',
                initialfile=initial, defaultextension='.pdf', filetypes=[('PDF', '*.pdf')])
            if not path:
                return
            try:
                out = core.create_expulsion_report_pdf(path, start_var.get(), end_var.get(), teacher_var.get(), self.current_user['id'])
            except (USER_ERRORS + (ImportError,)) as exc:
                show_error(win, 'تعذر إنشاء تقرير الطرد', exc)
                return
            core.open_pdf(out)
            messagebox.showinfo('التقرير جاهز', f'تم إنشاء التقرير وحفظه في:\n{out}', parent=win)

        buttons = ttk.Frame(win)
        buttons.pack(fill=X, padx=14, pady=(0, 12))
        ttk.Button(buttons, text='عرض النتائج', command=refresh, style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(buttons, text='إنشاء تقرير PDF', command=export_pdf).pack(side=RIGHT, padx=4)
        ttk.Button(buttons, text='إغلاق', command=win.destroy).pack(side=LEFT, padx=4)
        refresh()

    def show_stats(self):
        win = Toplevel(self.root)
        win.title('الإحصاءات والرسوم البيانية')
        win.geometry('1050x760')
        win.minsize(820, 600)
        win.transient(self.root)
        ttk.Label(win, text='لوحة الإحصاءات والتقارير', style='Title.TLabel').pack(pady=(14, 5))
        controls = ttk.Frame(win); controls.pack(fill=X,padx=18,pady=5)
        period = ComboStringVar(['اليوم','الأسبوع','الشهر'], value='الأسبوع')
        ttk.Label(controls,text='الفترة البيانية:').pack(side=RIGHT,padx=5)
        combo=ttk.Combobox(controls,textvariable=period,state='readonly',values=('اليوم','الأسبوع','الشهر'),width=12,justify='right')
        combo.pack(side=RIGHT,padx=5)
        dark_charts = core.setting('theme', 'light') == 'dark'
        chart_bg = '#1B2535' if dark_charts else '#FFFFFF'
        chart_ink = '#E8EEF5' if dark_charts else '#243244'
        chart_muted = '#AAB6C5' if dark_charts else '#64748B'
        chart_grid = '#334155' if dark_charts else '#EDF1F5'
        chart_border = '#3B4B60' if dark_charts else '#E2E8F0'
        chart=Canvas(win,height=220,background=chart_bg,highlightthickness=1,highlightbackground=chart_border)
        chart.pack(fill=X,padx=18,pady=8)
        def draw_chart(_e=None):
            data=core.dashboard_series({'اليوم':'day','الأسبوع':'week','الشهر':'month'}.get(period.get(),'week'))
            chart.delete('all'); chart.update_idletasks(); w=max(600,chart.winfo_width()); h=max(180,chart.winfo_height())
            l,r,t,b=45,w-16,14,h-34; chart.create_line(l,b,r,b,fill=chart_border)
            series=[('late','تأخر','#D8A84E'),('absence_return','عودة بعد غياب','#59A9D4'),
                    ('special_entry','دخول خاص','#D97968'),('exit_permit','خروج','#42A98A'),('exit_return','إثبات عودة','#A38CE0')]
            mx=max([1]+[n for arr in data['series'].values() for n in arr]); gw=(r-l)/max(1,len(data['labels'])); bw=max(2,min(10,gw/5))
            for tick in range(4):
                y=b-(b-t)*tick/3; chart.create_line(l,y,r,y,fill=chart_grid); chart.create_text(l-8,y,text=str(round(mx*tick/3)),anchor='e',font=(UI_FONT_FAMILY,8),fill=chart_muted)
            for i,lab in enumerate(data['labels']):
                cx=l+i*gw+gw/2
                for j,(key,_name,color) in enumerate(series):
                    n=data['series'][key][i]; bh=(b-t)*n/mx
                    if n: chart.create_rectangle(cx+(j-1.5)*bw,b-bh,cx+(j-1.5)*bw+bw-1,b,fill=color,outline='')
                if len(data['labels'])<=10 or i%5==0 or i==len(data['labels'])-1: chart.create_text(cx,b+13,text=lab,font=(UI_FONT_FAMILY,7),fill=chart_muted)
            x=r-5
            for _k,label,color in reversed(series):
                chart.create_rectangle(x-88,3,x-80,11,fill=color,outline=''); chart.create_text(x-92,7,text=rtl_display(label),anchor='e',font=(UI_FONT_FAMILY,8),fill=chart_muted); x-=110
        combo.bind('<<ComboboxSelected>>',draw_chart)
        frame=ttk.Frame(win);frame.pack(fill=BOTH,expand=True,padx=18,pady=8)
        text_widget=__import__('tkinter').Text(
            frame, wrap='word', font=(UI_FONT_FAMILY,10), height=14,
            background=('#223147' if dark_charts else '#F8FAFC'),
            foreground=chart_ink,
            insertbackground=chart_ink,
            relief='flat', bd=0, padx=12, pady=10, spacing1=2, spacing3=4)
        text_widget.tag_configure('rtl', justify='right', lmargin1=8, lmargin2=8, rmargin=8)
        sb=ttk.Scrollbar(frame,command=text_widget.yview);text_widget.configure(yscrollcommand=sb.set)
        text_widget.pack(side=LEFT,fill=BOTH,expand=True);sb.pack(side=RIGHT,fill=Y)
        def refresh_text():
            st=core.compute_stats();text_widget.configure(state='normal');text_widget.delete('1.0',END)
            sections=[('الإجماليات',[f"عدد العمليات اليوم: {st['today_total']}",f"عدد التلاميذ أصحاب الرخص اليوم: {st['today_unique_students']}",f"آخر 7 أيام: {st['week_total']} عملية / {st['week_unique_students']} تلميذًا",f"هذا الشهر: {st['month_total']} عملية / {st['month_unique_students']} تلميذًا"]),
                ('عمليات الأسبوع حسب النوع والحالة',[f"{kind_label(r['kind'])} — {status_label(r['status'])}: {r['n']}" for r in st['week_by_kind']]),
                ('عمليات اليوم حسب النوع والحالة',[f"{kind_label(r['kind'])} — {status_label(r['status'])}: {r['n']}" for r in st['today_by_kind']]),
                ('عمليات الشهر حسب النوع والحالة',[f"{kind_label(r['kind'])} — {status_label(r['status'])}: {r['n']}" for r in st['month_by_kind']]),
                ('حسب القسم هذا الشهر',[f"{r['class_name']} — {kind_label(r['kind'])}: {r['n']}" for r in st['by_class']]),
                ('حسب المشرف هذا الشهر',[f"{r['supervisor']} — {kind_label(r['kind'])}: {r['n']}" for r in st['by_supervisor']]),
                ('حالات الطرد حسب الأستاذ هذا الشهر',[f"{r['teacher']}: {r['count']} حالة — {r.get('student_count', len(r['students']))} تلميذًا مختلفًا" for r in st['expulsion_by_teacher']]),
                ('أكثر أسباب العمليات',[f"{kind_label(r['kind'])} — {r['reason']}: {r['n']}" for r in st['by_reason']]),
                ('فترات الغياب المدخلة يدويًا',[f"{r['student_name']} — {r['class_name']}: {r['n']} فترة، {r['days']} يومًا" for r in st['absence_totals']])]
            for title,lines in sections:
                text_widget.insert(END,rtl_display(title+'\n'+'—'*40+'\n'),'rtl')
                text_widget.insert(END,rtl_display(('\n'.join(lines) if lines else 'لا توجد بيانات.')+'\n\n'),'rtl')
            text_widget.configure(state='disabled')
        bar=ttk.Frame(win);bar.pack(fill=X,padx=18,pady=(0,12))
        ttk.Button(bar,text='تحديث الإحصاءات',command=refresh_text).pack(side=RIGHT,padx=4)
        ttk.Button(bar,text='تقرير الطرد حسب الأستاذ',command=self.open_expulsion_report).pack(side=RIGHT,padx=4)
        ttk.Button(bar,text='إنشاء التقرير الشهري PDF',command=self.monthly_report,style='Accent.TButton').pack(side=RIGHT,padx=4)
        draw_chart();refresh_text()

    # ------------------------------------------------------------ admin
    def manage_users(self):
        if self.current_user['role'] != 'admin':
            return
        win = Toplevel(self.root)
        win.title('إدارة المستخدمين')
        win.geometry('850x510')
        win.transient(self.root)
        ttk.Label(win, text='حسابات المشرفين والمدراء', style='Title.TLabel').pack(pady=(16, 6))
        cols = ('username', 'display_name', 'role', 'active', 'created_at')
        tree = ttk.Treeview(win, columns=cols, show='headings')
        for col, title, width in [('username', 'اسم الدخول', 150), ('display_name', 'الاسم الظاهر', 220), ('role', 'الدور', 100), ('active', 'الحالة', 90), ('created_at', 'تاريخ الإنشاء', 210)]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=E)
        users_table = ttk.Frame(win)
        users_table.pack(fill=BOTH, expand=True, padx=15, pady=8)
        users_scroll = ttk.Scrollbar(users_table, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=users_scroll.set)
        users_scroll.pack(side=RIGHT, fill=Y)
        tree.pack(side=LEFT, fill=BOTH, expand=True)
        uid_me = self.current_user['id']

        def refresh():
            for i in tree.get_children():
                tree.delete(i)
            with db_connect() as conn:
                rows = conn.execute('SELECT * FROM users ORDER BY role,username').fetchall()
            for r in rows:
                tree.insert('', END, iid=str(r['id']), values=(r['username'], r['display_name'], 'مدير' if r['role'] == 'admin' else 'مشرف', 'نشط' if r['active'] else 'موقوف', r['created_at']))

        def add():
            d = UserAddDialog(win)
            if d.result:
                try:
                    core.create_user_as(uid_me, d.username, d.display_name, d.password, d.role)
                except USER_ERRORS as exc:
                    show_error(win, 'تعذر إنشاء الحساب', exc)
                refresh()

        def reset():
            if not tree.selection():
                return
            target = int(tree.selection()[0])
            u = get_user(target)
            pw = ask_password(win, 'تعيين كلمة مرور جديدة', f"أدخل كلمة المرور الجديدة للمستخدم {u['username']} (8 أحرف على الأقل):")
            if pw is None:
                return
            try:
                core.reset_password_as(uid_me, target, pw)
                messagebox.showinfo('تم', 'تم تغيير كلمة المرور.', parent=win)
            except USER_ERRORS as exc:
                show_error(win, 'تعذر التغيير', exc)

        def toggle():
            if not tree.selection():
                return
            target = int(tree.selection()[0])
            u = get_user(target)
            try:
                core.set_user_active_as(uid_me, target, not u['active'])
            except USER_ERRORS as exc:
                show_error(win, 'غير مسموح', exc)
            refresh()
        bar = ttk.Frame(win)
        bar.pack(fill=X, padx=15, pady=12)
        ttk.Button(bar, text='إضافة مستخدم', command=add, style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(bar, text='تغيير كلمة المرور', command=reset).pack(side=RIGHT, padx=4)
        ttk.Button(bar, text='إيقاف / تفعيل الحساب', command=toggle).pack(side=RIGHT, padx=4)
        refresh()


    def manage_teachers(self):
        """Admin-only local teacher register with a three-column Arabic Excel template."""
        if self.current_user['role'] != 'admin':
            messagebox.showwarning('صلاحيات محدودة', 'إدارة الأساتذة متاحة لمدير النظام فقط.', parent=self.root)
            return
        win = Toplevel(self.root)
        win.title('إدارة الأساتذة والمواد')
        win.geometry('980x660')
        win.minsize(760, 520)
        win.transient(self.root)
        win.grab_set()
        add_dialog_header(win, 'إدارة الأساتذة والمواد',
                          'النموذج المعتمد للاستيراد: اللقب، الاسم، المادة — ويمكن أيضًا قراءة القالب القديم باسم الأستاذ والمادة')
        body = ttk.Frame(win, style='DialogBody.TFrame')
        body.pack(fill=BOTH, expand=True, padx=14, pady=(10, 14))

        search_card = ttk.Frame(body, style='DialogCard.TFrame')
        search_card.pack(fill=X, pady=(0, 10))
        search = StringVar()
        ttk.Label(search_card, text='ابحث باللقب أو الاسم أو المادة', style='DialogPrompt.TLabel').pack(side=RIGHT, padx=(0, 10))
        ent = ttk.Entry(search_card, textvariable=search, justify='right')
        ent.pack(side=RIGHT, fill=X, expand=True, padx=8, pady=3)
        count_label = ttk.Label(search_card, text='عدد الأساتذة: 0', style='DialogHint.TLabel')
        count_label.pack(side=LEFT, padx=8)

        cols = ('teacher_name', 'subject', 'active', 'imported_at')
        table_card = ttk.Frame(body, style='DialogCard.TFrame')
        table_card.pack(fill=BOTH, expand=True)
        tree = ttk.Treeview(table_card, columns=cols, show='headings')
        for col, title, width in [('teacher_name', 'اللقب والاسم', 330), ('subject', 'المادة', 230),
                                  ('active', 'الحالة', 100), ('imported_at', 'آخر تحديث', 180)]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=E)
        teachers_scroll = ttk.Scrollbar(table_card, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=teachers_scroll.set)
        teachers_scroll.pack(side=RIGHT, fill=Y)
        tree.pack(side=LEFT, fill=BOTH, expand=True, padx=6, pady=6)
        try:
            dark_rows = core.setting('theme', 'light') == 'dark'
            tree.tag_configure('active', background='#203B35' if dark_rows else '#E8F4ED')
            tree.tag_configure('inactive', background='#442B34' if dark_rows else '#FCECEC')
        except Exception:
            pass

        def refresh(*_):
            for item in tree.get_children():
                tree.delete(item)
            rows = core.get_teachers(search.get(), active_only=False)
            for row in rows:
                active = bool(row['active'])
                tree.insert('', END, iid=str(row['id']),
                            values=(row['teacher_name'], row['subject'],
                                    'نشط' if active else 'موقوف', row['imported_at']),
                            tags=('active' if active else 'inactive',))
            active_count = sum(1 for row in rows if row['active'])
            count_label.configure(text=f'الإجمالي: {len(rows)}  |  النشط: {active_count}  |  الموقوف: {len(rows)-active_count}')

        def add_one():
            dialog = Toplevel(win)
            dialog.title('إضافة أستاذ')
            dialog.geometry('540x350')
            dialog.transient(win)
            dialog.grab_set()
            add_dialog_header(dialog, 'إضافة أستاذ جديد', 'أدخل اللقب والاسم والمادة كما ستظهر في التقارير')
            form = ttk.Frame(dialog, style='DialogCard.TFrame')
            form.pack(fill=BOTH, expand=True, padx=16, pady=14)
            last_name, first_name, subject = StringVar(), StringVar(), StringVar()
            for variable, label, hint in (
                (last_name, 'اللقب', 'مثال: بن صالح'),
                (first_name, 'الاسم', 'مثال: محمد'),
                (subject, 'المادة', 'مثال: الرياضيات'),
            ):
                row = ttk.Frame(form, style='DialogCard.TFrame')
                row.pack(fill=X, pady=7)
                ttk.Label(row, text=f'{label}  —  {hint}', width=25, style='DialogPrompt.TLabel').pack(side=RIGHT, padx=5)
                ttk.Entry(row, textvariable=variable, justify='right').pack(side=RIGHT, fill=X, expand=True)
            def save():
                surname = ' '.join(last_name.get().split())
                given = ' '.join(first_name.get().split())
                discipline = ' '.join(subject.get().split())
                if not surname or not given or not discipline:
                    messagebox.showerror('بيانات ناقصة', 'اللقب والاسم والمادة حقول إلزامية.', parent=dialog)
                    return
                try:
                    core.add_teacher_as(self.current_user['id'], f'{surname} {given}', discipline)
                except USER_ERRORS as exc:
                    show_error(dialog, 'تعذر حفظ الأستاذ', exc)
                    return
                dialog.destroy()
                refresh()
            buttons = ttk.Frame(form, style='DialogCard.TFrame')
            buttons.pack(fill=X, pady=(12, 0))
            ttk.Button(buttons, text='حفظ الأستاذ', command=save, style='Accent.TButton').pack(side=RIGHT, padx=4)
            ttk.Button(buttons, text='إلغاء', command=dialog.destroy).pack(side=RIGHT, padx=4)

        def import_file():
            path = filedialog.askopenfilename(parent=win, title='استيراد قائمة الأساتذة',
                filetypes=[('ملفات Excel وCSV', '*.xlsx *.csv'), ('كل الملفات', '*.*')])
            if not path:
                return
            try:
                result = core.import_teachers(path, self.current_user['id'])
            except USER_ERRORS + (ImportError,) as exc:
                show_error(win, 'تعذر استيراد الأساتذة', exc)
                return
            messagebox.showinfo('اكتمل الاستيراد',
                f"أساتذة جدد: {result['inserted']}\nموجودون أو محدّثون: {result['updated']}\nالإجمالي في الملف: {result['total']}",
                parent=win)
            refresh()

        def save_template():
            path = filedialog.asksaveasfilename(parent=win, title='حفظ نموذج الأساتذة',
                defaultextension='.xlsx', initialfile='قالب_قائمة_الأساتذة.xlsx',
                filetypes=[('Excel Workbook', '*.xlsx'), ('CSV', '*.csv')])
            if not path:
                return
            try:
                core.write_teachers_template(path)
                messagebox.showinfo('تم حفظ النموذج',
                    f'حُفظ نموذج الاستيراد بثلاثة أعمدة (اللقب، الاسم، المادة):\n{path}', parent=win)
            except (OSError, ImportError) as exc:
                show_error(win, 'تعذر حفظ النموذج', exc)

        def toggle_selected():
            selected = tree.selection()
            if not selected:
                messagebox.showinfo('اختيار أستاذ', 'حدد أستاذًا أولًا.', parent=win)
                return
            try:
                current = next(r for r in core.get_teachers(search.get(), active_only=False)
                               if str(r['id']) == selected[0])
                core.set_teacher_active_as(self.current_user['id'], int(selected[0]), not bool(current['active']))
            except (USER_ERRORS + (StopIteration,)) as exc:
                show_error(win, 'تعذر تغيير الحالة', exc)
                return
            refresh()

        buttons = ttk.Frame(body, style='DialogBody.TFrame')
        buttons.pack(fill=X, pady=(10, 0))
        ttk.Button(buttons, text='إضافة أستاذ', command=add_one, style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(buttons, text='استيراد Excel / CSV', command=import_file, style='Gold.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(buttons, text='تنزيل قالب Excel', command=save_template).pack(side=RIGHT, padx=4)
        ttk.Button(buttons, text='تفعيل / إيقاف المحدد', command=toggle_selected).pack(side=RIGHT, padx=4)
        teacher_search_state = {'after': None}
        def schedule_teacher_refresh(*_):
            if teacher_search_state['after'] is not None:
                try: win.after_cancel(teacher_search_state['after'])
                except Exception: pass
            teacher_search_state['after'] = win.after(220, refresh)
        search.trace_add('write', schedule_teacher_refresh)
        ent.bind('<Return>', lambda _e: refresh())
        tree.bind('<Double-1>', lambda _e: toggle_selected())
        refresh()
        ent.focus_set()

    def backup_db(self):
        if self.current_user['role'] != 'admin':
            return
        name = f"SchoolPass_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sqlite3"
        path = filedialog.asksaveasfilename(parent=self.root, title='حفظ نسخة احتياطية', initialfile=name, initialdir=str(DATA_DIR / 'backups'),
                                            defaultextension='.sqlite3', filetypes=[('قاعدة بيانات SQLite', '*.sqlite3')])
        if not path:
            return
        try:
            dest = core.backup_database(path, self.current_user['id'])
        except USER_ERRORS + (Exception,) as exc:
            show_error(self.root, 'فشل النسخ الاحتياطي', exc)
            return
        messagebox.showinfo('تم النسخ الاحتياطي', f'حُفظت النسخة وتم التحقق من سلامتها:\n{dest}\n\nانسخها أيضًا إلى وسيط خارجي (قرص/USB).\n'
                            'تنبيه: أرقام الهوية المشفرة لا تُفك إلا بحساب Windows نفسه على هذا الحاسوب.', parent=self.root)

    def restore_db(self):
        if self.current_user['role'] != 'admin':
            return
        source = filedialog.askopenfilename(parent=self.root, title='اختيار نسخة SchoolPass الاحتياطية',
                                            filetypes=[('نسخ قاعدة بيانات SchoolPass', '*.sqlite3 *.db'), ('كل الملفات', '*.*')])
        if not source:
            return
        if not messagebox.askyesno('تأكيد الاستعادة', 'ستُستبدل بيانات SchoolPass الحالية بمحتويات النسخة المحددة.\n'
                                   'يُنشأ تلقائيًا ملف أمان من البيانات الحالية قبل الاستبدال، ثم يُغلق البرنامج لتسجيل الدخول من جديد.\n\nهل تريد المتابعة؟',
                                   icon='warning', parent=self.root):
            return
        self._critical_operation = True
        try:
            previous = core.restore_database(source, self.current_user['id'])
        except Exception as exc:  # noqa: BLE001 - shown to the user; data is rolled back by the core
            messagebox.showerror('تعذرت الاستعادة', f'لم تكتمل الاستعادة وبقيت البيانات الحالية كما هي.\n\n{exc}', parent=self.root)
            return
        finally:
            self._critical_operation = False
            self.last_activity = time.time()
        messagebox.showinfo('تمت الاستعادة', f'تمت استعادة قاعدة البيانات.\nحُفظت البيانات السابقة هنا:\n{previous}\n\n'
                            'سيُغلق التطبيق الآن؛ افتحه وسجّل الدخول بحسابات النسخة المستعادة.', parent=self.root)
        self.root.destroy()

    def settings_dialog(self):
        if self.current_user['role'] != 'admin':
            return
        win = Toplevel(self.root)
        win.title('إعدادات المؤسسة')
        win.geometry('760x720')
        win.transient(self.root)
        ttk.Label(win, text='إعدادات المؤسسة', style='Title.TLabel').pack(pady=(12, 6))
        settings_scroll = ScrollableFrame(win, inner_style='TFrame')
        settings_scroll.pack(fill=BOTH, expand=True, padx=12, pady=4)
        form = settings_scroll.inner
        name = StringVar(value=setting('school_name', SCHOOL_NAME))
        primary_saved, secondary_saved = core.get_theme_colors()
        primary = StringVar(value=primary_saved)
        secondary = StringVar(value=secondary_saved)
        backup_path = StringVar(value=core.setting('external_backup_path', ''))
        late_threshold = StringVar(value=core.setting('late_alert_threshold', '3'))
        auto_lock_enabled = BooleanVar(value=core.setting('auto_lock_enabled', '1') != '0')
        auto_lock_minutes = StringVar(value=core.setting('auto_lock_minutes', '10'))
        overdue_return_minutes = StringVar(value=core.setting('overdue_return_minutes', '30'))
        rtl_enabled = BooleanVar(value=RTL_SHAPING_ENABLED)
        ttk.Label(form, text='اسم المؤسسة على الوصول والتصاريح:').pack(anchor=E)
        ttk.Entry(form, textvariable=name, justify='right').pack(fill=X, pady=6)
        ttk.Label(form, text='طريقة الطباعة: فتح ملف PDF للمعاينة قبل الطباعة (A6 و100%).', style='SubTitle.TLabel').pack(anchor=E, pady=(10, 0))
        ttk.Label(form, text='ألوان الواجهة (يمكن تغييرها في أي وقت):', style='Title.TLabel').pack(anchor=E, pady=(14, 5))
        color_row = ttk.Frame(form)
        color_row.pack(fill=X, pady=3)
        color_row_secondary = ttk.Frame(form)   # one row per colour: four labels + two buttons overflowed one row
        color_row_secondary.pack(fill=X, pady=3)
        primary_preview = ttk.Label(color_row, text='اللون الرئيسي', width=18, anchor=E)
        primary_preview.pack(side=RIGHT, padx=5)
        primary_value = ttk.Label(color_row, textvariable=primary, width=12, relief='groove', anchor='center', style='ThemePrimary.TLabel')
        primary_value.pack(side=RIGHT, padx=5)
        secondary_preview = ttk.Label(color_row_secondary, text='اللون الثانوي', width=18, anchor=E)
        secondary_preview.pack(side=RIGHT, padx=5)
        secondary_value = ttk.Label(color_row_secondary, textvariable=secondary, width=12, relief='groove', anchor='center', style='ThemeSecondary.TLabel')
        secondary_value.pack(side=RIGHT, padx=5)

        theme_style = ttk.Style(win)
        def readable_foreground(value):
            return core.text_color_for(value)

        def paint_swatch(style_name, value):
            theme_style.configure(style_name, background=value, foreground=readable_foreground(value), padding=5)

        def choose_color(var, title, style_name):
            chosen = colorchooser.askcolor(color=var.get(), parent=win, title=title)[1]
            if chosen:
                var.set(chosen.upper())
                paint_swatch(style_name, chosen.upper())

        paint_swatch('ThemePrimary.TLabel', primary.get())
        paint_swatch('ThemeSecondary.TLabel', secondary.get())
        ttk.Button(color_row, text='اختيار الرئيسي', command=lambda: choose_color(primary, 'اختر اللون الرئيسي', 'ThemePrimary.TLabel')).pack(side=RIGHT, padx=4)
        ttk.Button(color_row_secondary, text='اختيار الثانوي', command=lambda: choose_color(secondary, 'اختر اللون الثانوي', 'ThemeSecondary.TLabel')).pack(side=RIGHT, padx=4)

        def reset_theme():
            primary.set(core.DEFAULT_THEME_PRIMARY)
            secondary.set(core.DEFAULT_THEME_SECONDARY)
            paint_swatch('ThemePrimary.TLabel', primary.get())
            paint_swatch('ThemeSecondary.TLabel', secondary.get())
        ttk.Button(form, text='استعادة الألوان الافتراضية', command=reset_theme).pack(anchor=E, pady=4)
        ttk.Label(form, text='حد إنذار التأخر المتكرر خلال الشهر (2–20):').pack(anchor=E, pady=(10, 0))
        ttk.Entry(form, textvariable=late_threshold, justify='center', width=8).pack(anchor=E, pady=3)
        ttk.Label(form, text='تنبيه تأخر عودة التلميذ:', style='Title.TLabel').pack(anchor=E, pady=(14, 4))
        ttk.Label(form, text='اعتبار تصريح الخروج متأخرًا بعد (5 إلى 240 دقيقة):').pack(anchor=E)
        ttk.Entry(form, textvariable=overdue_return_minutes, justify='center', width=8).pack(anchor=E, pady=3)
        ttk.Label(form, text='حماية الجلسة من ترك الحاسوب مفتوحًا:', style='Title.TLabel').pack(anchor=E, pady=(14, 4))
        ttk.Checkbutton(form, text='تفعيل القفل التلقائي (موصى به)', variable=auto_lock_enabled).pack(anchor=E, pady=3)
        lock_row = ttk.Frame(form)
        lock_row.pack(fill=X, pady=3)
        ttk.Label(lock_row, text='مدة الخمول قبل القفل (دقيقة، من 1 إلى 120):').pack(side=RIGHT, padx=5)
        ttk.Entry(lock_row, textvariable=auto_lock_minutes, justify='center', width=7).pack(side=RIGHT, padx=5)
        ttk.Label(form, text='عند القفل تبقى بيانات العمل مفتوحة داخل البرنامج ولا يتم تسجيل الخروج؛ يلزم إدخال كلمة المرور نفسها للمتابعة.', style='Subtitle.TLabel', wraplength=650, justify='right').pack(anchor=E, pady=4)
        ttk.Label(form, text='يُعرض النص العربي تلقائيًا بالاتجاه الصحيح دون إضافة حركات صوتية أو معالجة مكررة.', style='Subtitle.TLabel', wraplength=650).pack(anchor=E, pady=4)
        backup_row = ttk.Frame(form); backup_row.pack(fill=X, pady=(10, 3))
        ttk.Label(backup_row, text='مجلد نسخة احتياطية خارجي (USB أو قرص آخر):').pack(anchor=E)
        ttk.Entry(backup_row, textvariable=backup_path, justify='left').pack(side=LEFT, fill=X, expand=True, padx=4)
        def pick_backup_dir():
            selected = filedialog.askdirectory(parent=win, title='اختيار مجلد النسخ الاحتياطي الخارجي')
            if selected: backup_path.set(selected)
        ttk.Button(backup_row, text='اختيار مجلد', command=pick_backup_dir).pack(side=RIGHT)
        ttk.Label(win, wraplength=650, justify='right',
                  text='رمز QR يحتوي بيانات الرخصة ووقت إصدارها وانتهائها فقط؛ لا يتصل بالبرنامج ولا يحتاج إلى شبكة. عند قراءته قارن وقت الهاتف بوقت الانتهاء الظاهر في الرمز.').pack(pady=8)

        def save():
            try:
                core.save_preferences_as(self.current_user['id'], name.get(), primary.get(), secondary.get(),
                    late_threshold.get(), backup_path.get(), rtl_enabled.get(),
                    auto_lock_enabled.get(), auto_lock_minutes.get(), overdue_return_minutes.get())
            except USER_ERRORS as exc:
                show_error(win, 'تعذر الحفظ', exc)
                return
            global RTL_SHAPING_ENABLED
            RTL_SHAPING_ENABLED = os.name != 'nt'
            make_style(self.root, primary.get(), secondary.get())
            win.destroy()
            messagebox.showinfo('تم', 'حُفظت إعدادات المؤسسة وألوان الواجهة. طُبّقت الألوان فورًا.', parent=self.root)

        def new_code():
            if messagebox.askyesno('رمز استرداد جديد', 'سيصبح الرمز القديم غير صالح. متابعة؟', parent=win):
                try:
                    code = core.issue_recovery_code_as(self.current_user['id'])
                except USER_ERRORS as exc:
                    show_error(win, 'تعذر', exc)
                    return
                show_recovery_code(win, code)
        settings_actions = ttk.Frame(win)
        settings_actions.pack(fill=X, padx=12, pady=(4, 9))
        ttk.Button(settings_actions, text='حفظ الإعدادات', command=save, style='Accent.TButton').pack(side=RIGHT, padx=4)
        ttk.Button(settings_actions, text='إنشاء رمز استرداد جديد للمدير', command=new_code).pack(side=RIGHT, padx=4)

    def audit_view(self):
        if self.current_user['role'] != 'admin':
            return
        win = Toplevel(self.root)
        configure_window(win, 'سجل الأنشطة الإدارية', '1120x660')
        win.transient(self.root)
        add_dialog_header(win, 'سجل الأنشطة الإدارية',
                          'سجل غير قابل للتعديل؛ ابحث باسم المستخدم أو نوع العملية أو التاريخ أو تفاصيلها')
        cols = ('happened_at', 'username', 'action', 'target_type', 'target_id', 'description')
        filter_bar = ttk.Frame(win, style='DialogBody.TFrame')
        filter_bar.pack(fill=X, padx=16, pady=(12, 0))
        ttk.Label(filter_bar, text='بحث في السجل:', style='DialogPrompt.TLabel').pack(side=RIGHT, padx=(0, 8))
        filter_var = StringVar()
        search_entry = ttk.Entry(filter_bar, textvariable=filter_var, justify='right')
        search_entry.pack(side=RIGHT, fill=X, expand=True, padx=6)
        count_label = ttk.Label(filter_bar, text='جاري التحميل…', style='DialogHint.TLabel')
        count_label.pack(side=LEFT, padx=8)
        table_wrap = ttk.Frame(win, style='DialogBody.TFrame')
        table_wrap.pack(fill=BOTH, expand=True, padx=12, pady=12)
        tree = ttk.Treeview(table_wrap, columns=cols, show='headings')
        for col, title, width in [('happened_at', 'التاريخ والوقت', 155), ('username', 'المستخدم', 120), ('action', 'العملية', 190), ('target_type', 'النوع', 90), ('target_id', 'المعرف', 90), ('description', 'التفاصيل', 370)]:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor=E)
        audit_y = ttk.Scrollbar(table_wrap, orient='vertical', command=tree.yview)
        audit_x = ttk.Scrollbar(table_wrap, orient='horizontal', command=tree.xview)
        tree.configure(yscrollcommand=audit_y.set, xscrollcommand=audit_x.set)
        audit_y.pack(side=RIGHT, fill=Y)
        audit_x.pack(side='bottom', fill=X)
        tree.pack(side=LEFT, fill=BOTH, expand=True)
        with db_connect() as conn:
            rows = conn.execute('SELECT a.*,u.username FROM audit_logs a LEFT JOIN users u ON a.user_id=u.id ORDER BY a.id DESC LIMIT 2000').fetchall()
        rendered_rows = [
            (r['happened_at'], r['username'] or '—', r['action'],
             r['target_type'], r['target_id'], r['description'])
            for r in rows
        ]

        def refresh_filter(*_):
            query = filter_var.get()
            for item in tree.get_children(''):
                tree.delete(item)
            visible = [values for values in rendered_rows if _audit_row_matches(values, query)]
            for values in visible:
                tree.insert('', END, values=values)
            count_label.configure(text=f'عرض {len(visible)} من {len(rendered_rows)} سجل')

        filter_var.trace_add('write', refresh_filter)
        refresh_filter()
        search_entry.focus_set()


    # ------------------------------------------------------------ session
    def check_inactivity(self):
        if not self.root.winfo_exists():
            return
        timeout_seconds = core.idle_lock_timeout_seconds()
        if timeout_seconds is not None and not self._locked and not self._critical_operation and time.time() - self.last_activity >= timeout_seconds:
            self._locked = True
            self.root.withdraw()  # hide student data completely while locked
            login = LoginDialog(self.root, lock_mode=True, prefill=self.current_user['username'])
            self._locked = False
            if login.user and int(login.user['id']) == int(self.current_user['id']):
                self.current_user = login.user
                self.last_activity = time.time()
                self.root.deiconify()
            else:
                if login.user:
                    messagebox.showinfo('تبديل الحساب', 'لتغيير الحساب أغلق التطبيق ثم افتحه من جديد.', parent=self.root)
                self.root.destroy()
                return
        self.root.after(5000, self.check_inactivity)

    def close(self):
        if messagebox.askyesno('إغلاق التطبيق', 'هل تريد إغلاق SchoolPass؟', parent=self.root):
            audit(self.current_user['id'], 'إغلاق التطبيق', 'app', '', '')
            try:
                core.automatic_backup_if_due(self.current_user['id'])
            except Exception as exc:
                messagebox.showwarning('تعذر تحديث النسخة الاحتياطية', f'سيُغلق البرنامج، لكن لم يكتمل آخر تحديث للنسخة الاحتياطية.\n{exc}', parent=self.root)
            self.root.destroy()


def _log_exception(exc_type, exc, tb):
    import traceback
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open('a', encoding='utf-8') as f:
            f.write(f"\n[{now_iso()}] ERROR\n")
            traceback.print_exception(exc_type, exc, tb, file=f)
    except Exception:
        pass
    try:
        messagebox.showerror('SchoolPass — خطأ', f'حدث خطأ غير متوقع:\n{exc}\n\nتفاصيله في:\n{LOG_PATH}')
    except Exception:
        pass


def _single_instance() -> bool:
    """Prevent duplicate app windows with an OS file lock, not a listening network socket."""
    global _INSTANCE_LOCK
    if _INSTANCE_LOCK is not None:
        return False
    lock_path = DATA_DIR / "schoolpass.instance.lock"
    handle = open(lock_path, "a+b")
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, ImportError):
        handle.close()
        return False
    _INSTANCE_LOCK = handle
    return True


def main():
    root = Tk()
    apply_application_icon(root)
    # Keep a real, visible Tk owner window during startup. In 0.5.6 the root
    # was withdrawn before creating transient login/setup Toplevels; on some
    # Windows/Tk builds those dialogs never became visible, leaving a silent
    # background process with no MainWindowHandle.
    root.title('SchoolPass — جاري التشغيل')
    root.geometry('430x130')
    root.resizable(False, False)
    root.report_callback_exception = _log_exception
    make_style(root)
    startup_label = ttk.Label(root, text='جاري تهيئة SchoolPass...\nيرجى الانتظار', style='Title.TLabel', justify='center')
    startup_label.pack(expand=True, fill=BOTH, padx=20, pady=18)
    root.update_idletasks()
    root.update()

    def startup_log(message: str):
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open('a', encoding='utf-8') as f:
                f.write(f"\n[{now_iso()}] STARTUP: {message}\n")
        except Exception:
            pass

    startup_log('visible root created')
    if not _single_instance():
        messagebox.showwarning('SchoolPass', 'البرنامج مفتوح بالفعل على هذا الحاسوب.', parent=root)
        root.destroy()
        return
    startup_log('single-instance lock acquired')
    core.init_db()
    core.set_setting('rtl_shaping', '1' if os.name != 'nt' else '0')
    startup_log('database initialized')
    global RTL_SHAPING_ENABLED
    RTL_SHAPING_ENABLED = os.name != 'nt'
    core.check_database_integrity()
    startup_log('database integrity checked')
    make_style(root)  # reload the administrator's saved palette before showing the login window
    core.purge_old_prints(30)
    startup_log('startup cleanup complete')
    if not core.has_admin():
        SetupDialog(root)
        if not core.has_admin():
            root.destroy()
            return
    startup_label.configure(text='اكتملت التهيئة.\nيرجى تسجيل الدخول', style='Title.TLabel')
    root.update_idletasks()
    startup_log('opening login dialog')
    login = LoginDialog(root)
    if not login.user:
        root.destroy()
        return
    try:
        core.automatic_backup_if_due(login.user['id'])
        external_error = core.setting('external_backup_last_error', '')
        if external_error:
            messagebox.showwarning('النسخ الخارجي غير متاح', f'تم الاحتفاظ بالنسخة المحلية، لكن تعذر تحديث النسخة على USB/القرص الخارجي:\n{external_error}', parent=root)
    except Exception as backup_exc:
        try:
            with LOG_PATH.open('a', encoding='utf-8') as f:
                f.write(f"\n[{now_iso()}] AUTO BACKUP ERROR: {backup_exc}\n")
        except OSError:
            pass
        messagebox.showwarning('النسخ الاحتياطي التلقائي', f'تعذر إنشاء النسخة الاحتياطية اليومية تلقائيًا. استخدم النسخ اليدوي من داخل البرنامج.\n\n{backup_exc}', parent=root)
    startup_label.destroy()
    root.deiconify()
    SchoolPassApp(root, login.user)
    root.mainloop()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        import traceback
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open('a', encoding='utf-8') as log_file:
                log_file.write(f"\n[{now_iso()}] UNHANDLED ERROR\n")
                traceback.print_exc(file=log_file)
            import tkinter as tk
            tmp = tk.Tk()
            tmp.withdraw()
            messagebox.showerror('SchoolPass — خطأ غير متوقع', f'حدث خطأ غير متوقع:\n{exc}\n\nتفاصيل الخطأ في:\n{LOG_PATH}')
            tmp.destroy()
        except Exception:
            print(f'SchoolPass error: {exc}', file=sys.stderr)
        raise
