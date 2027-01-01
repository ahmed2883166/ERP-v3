"""بلد الشركة يُضبط مرة واحدة: أي بيانات حقيقية تقفله، والبيانات المرجعية تتبعه.

البلد ليس اسمًا في ترويسة: منه تُبذر أكواد الضريبة ونسب الخصم وحدود
التأمينات وأسماء دليل الحسابات وأرقام التحقق. تبديله على شركة شغالة يخلط
قاعدتين في دفاتر واحدة. لذلك:
  * شركة بلا بيانات: التغيير مسموح، والبيانات المرجعية المصرية تُشال
    وتُبذر من حزمة البلد الجديد.
  * أي بيانات (قيد، مستند، طرف، موظف، مرتبات، إقفال): التغيير مرفوض
    برسالة تسمّي أول ما وُجد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry
from core.models import FiscalYear, Period
from core.services import country_change_blocked_message, first_country_change_blocker
from core.tests_branch_scoping import make_company
from hr.models import Employee, PayrollRuleSet
from hr.services import seed_default_ruleset
from partners.models import Customer, Supplier
from purchasing.models import PurchaseInvoice
from retail.models import SalesInvoice
from tax.models import TaxCode, WithholdingTaxRate
from tax.services import seed_tax_codes, seed_wht_rates


class CountryChangeGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        # «شركة بلا بيانات» كما يصفها التست: مساعد الاختبار يفتح سنة سابقة
        # لعبور رأس السنة، ووجودها يُعدّ «سنة مالية إضافية» فيمنع تغيير
        # البلد. نحذفها هنا ليبقى للشركة سنة واحدة كما كانت قبل عبور السنة.
        from core.models import FiscalYear
        from django.utils import timezone

        FiscalYear.objects.filter(company=cls.company).exclude(name=str(timezone.localdate().year)).delete()
        # شركة الإعداد الأولي تُبذر بأكواد الضريبة المصرية ونسب الخصم.
        seed_tax_codes(cls.company)
        seed_wht_rates(cls.company)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _patch_country(self, code="SA"):
        return self.client.patch(f"/api/core/companies/{self.company.pk}/", {"country": code}, format="json")

    def _assert_blocked(self, label):
        resp = self._patch_country()
        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.data.get("country") or "")
        self.assertIn("مينفعش تغيّر البلد بعد وجود بيانات", message)
        self.assertIn(label, message)
        self.company.refresh_from_db()
        self.assertEqual(self.company.country, "EG")

    # ------------------------------------------------ المسموح: شركة بلا بيانات

    def test_country_changes_on_a_company_without_data(self):
        self.assertGreater(TaxCode.objects.filter(company=self.company).count(), 0)
        self.assertGreater(WithholdingTaxRate.objects.filter(company=self.company).count(), 0)
        self.assertIsNone(first_country_change_blocker(self.company))

        resp = self._patch_country("SA")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.country, "SA")

    def test_reference_data_follows_the_new_country(self):
        chart_before = set(ChartOfAccount.objects.filter(company=self.company).values_list("code", flat=True))
        self._patch_country("SA")
        # أكواد مصر تُشال ويحلّ محلها أكواد حزمة السعودية (P2): 15% وسعر صفر
        # ومعفاة. قبل P2 كانت السعودية بلا أكواد فكان المتوقع صفرًا.
        codes = {row.code: row.rate for row in TaxCode.objects.filter(company=self.company)}
        self.assertEqual(
            codes,
            {"VAT-15": Decimal("15"), "VAT-0-EXPORT": Decimal("0"), "VAT-0-EXEMPT": Decimal("0")},
        )
        self.assertNotIn("VAT-14", codes)
        self.assertNotIn("VAT-5-SCHEDULE", codes)
        self.assertEqual(WithholdingTaxRate.objects.filter(company=self.company).count(), 0)
        # الدليل يبقى بنفس الأكواد: الربط المحاسبي يشير إليه.
        chart_after = set(ChartOfAccount.objects.filter(company=self.company).values_list("code", flat=True))
        self.assertEqual(chart_after, chart_before)
        self.assertGreater(len(chart_after), 0)

    # ------------------------------------------------ الممنوع: كل نوع بيانات

    def test_draft_journal_blocks_the_change(self):
        JournalEntry.objects.create(
            company=self.company,
            number="JE-GUARD-1",
            entry_date=datetime.date(2026, 3, 1),
            status=JournalEntry.Status.DRAFT,
            description="قيد مسودة",
        )
        self._assert_blocked("قيد يومية")

    def test_sales_invoice_blocks_the_change(self):
        customer = Customer.objects.create(company=self.company, name="عميل")
        SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-GUARD-1",
            invoice_date=datetime.date(2026, 3, 1),
        )
        self._assert_blocked("فاتورة بيع")

    def test_purchase_invoice_blocks_the_change(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّد")
        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="PINV-GUARD-1",
            invoice_date=datetime.date(2026, 3, 1),
        )
        self._assert_blocked("فاتورة شراء")

    def test_employee_blocks_the_change(self):
        Employee.objects.create(
            company=self.company,
            code="E-GUARD",
            full_name_ar="موظف اختبار",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        self._assert_blocked("موظف")

    def test_payroll_rule_set_blocks_the_change(self):
        seed_default_ruleset(self.company)
        self.assertTrue(PayrollRuleSet.objects.filter(company=self.company).exists())
        self._assert_blocked("مجموعة قواعد مرتبات")

    def test_closed_period_blocks_the_change(self):
        period = Period.objects.filter(fiscal_year__company=self.company).order_by("start_date").first()
        period.is_closed = True
        period.save(update_fields=["is_closed"])
        self._assert_blocked("فترة محاسبية مقفلة")

    def test_extra_fiscal_year_blocks_the_change(self):
        FiscalYear.objects.create(
            company=self.company,
            name="2028",
            start_date=datetime.date(2028, 1, 1),
            end_date=datetime.date(2028, 12, 31),
        )
        self._assert_blocked("سنة مالية إضافية")

    def test_customer_blocks_the_change(self):
        Customer.objects.create(company=self.company, name="عميل بلا فواتير")
        self._assert_blocked("عميل")

    def test_supplier_blocks_the_change(self):
        Supplier.objects.create(company=self.company, name="مورّد بلا فواتير")
        self._assert_blocked("مورد")

    # ------------------------------------------------ الرسالة

    def test_message_names_the_first_blocker(self):
        Customer.objects.create(company=self.company, name="عميل")
        self.assertEqual(first_country_change_blocker(self.company), "عميل")
        self.assertEqual(
            country_change_blocked_message("فاتورة بيع"),
            "مينفعش تغيّر البلد بعد وجود بيانات — عندك فاتورة بيع مثلًا. تغيير البلد بيتم مرة واحدة عند الإعداد.",
        )
