"""تخصيص سلفة مريض على فاتورة زيارة بعملة أجنبية (قرار ٢٦ كانون الأول ٢٠٢٦).

قبل التعديل: `_post_patient_advance_allocation` كان يرفض أي فاتورة سعرها ≠ ١،
و`consume_patient_advances_on_invoice` يتخطى الفواتير الأجنبية — فيبقى المريض
مدينًا بالفاتورة وسلفته مفتوحة في 2145 في الوقت نفسه، وفرق الصرف بلا مسار.

بعد التعديل: قيد التخصيص بالأجنبي (مدين 2145 / دائن 1100 بالمبلغ وبالأجنبي)،
وأي فرق بين النقد والقيمة الدفترية يُرحَّل في قيد مستقل بالعملة الأساسية على
4710/5710، وعكس التخصيص يعكس القيدين معًا. لا ضريبة على سلف المرضى: الخدمات
الطبية للإنسان معفاة، فالضريبة — إن وُجدت — على الصنف/الخدمة في الفاتورة لا
على السلفة.
"""

from decimal import Decimal

from core.models import Currency
from medical.models import PatientAdvance, PatientAdvanceAllocation, VisitInvoice
from medical.services import (
    allocate_patient_advance,
    create_patient_advance,
    patient_outstanding,
    reverse_patient_advance_allocation,
)
from medical.tests import MedicalBase


def gl_balance(company, code):
    """رصيد حساب بالدفتر: مدين − دائن."""
    from accounting.models import JournalLine

    # كل السطور (الأصل + العكس): القيد المعكوس تبقى سطوره في الدفتر، واستبعاده
    # بالحالة يجعل العكس يُعدّ مرتين في الاتجاه الآخر.
    rows = JournalLine.objects.filter(entry__company=company, account__code=code)
    debit = sum((row.debit for row in rows), Decimal("0"))
    credit = sum((row.credit for row in rows), Decimal("0"))
    return debit - credit


class PatientAdvanceFxAllocationTests(MedicalBase):
    def _foreign_invoice(self, fee="500", rate="50"):
        """فاتورة زيارة بعملة أجنبية: 500$ تأمين 70٪ ⇒ نصيب المريض 150$ = 7,500 أساسي."""
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee=fee)
        currency = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")
        VisitInvoice.objects.filter(pk=invoice["id"]).update(currency=currency, exchange_rate=Decimal(rate))
        return self._post_invoice(invoice["id"])

    # ١) سلفة بالجنيه على فاتورة أجنبية: الأجنبي يُقفل، والفرق لا يعلق في 2145.
    def test_egp_advance_allocates_to_a_foreign_invoice(self):
        posted = self._foreign_invoice()
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("7500.00"))

        advance = create_patient_advance(
            company=self.company,
            branch=self.branch,
            patient=invoice.visit.patient,
            treasury_account=self.cash,
            amount=Decimal("7500"),
            advance_date=self.today,
            created_by=self.user,
        )
        allocation = allocate_patient_advance(
            advance, invoice=invoice, amount=Decimal("7500"), allocation_date=self.today, created_by=self.user
        )

        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "2145"), Decimal("0.00"))
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))
        # الأجنبي المسدد = 7,500 ÷ 50 = 150$، والقيد متوازن بالأجنبي.
        self.assertEqual(allocation.settled_fc, Decimal("150.00"))
        self.assertEqual(allocation.settled_base, Decimal("7500.00"))
        entry = allocation.journal_entry
        self.assertEqual(entry.currency_id, invoice.currency_id)
        lines = list(entry.lines.all())
        self.assertEqual(sum(line.debit_fc for line in lines), Decimal("150.00"))
        self.assertEqual(sum(line.credit_fc for line in lines), Decimal("150.00"))
        self.assertEqual(
            sum(line.debit for line in lines),
            sum(line.credit for line in lines),
        )

    # ٢) الاستهلاك التلقائي عند ترحيل الفاتورة يعمل على الأجنبي كذلك.
    def test_auto_consumption_runs_on_a_foreign_invoice(self):
        visit = self._make_visit()
        invoice_row = self._make_invoice(visit["id"], fee="500")
        currency = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")
        VisitInvoice.objects.filter(pk=invoice_row["id"]).update(currency=currency, exchange_rate=Decimal("50"))
        invoice = VisitInvoice.objects.get(pk=invoice_row["id"])

        advance = create_patient_advance(
            company=self.company,
            branch=self.branch,
            patient=invoice.visit.patient,
            treasury_account=self.cash,
            amount=Decimal("7500"),
            advance_date=self.today,
            created_by=self.user,
        )
        self._post_invoice(invoice_row["id"])

        invoice.refresh_from_db()
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))
        allocations = PatientAdvanceAllocation.objects.filter(advance=advance, reversed=False)
        self.assertEqual(allocations.count(), 1)
        self.assertEqual(allocations.first().settled_fc, Decimal("150.00"))

    # ٣) عكس التخصيص يعكس القيدين ويعيد الالتزام والذمة.
    def test_reversing_the_allocation_restores_both_sides(self):
        posted = self._foreign_invoice()
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        advance = create_patient_advance(
            company=self.company,
            branch=self.branch,
            patient=invoice.visit.patient,
            treasury_account=self.cash,
            amount=Decimal("7500"),
            advance_date=self.today,
            created_by=self.user,
        )
        allocation = allocate_patient_advance(
            advance, invoice=invoice, amount=Decimal("7500"), allocation_date=self.today, created_by=self.user
        )

        reverse_patient_advance_allocation(allocation, created_by=self.user)

        allocation.refresh_from_db()
        advance.refresh_from_db()
        self.assertTrue(allocation.reversed)
        self.assertEqual(gl_balance(self.company, "2145"), Decimal("-7500.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("7500.00"))
        self.assertEqual(advance.allocated_amount, Decimal("0.00"))
        # مستحق الفاتورة بوحدة عملة الفاتورة: 150$ (لا 7,500 أساسي).
        self.assertEqual(patient_outstanding(invoice), Decimal("150.00"))

    # ٤) فاتورة بالجنيه: التخصيص كما كان بلا حقول عملة.
    def test_local_invoice_allocation_is_unchanged(self):
        visit = self._make_visit()
        invoice_row = self._make_invoice(visit["id"], fee="500")
        posted = self._post_invoice(invoice_row["id"])
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        base = patient_outstanding(invoice)

        advance = create_patient_advance(
            company=self.company,
            branch=self.branch,
            patient=invoice.visit.patient,
            treasury_account=self.cash,
            amount=base,
            advance_date=self.today,
            created_by=self.user,
        )
        allocation = allocate_patient_advance(
            advance, invoice=invoice, amount=base, allocation_date=self.today, created_by=self.user
        )

        self.assertIsNone(allocation.settled_fc)
        # القيد المحلي بعملة الشركة الأساسية (post_journal افتراضه عملة الشركة).
        self.assertEqual(allocation.journal_entry.currency_id, self.company.currency_id)
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "2145"), Decimal("0.00"))
        self.assertEqual(patient_outstanding(invoice), Decimal("0.00"))
        self.assertEqual(PatientAdvance.objects.filter(pk=advance.pk).count(), 1)
