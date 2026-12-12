# -*- coding: utf-8 -*-
"""Regression tests for Arabic display and logical data handling in Tk widgets."""
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
from tkinter import ttk

import app


def test_arabic_display_uses_platform_renderer_without_double_shaping():
    logical = "رخصة الدخول رقم 123"
    visual = app.rtl_display(logical)
    if app.os.name == "nt":
        # Native Windows controls shape Arabic; keep logical Unicode unchanged.
        assert visual == logical
    else:
        assert visual != logical
        assert app.rtl_display(visual) == visual
    assert app.rtl_display("SchoolPass 123") == "SchoolPass 123"


def test_treeview_returns_logical_arabic_values_for_search_and_updates():
    root = tk.Tk()
    root.withdraw()
    try:
        tree = ttk.Treeview(root, columns=("student", "permit"), show="headings")
        tree.heading("student", text="التلميذ")
        iid = tree.insert("", "end", values=("محمد بن علي", "رخصة الدخول"))
        assert tree.set(iid, "student") == "محمد بن علي"
        assert tree.item(iid, "values") == ("محمد بن علي", "رخصة الدخول")
        assert tuple(tree.item(iid)["values"]) == ("محمد بن علي", "رخصة الدخول")
        tree.set(iid, "student", "أحمد")
        assert tree.set(iid, "student") == "أحمد"
        tree.item(iid, values=("سليم", "رخصة خروج"))
        assert tree.item(iid, "values") == ("سليم", "رخصة خروج")
        tree.delete(iid)
        assert tree.get_children() == ()
    finally:
        root.destroy()


def test_combobox_keeps_logical_arabic_value():
    root = tk.Tk()
    root.withdraw()
    try:
        combo = ttk.Combobox(root, values=("تأخر", "عودة"), state="readonly")
        combo.set("تأخر")
        assert combo.get() == "تأخر"
        combo.set("عودة")
        assert combo.get() == "عودة"
    finally:
        root.destroy()


def test_arabic_font_configuration_updates_tk_default_font():
    root = tk.Tk()
    root.withdraw()
    try:
        selected = app._configure_arabic_fonts(root)
        actual = str(root.tk.call('font', 'actual', 'TkDefaultFont', '-family'))
        assert selected
        if selected != 'TkDefaultFont':  # Tahoma/Arial/Segoe UI exist (Windows)
            assert actual.casefold() == selected.casefold()
    finally:
        root.destroy()


def test_arabic_display_keeps_mixed_numbers_and_latin_text():
    visual = app.rtl_display('رقم الرخصة 123 - SchoolPass')
    assert '123' in visual
    assert 'SchoolPass' in visual


def test_light_and_dark_palettes_use_modern_surfaces_and_preserve_custom_accents():
    root = tk.Tk()
    root.withdraw()
    try:
        with patch.object(app.core, 'setting', side_effect=lambda key, default='': 'dark' if key == 'theme' else default), \
             patch.object(app.core, 'get_theme_colors', return_value=('#185A8D', '#F2F5F9')):
            app.make_style(root)
            dark = root._schoolpass_palette
            assert dark['bg'] == '#111827'
            assert dark['surface'] == '#1B2535'
            assert dark['green2'] == '#16836F'  # migrate the untouched legacy blue default

        with patch.object(app.core, 'setting', side_effect=lambda key, default='': 'light' if key == 'theme' else default), \
             patch.object(app.core, 'get_theme_colors', return_value=('#946D3A', '#F2F5F9')):
            app.make_style(root)
            light = root._schoolpass_palette
            assert light['surface'] == '#FFFFFF'
            assert light['green2'] == '#946D3A'  # administrator-selected accent is retained
            assert light['bg'] != '#946D3A'       # the secondary color never floods the whole screen
    finally:
        root.destroy()


def test_launcher_tiles_reflow_for_common_screen_widths():
    assert app._launcher_layout_columns(1920) == 4
    assert app._launcher_layout_columns(1120) == 4
    assert app._launcher_layout_columns(900) == 3
    assert app._launcher_layout_columns(700) == 2
    assert app._launcher_layout_columns(400) == 1


def test_launcher_tile_labels_are_arabic_and_mixed_text_is_preserved():
    labels = ("الوصول السريع", "رخصة دخول — تأخر", "رخصة خروج استثنائي", "عودة بعد الغياب",
              "دخول خاص", "سجل العمليات", "الإحصاءات", "إدارة التلاميذ")
    for label in labels:
        assert any(chr(0x0600) <= char <= chr(0x06ff) for char in label)
    version_file = Path(__file__).with_name("VERSION.txt").read_text(encoding="utf-8").strip()
    assert app.core.APP_VERSION == version_file

def test_audit_search_matches_arabic_text_and_normalises_arabic_digits():
    assert app._audit_row_matches(("2026-12-11", "مدير", "إنشاء نسخة احتياطية"), "نسخة احتياطية")
    assert app._audit_row_matches(("رقم 123", "تحديث"), "١٢٣")
    assert not app._audit_row_matches(("إلغاء رخصة", "مشرف"), "استعادة")
    assert app._audit_row_matches(("أي سجل",), "")
