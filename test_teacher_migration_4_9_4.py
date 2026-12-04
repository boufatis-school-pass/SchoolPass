# -*- coding: utf-8 -*-
"""Regression for upgrading the SchoolPass 3.1.0 teacher table to schema 9."""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

import testenv
import schoolpass_core as core


class TestLegacyTeacherSchema494(unittest.TestCase):
    def test_v8_teacher_rows_survive_in_place_and_accept_new_records(self):
        root = Path(tempfile.mkdtemp(prefix="teacher-v8-", dir=testenv.ROOT))
        old_data, old_db, old_log = core.DATA_DIR, core.DB_PATH, core.LOG_PATH
        db_path = root / "schoolpass.sqlite3"
        try:
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("""
                    CREATE TABLE teachers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        teacher_name TEXT NOT NULL COLLATE NOCASE,
                        subject TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
                        active INTEGER NOT NULL DEFAULT 1,
                        imported_at TEXT NOT NULL,
                        UNIQUE(teacher_name, subject)
                    )
                """)
                conn.execute(
                    "INSERT INTO teachers(teacher_name,subject,active,imported_at) VALUES(?,?,?,?)",
                    ("أستاذ قديم", "الرياضيات", 1, "2026-11-07 08:30:00"),
                )
                conn.execute(
                    "INSERT INTO teachers(teacher_name,subject,active,imported_at) VALUES(?,?,?,?)",
                    ("أستاذة ثانية", "العلوم", 0, "2026-11-07 09:15:00"),
                )
                conn.execute("""
                    CREATE TABLE settings (
                        setting_key TEXT PRIMARY KEY,
                        setting_value TEXT NOT NULL
                    )
                """)
                conn.execute(
                    "INSERT INTO settings(setting_key,setting_value) VALUES('schema_version','8')"
                )
                conn.commit()
            finally:
                conn.close()

            core.DATA_DIR = root
            (root / "backups").mkdir(exist_ok=True)
            core.DB_PATH = db_path
            core.LOG_PATH = root / "schoolpass.log"
            core.init_db()

            rows = core.list_teachers(active_only=False)
            self.assertEqual(len(rows), 2)
            by_name = {row["full_name"]: row for row in rows}
            self.assertEqual(by_name["أستاذ قديم"]["subject"], "الرياضيات")
            self.assertEqual(by_name["أستاذ قديم"]["created_at"], "2026-11-07 08:30:00")
            self.assertEqual(by_name["أستاذ قديم"]["updated_at"], "2026-11-07 08:30:00")
            self.assertEqual(by_name["أستاذ قديم"]["classes"], "")
            self.assertEqual(int(by_name["أستاذة ثانية"]["active"]), 0)

            with core.db_connect() as conn:
                names = {row[1] for row in conn.execute("PRAGMA table_info(teachers)")}
                self.assertIn("full_name", names)
                self.assertIn("created_at", names)
                self.assertIn("classes", names)
                self.assertNotIn("teacher_name", names)
                self.assertNotIn("imported_at", names)
                admin_id = conn.execute(
                    "INSERT INTO users(username,display_name,role,salt,password_hash,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    ("migration-admin", "مدير الاختبار", "admin", "salt", "hash", "2026-12-04 10:00:00"),
                ).lastrowid

            added = core.create_teacher_as(admin_id, "أستاذ جديد", "الفيزياء", "الثالثة")
            self.assertEqual(added["full_name"], "أستاذ جديد")
            with self.assertRaises(ValueError):
                core.create_teacher_as(admin_id, "  أستاذ   جديد ", "الفيزياء", "الثالثة")

            self.assertEqual(len(core.list_teachers(active_only=False)), 3)
            core.check_database_integrity()
            self.assertEqual(core.setting("schema_version"), core.SCHEMA_VERSION)

            safety_copies = list((root / "backups").glob("before_schema_upgrade_v8_*.sqlite3"))
            self.assertEqual(len(safety_copies), 1)
            snapshot = sqlite3.connect(safety_copies[0])
            try:
                legacy_columns = {row[1] for row in snapshot.execute("PRAGMA table_info(teachers)")}
                self.assertIn("teacher_name", legacy_columns)
                self.assertIn("imported_at", legacy_columns)
                self.assertNotIn("full_name", legacy_columns)
                self.assertEqual(snapshot.execute("SELECT COUNT(*) FROM teachers").fetchone()[0], 2)
                self.assertEqual(
                    snapshot.execute(
                        "SELECT setting_value FROM settings WHERE setting_key='schema_version'"
                    ).fetchone()[0],
                    "8",
                )
            finally:
                snapshot.close()
        finally:
            core.DATA_DIR, core.DB_PATH, core.LOG_PATH = old_data, old_db, old_log
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
