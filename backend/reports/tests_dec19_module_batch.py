"""بنود موديول التقارير — دفعة ١٩ ديسمبر.

- M-085: مبيعات العميل قبل الضريبة + عمود ضريبة + ربحية العميل (تكلفة وربح).
- L-034: الرصيد الافتتاحي في شريحته بعمره الحقيقي لا 90+ دائمًا.
- M-086: حصة التأمين لا تصير «متأخرة» على شركة التأمين قبل تقديم المطالبة
  (تبقى داخل الأعمار لتطابق 1120، وتُعرض كـ«مطالبات لم تُقدَّم»).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from partners.models import Customer
from partners.services import create_customer_with_opening
from reports.services import ar_aging, medical_receivables_aging, sales_by_customer
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine


class _Base(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.customer = Customer.objects.create(company=self.company, name="عميل التقرير")
        self.product = Product.objects.create(company=self.company, name="صنف", sku="SKU-1", sale_price=Decimal("100"))

    def _invoice(self, net, tax, cogs, day=datetime.date(2026, 3, 1)):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=day,
            due_date=day,
            status=SalesInvoice.Status.POSTED,
            subtotal=Decimal(net),
            discount_total=Decimal("0"),
            tax_total=Decimal(tax),
            total=Decimal(net) + Decimal(tax),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(net),
            line_total=Decimal(net),
            cogs_amount=Decimal(cogs),
        )
        return invoice


class CustomerSalesProfitTests(_Base):
    """M-085: المبيعات قبل الضريبة + الضريبة + ربحية العميل."""

    def test_sales_are_reported_before_tax_with_tax_column(self):
        self._invoice(net="1000", tax="140", cogs="600")
        result = sales_by_customer(self.company, datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
        row = result["rows"][0]
        self.assertEqual(Decimal(row["sales"]), Decimal("1000.00"))
        self.assertEqual(Decimal(row["tax"]), Decimal("140.00"))
        self.assertEqual(Decimal(row["sales_total_with_tax"]), Decimal("1140.00"))
        self.assertEqual(Decimal(result["total_net_sales"]), Decimal("1000.00"))

    def test_customer_profitability_uses_actual_cogs(self):
        self._invoice(net="1000", tax="140", cogs="600")
        result = sales_by_customer(self.company, datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
        row = result["rows"][0]
        self.assertEqual(Decimal(row["cogs"]), Decimal("600.00"))
        self.assertEqual(Decimal(row["gross_profit"]), Decimal("400.00"))
        self.assertEqual(row["gross_margin_pct"], "40.00")
        self.assertEqual(Decimal(result["total_gross_profit"]), Decimal("400.00"))

    def test_returns_reduce_net_sales_and_cogs(self):
        invoice = self._invoice(net="1000", tax="140", cogs="600")
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            number="SR-1",
            return_date=datetime.date(2026, 3, 5),
            status=SalesReturn.Status.POSTED,
            subtotal=Decimal("400"),
            tax_total=Decimal("56"),
            total=Decimal("456"),
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal("1"),
            unit_price=Decimal("400"),
            line_total=Decimal("400"),
            cogs_amount=Decimal("240"),
        )
        result = sales_by_customer(self.company, datetime.date(2026, 3, 1), datetime.date(2026, 3, 31))
        row = result["rows"][0]
        self.assertEqual(Decimal(row["net_sales"]), Decimal("600.00"))
        self.assertEqual(Decimal(row["tax"]), Decimal("84.00"))
        self.assertEqual(Decimal(row["gross_profit"]), Decimal("240.00"))


class OpeningBalanceBucketTests(_Base):
    """L-034: شريحة الرصيد الافتتاحي بعمره لا 90+ دائمًا."""

    def test_recent_opening_balance_is_current_not_over_90(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل افتتاحي", opening_balance=Decimal("5000")
        )
        result = ar_aging(self.company, datetime.date.today())
        self.assertEqual(Decimal(result["buckets"]["current"]), Decimal("5000.00"))
        self.assertEqual(Decimal(result["buckets"]["over_90"]), Decimal("0.00"))
        row = [c for c in result["customers"] if c["customer_id"] == customer.pk][0]
        self.assertEqual(Decimal(row["current"]), Decimal("5000.00"))
        self.assertEqual(Decimal(row["overdue"]), Decimal("0.00"))

    def test_old_opening_balance_falls_in_over_90(self):
        # تاريخ قيد الافتتاحي هو تاريخ سريان الرصيد (M-001 + L-034): افتتاحي
        # مؤرخ قبل ١٢٠ يومًا يقع في 90+ ومتأخر، بخلاف افتتاحي اليوم.
        old = datetime.date.today() - datetime.timedelta(days=120)
        customer = create_customer_with_opening(
            company=self.company, name="عميل قديم", opening_balance=Decimal("5000"), opening_date=old
        )
        result = ar_aging(self.company, datetime.date.today())
        row = [c for c in result["customers"] if c["customer_id"] == customer.pk][0]
        self.assertEqual(Decimal(row["over_90"]), Decimal("5000.00"))
        self.assertEqual(Decimal(row["overdue"]), Decimal("5000.00"))


class InsuranceClaimReceivableTests(_Base):
    """M-086: حصة التأمين ذمة فقط بعد تقديم المطالبة."""

    def _gl(self, code):
        """رصيد الحساب من سطور القيود الفعّالة — المرجع الذي يقاس عليه التقرير."""
        from accounting.services import effective_journal_lines

        qs = effective_journal_lines(self.company).filter(account__code=code)
        total = sum((line.debit - line.credit for line in qs), Decimal("0"))
        return total

    def _visit_invoice(self, insurance_share, claim_submitted=None):
        from hr.models import Employee
        from medical.models import InsuranceClaim, Patient, Visit, VisitInvoice

        # قيد حقيقي بسطور: 1100 حصة المريض + 1120 حصة التأمين مقابل 4000.
        # بلا سطور لا يوجد رصيد 1120 يُقاس عليه، فتصير المطابقة شكلية.
        from accounting.models import JournalLine
        from accounting.services import get_or_create_account

        entry = JournalEntry.objects.create(
            company=self.company,
            number=f"JE-{JournalEntry.objects.count() + 1}",
            entry_date=datetime.date(2026, 3, 1),
            status=JournalEntry.Status.POSTED,
            description="فاتورة زيارة",
        )
        insurance = Decimal(insurance_share)
        patient_share = Decimal("1000") - insurance
        for code, debit, credit in (
            ("1100", patient_share, Decimal("0")),
            ("1120", insurance, Decimal("0")),
            ("4000", Decimal("0"), Decimal("1000")),
        ):
            JournalLine.objects.create(
                entry=entry,
                account=get_or_create_account(self.company, code),
                debit=debit,
                credit=credit,
                description="فاتورة زيارة",
            )
        patient = Patient.objects.create(company=self.company, name="مريض", insurance_company="شركة تأمين")
        doctor = Employee.objects.create(
            company=self.company,
            code="DOC-1",
            full_name_ar="د. تجربة",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
        )
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=patient,
            doctor=doctor,
            visit_date=datetime.date(2026, 3, 1),
            status=Visit.Status.BILLED,
        )
        invoice = VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=datetime.date(2026, 3, 1),
            total_amount=Decimal("1000"),
            patient_share=Decimal("1000") - Decimal(insurance_share),
            insurance_share=Decimal(insurance_share),
            journal_entry=entry,
            status=VisitInvoice.Status.POSTED,
        )
        if claim_submitted is not None:
            InsuranceClaim.objects.create(
                company=self.company,
                invoice=invoice,
                insurance_company="شركة تأمين",
                claimed_amount=Decimal(insurance_share),
                status=InsuranceClaim.Status.SUBMITTED,
                submitted_date=claim_submitted,
            )
        return invoice

    def test_insurance_share_without_claim_ties_to_ledger_and_is_not_overdue(self):
        """قبل المطالبة: الحصة تبقى على 1120 فتدخل الأعمار (تطابق الدفتر)،

        ولا تُعدّ متأخرة لأن الشركة لم تصبح مدينة بها بعد (M-086).
        """
        self._visit_invoice("600")
        result = medical_receivables_aging(self.company, datetime.date(2026, 3, 20))
        # المطابقة بالدفتر: نفس أرقام JournalLine لا أرقامًا متسقة مع نفسها.
        self.assertEqual(Decimal(result["insurance_total"]), self._gl("1120"))
        self.assertEqual(Decimal(result["patient_total"]), self._gl("1100"))
        self.assertEqual(Decimal(result["insurance_total"]), Decimal("600.00"))
        self.assertEqual(Decimal(result["patient_total"]), Decimal("400.00"))
        self.assertEqual(Decimal(result["total"]), Decimal("1000.00"))
        self.assertEqual(Decimal(result["pending_claims"]), Decimal("600.00"))
        # ذمة قائمة (تظهر باسم الشركة) لكن غير متأخرة قبل تقديم المطالبة.
        self.assertEqual(len(result["insurers"]), 1)
        self.assertEqual(Decimal(result["insurers"][0]["total"]), Decimal("600.00"))
        self.assertEqual(Decimal(result["insurers"][0]["overdue"]), Decimal("0.00"))
        # المتأخر الكلي = حصة المريض وحدها (400)؛ حصة التأمين غير متأخرة بعد.
        self.assertEqual(Decimal(result["overdue"]), Decimal("400.00"))

    def test_insurance_share_after_claim_ages_from_submission_date(self):
        self._visit_invoice("600", claim_submitted=datetime.date(2026, 3, 15))
        result = medical_receivables_aging(self.company, datetime.date(2026, 3, 20))
        self.assertEqual(Decimal(result["insurance_total"]), self._gl("1120"))
        self.assertEqual(Decimal(result["patient_total"]), self._gl("1100"))
        self.assertEqual(Decimal(result["pending_claims"]), Decimal("0.00"))
        self.assertEqual(Decimal(result["insurance_total"]), Decimal("600.00"))
        self.assertEqual(Decimal(result["buckets"]["1_30"]), Decimal("1000.00"))
