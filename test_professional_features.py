# -*- coding: utf-8 -*-
"""Regression tests for 2.2 Professional dashboard, filters, exports and student history queries."""
from __future__ import annotations
import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import testenv  # noqa: E402
import schoolpass_core as core  # noqa: E402
core.PBKDF2_ITERATIONS = 2000


def reset_db():
    for suffix in ('', '-wal', '-shm'):
        Path(str(core.DB_PATH) + suffix).unlink(missing_ok=True)
    core.init_db()
    admin, _ = core.bootstrap_admin('director', 'المدير', 'TestPassword123!')
    supervisor = core.create_user_as(admin, 'sup1', 'مشرف أول', 'TestPassword123!')
    csv_path = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / 'students.csv'
    csv_path.write_text('رقم التعريف,اللقب,الاسم,الجنس,السنة,الشعبة,القسم\nP-001,تجريبي,أحمد,ذكر,أولى,علوم,أولى علوم 1\nP-002,اختباري,سارة,أنثى,ثانية,آداب,ثانية آداب 2\n', encoding='utf-8-sig')
    core.import_students(str(csv_path), admin)
    return admin, supervisor, core.get_student('P-001'), core.get_student('P-002')


class TestProfessionalFeatures(unittest.TestCase):
    def setUp(self):
        self.admin, self.supervisor, self.s1, self.s2 = reset_db()
        self.r1 = core.create_late_slip(self.s1, self.supervisor, 'تأخر بسبب النقل')
        self.r2 = core.create_late_slip(self.s2, self.supervisor, 'تأخر تجريبي')

    def test_dashboard_series_periods_return_consistent_counts(self):
        for period in ('day', 'week', 'month'):
            data = core.dashboard_series(period)
            self.assertEqual(data['period'], period)
            self.assertTrue(data['labels'])
            if period == 'day':
                self.assertEqual(len(data['labels']), 24)
                self.assertEqual(data['labels'][0], '00:00')
                self.assertEqual(data['labels'][-1], '23:00')
            self.assertEqual(data['totals']['late'], 2)

    def test_records_query_filters_by_class_kind_and_search(self):
        rows = core.query_records(self.supervisor, {'kind': 'late', 'class_name': self.s1['class_name'], 'query': 'أحمد'})
        self.assertEqual([r['id'] for r in rows], [self.r1['id']])
        self.assertEqual(core.query_records(self.supervisor, {'kind': 'exit_permit'}), [])

    def test_filtered_csv_exports_only_matching_records(self):
        path = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / 'filtered.csv'
        n = core.export_filtered_records_csv(str(path), self.supervisor, {'class_name': self.s1['class_name']})
        self.assertEqual(n, 1)
        with path.open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows), 2)
        self.assertIn('أحمد', rows[1][2])

    def test_filtered_pdf_report_is_created(self):
        path = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / 'records.pdf'
        with mock.patch.object(core, '_font_setup', return_value='Helvetica'), mock.patch.object(core, '_arabic_visual', side_effect=lambda value: str(value)):
            out = core.create_filtered_records_report_pdf(path, {'kind': 'late'}, self.supervisor)
        self.assertTrue(out.exists())
        self.assertGreater(out.stat().st_size, 500)
        self.assertEqual(out.read_bytes()[:4], b'%PDF')

    def test_invalid_date_filter_is_rejected(self):
        with self.assertRaises(ValueError):
            core.query_records(self.supervisor, {'date_from': '31/10/2026'})

    def test_student_edit_keeps_permanent_key_and_is_admin_only(self):
        updated = core.update_student_as(self.admin, self.s1['id'], {
            'last_name': 'لقب معدل', 'first_name': 'أحمد', 'class_name': 'قسم جديد',
            'gender': 'ذكر', 'year': 'ثانية', 'branch': 'علوم', 'section': '2'
        })
        self.assertEqual(updated['student_key'], 'P-001')
        self.assertEqual(updated['class_name'], 'قسم جديد')
        with self.assertRaises(core.PermissionDenied):
            core.update_student_as(self.supervisor, self.s1['id'], {'last_name':'x','first_name':'y','class_name':'z'})


    def test_a4_sheet_is_portrait_with_two_distinct_record_sources(self):
        from pypdf import PdfReader
        root = Path(tempfile.mkdtemp(dir=testenv.ROOT))
        with mock.patch.object(core, 'DATA_DIR', root), \
             mock.patch.object(core, '_font_setup', return_value='Helvetica'), \
             mock.patch.object(core, '_arabic_visual', side_effect=lambda value: 'X' * len(str(value))):
            out = core.create_a4_two_record_sheet([self.r1['id'], self.r2['id']])
        reader = PdfReader(str(out))
        self.assertEqual(len(reader.pages), 1)
        box = reader.pages[0].mediabox
        self.assertGreater(float(box.height), float(box.width))
        self.assertAlmostEqual(float(box.width), 595.2756, places=1)
        self.assertAlmostEqual(float(box.height), 841.8898, places=1)
        with self.assertRaises(ValueError):
            core.create_a4_two_record_sheet([self.r1['id'], self.r1['id']])

    def test_guardian_schema_migration_keeps_existing_records(self):
        before = core.query_records(self.supervisor)
        core.init_db()
        with core.db_connect() as conn:
            table = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='student_guardians'").fetchone()
            self.assertIsNotNone(table)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM students').fetchone()[0], 2)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM records').fetchone()[0], len(before))
        self.assertEqual(core.setting('schema_version'), '9')

    def test_guardian_contacts_are_admin_only_validated_and_audited(self):
        saved = core.save_student_guardian_as(self.admin, self.s1['student_key'], {
            'guardian_name': 'ولي تجريبي', 'relationship': 'الأب',
            'phone': '+213 555 12 34 56', 'alternate_phone': '٠٦٦١٢٣٤٥٦٧',
            'address': 'بوفاطيس', 'notes': 'اتصال بعد الظهر'
        })
        self.assertEqual(saved['guardian_name'], 'ولي تجريبي')
        self.assertEqual(saved['phone'], '+213555123456')
        self.assertEqual(saved['alternate_phone'], '0661234567')
        self.assertEqual(core.get_student_guardian(self.s1['student_key'])['address'], 'بوفاطيس')
        with self.assertRaises(core.PermissionDenied):
            core.save_student_guardian_as(self.supervisor, self.s1['student_key'], {'phone': '0550000000'})
        with self.assertRaises(ValueError):
            core.save_student_guardian_as(self.admin, self.s1['student_key'], {'phone': 'not-a-phone'})
        with core.db_connect() as conn:
            row = conn.execute("SELECT action,target_type,target_id FROM audit_logs WHERE target_type='student_guardian' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(row['action'], 'تحديث بيانات ولي تلميذ')
        self.assertEqual(row['target_id'], self.s1['student_key'])

    def test_student_export_includes_guardian_contact_without_losing_existing_columns(self):
        core.save_student_guardian_as(self.admin, self.s1['student_key'], {
            'guardian_name': 'ولي أحمد', 'phone': '0551234567'
        })
        path = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / 'students_with_guardians.csv'
        self.assertEqual(core.export_students_csv(str(path), self.admin), 2)
        with path.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.reader(stream))
        self.assertIn('هاتف الولي', rows[0])
        self.assertEqual(rows[1][9], 'ولي أحمد')
        self.assertEqual(rows[1][11], '0551234567')

    def test_open_exit_lookup_detects_unclosed_permit(self):
        with mock.patch.object(core, 'protect_sensitive_text', side_effect=lambda value: 'DPAPI1:' + value):
            permit = core.create_exit_permit(self.s1, self.supervisor, 'موعد طبي', 'ولي الأمر', 'الأب', '1234567890')
        found = core.find_open_exit_for_student(self.s1['student_key'])
        self.assertEqual(found['id'], permit['id'])
        core.return_from_exit(permit['id'], self.supervisor)
        self.assertIsNone(core.find_open_exit_for_student(self.s1['student_key']))



    def test_query_records_page_returns_bounded_rows_and_exact_total(self):
        page_one = core.query_records_page(self.admin, {}, limit=1, offset=0)
        page_two = core.query_records_page(self.admin, {}, limit=1, offset=1)
        self.assertEqual(page_one["total"], 2)
        self.assertEqual(len(page_one["rows"]), 1)
        self.assertEqual(len(page_two["rows"]), 1)
        self.assertNotEqual(page_one["rows"][0]["id"], page_two["rows"][0]["id"])
        with self.assertRaises(ValueError):
            core.query_records_page(self.admin, {"date_from": "not-a-date"}, limit=20)

    def test_open_exits_report_is_a4_and_contains_current_open_permits(self):
        with mock.patch.object(core, "protect_sensitive_text", side_effect=lambda value: "DPAPI1:" + value):
            permit = core.create_exit_permit(
                self.s1, self.supervisor, "موعد طبي", "ولي تجريبي", "الأب", "1234567890")
        target = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / "open-exits.pdf"
        with mock.patch.object(core, "_font_setup", return_value="Helvetica"), \
             mock.patch.object(core, "_arabic_visual", side_effect=lambda value: "X" * len(str(value))):
            out = core.create_open_exits_report_pdf(target, self.admin)
        self.assertTrue(out.exists())
        self.assertGreater(out.stat().st_size, 700)
        from pypdf import PdfReader
        reader = PdfReader(str(out))
        self.assertEqual(len(reader.pages), 1)
        self.assertGreater(float(reader.pages[0].mediabox.width), float(reader.pages[0].mediabox.height))
        core.return_from_exit(permit["id"], self.supervisor)
        second = Path(tempfile.mkdtemp(dir=testenv.ROOT)) / "no-open-exits.pdf"
        with mock.patch.object(core, "_font_setup", return_value="Helvetica"), \
             mock.patch.object(core, "_arabic_visual", side_effect=lambda value: "X" * len(str(value))):
            empty = core.create_open_exits_report_pdf(second, self.admin)
        self.assertGreater(empty.stat().st_size, 600)

if __name__ == '__main__':
    unittest.main()
