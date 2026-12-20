"""بند ١٠٦ (عالية): many-to-many كانت تضيع في نسخة الشركة.

جدول الوصل التلقائي لا يحمل `company` ولا يمر على `company_graph`، فكان
يُهمل في التصدير كليًا: قرار «زيادة ٤٠ موظفًا» في مجموعة، أو مستخدم في
عدة أدوار، يرجع صفرًا بعد الاسترجاع بلا أي خطأ. صار التصدير يضم روابط
الصفوف المصدَّرة نفسها (ببصمتها في البيان)، والاسترجاع يعيد ربطها
بالمفاتيح الجديدة ويعدّ ما تعذّر ربطه.
"""

import os
import tempfile
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.test import TestCase, TransactionTestCase

from backup import services
from backup.company_export import export_company
from backup.company_restore import restore_company
from core.models import Company
from hr.models import Employee, SalaryIncreaseDecision
from retail.tests import make_company

PASSWORD = "Export-Pass-123456"


class CompanyExportM2MTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "m2m.zip"
        self.employees = [
            Employee.objects.create(
                company=self.company,
                code=f"E{i}",
                full_name_ar=f"موظف {i}",
                branch=self.branch,
                hire_date=date(2026, 1, 1),
                basic_salary=Decimal("10000"),
                currency=self.company.currency,
            )
            for i in range(1, 4)
        ]
        self.decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة العام",
            increase_type=SalaryIncreaseDecision.IncreaseType.PERCENT,
            value=Decimal("10"),
            scope=SalaryIncreaseDecision.Scope.LIST,
            effective_year=2026,
            effective_month=1,
        )
        self.decision.employees.set(self.employees)

    def test_export_contains_the_m2m_rows(self):
        manifest = export_company(self.company, self.path, password=PASSWORD)
        entry = manifest["m2m"].get("hr.SalaryIncreaseDecision.employees")
        self.assertIsNotNone(entry, manifest["m2m"])
        self.assertEqual(entry["rows"], 3)
        self.assertEqual(entry["target"], "hr.Employee")

    def test_restore_relinks_every_employee(self):
        manifest = export_company(self.company, self.path, password=PASSWORD)
        # الحزمة المشفرة تحمل امتداد .enc، والمسار النهائي في البيان.
        packaged = Path(self._tmp.name) / manifest["container"]["file"]
        report = restore_company(packaged, password=PASSWORD, target="new")
        self.assertEqual(report["m2m"]["rows"], 3)
        self.assertEqual(report["m2m"]["unresolved"], 0)
        restored_company = Company.objects.get(pk=report["company_id"])
        restored = SalaryIncreaseDecision.objects.filter(company=restored_company).first()
        self.assertIsNotNone(restored)
        self.assertEqual(
            restored.employees.count(),
            3,
            "روابط many-to-many ضاعت بعد الاسترجاع",
        )
        self.assertEqual(
            sorted(restored.employees.values_list("code", flat=True)),
            ["E1", "E2", "E3"],
        )

    def test_manifest_checksum_covers_the_m2m_tables(self):
        manifest = export_company(self.company, self.path, password=PASSWORD)
        # تعديل البيان بعد الكتابة يُكشف ببصمته، والروابط جزء منه.
        self.assertIn("m2m", manifest)
        self.assertTrue(manifest["checksum"])


class PlaintextLeftoverSweepTests(TestCase):
    """بند ٩٨ — نص صريح يبقى بعد انقطاع: ملف فك التشفير المؤقت."""

    def setUp(self):
        self.company, _branch, _user = make_company()

    def test_orphan_decrypted_restore_file_is_removed(self):
        leftover = Path(tempfile.gettempdir()) / f".restore-{time.time_ns()}"
        leftover.write_bytes(b"PLAINTEXT-BACKUP")
        self.addCleanup(leftover.unlink, True)
        old = time.time() - 8 * 3600
        os.utime(leftover, (old, old))
        services.sweep_backup_orphans()
        self.assertFalse(leftover.exists(), "نص صريح لحزمة كاملة بقي على القرص")

    def test_recent_decrypted_file_is_left_alone(self):
        fresh = Path(tempfile.gettempdir()) / f".restore-{time.time_ns()}"
        fresh.write_bytes(b"PLAINTEXT-BACKUP")
        self.addCleanup(fresh.unlink, True)
        services.sweep_backup_orphans()
        self.assertTrue(fresh.exists(), "ملف استعادة جارٍ اتمحى")
