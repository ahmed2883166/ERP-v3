"""تدقيق البنود النظامية: عرض التكرار وإيقافه بلا حذف.

سبب الاختبار: شاشة الضريبة كانت تعرض ٤ بنود ضريبة في قاعدة المستخدم،
والحارس يمنع الجديد فقط. الأمر ده لازم يوقف الزيادة ويحافظ على البند
المستخدم في الإسنادات.
"""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command

from hr.models import EmployeeComponent, PayrollComponent
from hr.services import seed_default_components
from hr.tests import HrTestBase


class StatutoryAuditCommandTests(HrTestBase):
    def _duplicate_tax(self):
        """بند ضريبة ثانٍ كما كان يُنشأ قبل الحارس (إنشاء مباشر يتخطى clean)."""
        return PayrollComponent.objects.create(
            company=self.company,
            code="TAX-OLD",
            name_ar="ضريبة كسب العمل (قديمة)",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.PROGRESSIVE_TAX,
            default_value=Decimal("0"),
            payable_account=PayrollComponent.objects.get(company=self.company, code="TAX").payable_account,
        )

    def _run(self, *args):
        out = StringIO()
        call_command("audit_statutory_components", "--company", str(self.company.pk), *args, stdout=out)
        return out.getvalue()

    def test_seed_creates_exactly_one_tax_component(self):
        seed_default_components(self.company)
        seed_default_components(self.company)  # إعادة الزرع لا تكرر
        taxes = PayrollComponent.objects.filter(company=self.company, method=PayrollComponent.Method.PROGRESSIVE_TAX)
        self.assertEqual(taxes.count(), 1, list(taxes.values_list("code", flat=True)))

    def test_dry_run_reports_duplicate_and_changes_nothing(self):
        original = PayrollComponent.objects.get(company=self.company, code="TAX")
        duplicate = self._duplicate_tax()
        output = self._run()
        self.assertIn("مكرر", output)
        self.assertIn("TAX-OLD", output)
        self.assertTrue(PayrollComponent.objects.get(pk=duplicate.pk).is_active)
        self.assertTrue(PayrollComponent.objects.get(pk=original.pk).is_active)

    def test_apply_deactivates_duplicate_and_keeps_assigned_one(self):
        original = PayrollComponent.objects.get(company=self.company, code="TAX")
        duplicate = self._duplicate_tax()
        employee = self._employee()
        self.assertTrue(EmployeeComponent.objects.filter(employee=employee, component=original).exists())

        output = self._run("--apply")

        original.refresh_from_db()
        duplicate.refresh_from_db()
        self.assertTrue(original.is_active, output)
        self.assertFalse(duplicate.is_active, output)
        # الإيقاف لا يحذف: الإسنادات والقسائم القديمة تبقى سليمة.
        self.assertTrue(EmployeeComponent.objects.filter(employee=employee, component=original).exists())
        self.assertTrue(PayrollComponent.objects.filter(pk=duplicate.pk).exists())
