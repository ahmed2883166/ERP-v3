"""بند ١١١ (عالية): استبدال شركة بلا نسخة أمان، ومستخدمون بكلمات معطلة بلا إبلاغ.

`restore_company --replace` كان يمحو بيانات الشركة القائمة ثم يكتب بيانات
النسخة، بلا نسخة من الحالة التي كانت عليها: ملف غلط أو نسخة قديمة = ضياع
العمل بلا رجعة. صار يُصدَّر أمان قبل المحو، ولو فشل التصدير لا يُستبدل شيء.
والمستخدمون المسترجعون بكلمة مرور معطّلة عمدًا صار التقرير يسمّيهم، بدل
شكاوى «مش قادر أدخل» بلا سبب معروف.
"""

import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.test import TransactionTestCase

from backup import services
from backup.company_export import export_company
from backup.company_restore import CompanyBackupError, confirmation_code, restore_company
from core.models import Company
from hr.models import Employee
from retail.tests import make_company

PASSWORD = "Export-Pass-123456"


class ReplaceSafetyBackupTests(TransactionTestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.employee = Employee.objects.create(
            company=self.company,
            code="E1",
            full_name_ar="موظف قديم",
            branch=self.branch,
            hire_date=date(2026, 1, 1),
            basic_salary=Decimal("9000"),
            currency=self.company.currency,
        )
        manifest = export_company(self.company, self.dir / "pkg.zip", password=PASSWORD)
        self.packaged = self.dir / manifest["container"]["file"]

    def _confirm(self):
        return confirmation_code(self.packaged, self.company.pk, password=PASSWORD)

    def test_replace_exports_the_current_company_first(self):
        report = restore_company(
            self.packaged,
            password=PASSWORD,
            target=self.company.pk,
            replace=True,
            confirm=self._confirm(),
        )
        safety = report.get("safety_backup") or {}
        path = Path(safety.get("path") or "")
        self.assertTrue(path.is_file(), "الاستبدال تم بلا نسخة أمان من الشركة القائمة")
        self.assertGreater(path.stat().st_size, 0)
        self.assertEqual(path.parent, Path(services.backup_dir()))

    def test_safety_backup_is_restorable(self):
        """نسخة الأمان ليست ملفًا فحسب: لازم ترجّع الموظف القديم."""
        report = restore_company(
            self.packaged,
            password=PASSWORD,
            target=self.company.pk,
            replace=True,
            confirm=self._confirm(),
        )
        safety_path = Path(report["safety_backup"]["path"])
        again = restore_company(
            safety_path,
            password=PASSWORD,
            target="new",
            allow_repeat=True,
        )
        restored = Company.objects.get(pk=again["company_id"])
        self.assertEqual(Employee.objects.filter(company=restored, code="E1").count(), 1)

    def test_replace_refuses_when_the_safety_export_fails(self):
        before = Employee.objects.filter(company=self.company).count()
        with mock.patch(
            "backup.company_export.export_company",
            side_effect=CompanyBackupError("تعذّر التصدير"),
        ):
            with self.assertRaises(CompanyBackupError):
                restore_company(
                    self.packaged,
                    password=PASSWORD,
                    target=self.company.pk,
                    replace=True,
                    confirm=self._confirm(),
                )
        self.assertEqual(
            Employee.objects.filter(company=self.company).count(),
            before,
            "فشل نسخة الأمان لازم يوقف الاستبدال قبل المحو",
        )

    def test_report_names_the_users_whose_passwords_are_disabled(self):
        report = restore_company(self.packaged, password=PASSWORD, target="new")
        self.assertIn(self.user.username, report.get("users_disabled") or [])

    def test_plain_restore_does_not_write_a_safety_backup(self):
        """بلا --replace مفيش محو، فمفيش نسخة أمان تُكتب بلا داعي."""
        report = restore_company(self.packaged, password=PASSWORD, target="new")
        self.assertNotIn("safety_backup", report)
