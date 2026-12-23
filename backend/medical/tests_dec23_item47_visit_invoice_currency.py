"""بند ٤٧ — فاتورة الزيارة بلا عملة (٢٣ ديسمبر).

قبل الإصلاح: `VisitInvoice` بلا `currency`/`exchange_rate`، فزيارة بعملة
أجنبية لا تُسجَّل أصلًا، والقيد يُرحَّل بمبالغ العملة الأجنبية كأنها أساسية.

بعد الإصلاح: مبالغ الفاتورة بعملة الوثيقة، والقيد والذمم (1100/1120)
بالأساسي بسعر صرف الفاتورة، وفرق الصرف المحقق عند التحصيل على 4710/5710.
"""

from decimal import Decimal

from core.models import Currency
from medical.models import VisitInvoice
from medical.services import collect_visit_payment, patient_outstanding
from medical.tests import MedicalBase


def gl_balance(company, code):
    """رصيد حساب بالدفتر: مدين − دائن."""
    from accounting.models import JournalLine

    rows = JournalLine.objects.filter(
        entry__company=company,
        entry__status="POSTED",
        account__code=code,
    )
    debit = sum((row.debit for row in rows), Decimal("0"))
    credit = sum((row.credit for row in rows), Decimal("0"))
    return debit - credit


class VisitInvoiceCurrencyTests(MedicalBase):
    def _foreign_invoice(self, fee="500", rate="50"):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee=fee)
        currency = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")
        VisitInvoice.objects.filter(pk=invoice["id"]).update(currency=currency, exchange_rate=Decimal(rate))
        return self._post_invoice(invoice["id"])

    def test_foreign_invoice_posts_base_amounts_at_invoice_rate(self):
        posted = self._foreign_invoice()
        row = VisitInvoice.objects.get(pk=posted["id"])
        # المبالغ على الوثيقة بعملة الفاتورة (500 دولار، تأمين 70% = 350).
        self.assertEqual(row.total_amount, Decimal("500"))
        self.assertEqual(row.insurance_share, Decimal("350"))
        self.assertEqual(row.patient_share, Decimal("150"))
        # والقيد بالأساسي بسعر 50: إيراد 25,000، ذمة المريض 7,500، التأمين 17,500.
        self.assertEqual(gl_balance(self.company, "4310"), Decimal("-25000.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("7500.00"))
        self.assertEqual(gl_balance(self.company, "1120"), Decimal("17500.00"))
        lines = list(row.journal_entry.lines.all())
        self.assertEqual(
            sum((line.debit for line in lines), Decimal("0")),
            sum((line.credit for line in lines), Decimal("0")),
        )

    def test_collection_books_realized_fx_gain_and_closes_receivable(self):
        posted = self._foreign_invoice()
        row = VisitInvoice.objects.get(pk=posted["id"])
        # المريض سدّد 150 دولار بسعر 52 (دخل 7,800) والذمة سُجّلت بسعر 50 (7,500).
        payment = collect_visit_payment(
            company=self.company,
            branch=self.branch,
            invoice=row,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal("150"),
            kind="PATIENT",
            exchange_rate=Decimal("52"),
            user=self.user,
        )
        self.assertEqual(payment.base_amount, Decimal("7800.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "4710"), Decimal("-300.00"))
        self.assertEqual(patient_outstanding(row), Decimal("0.00"))

    def test_base_currency_invoice_unchanged(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        posted = self._post_invoice(invoice["id"])
        row = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(row.patient_share, Decimal("90"))
        self.assertEqual(row.insurance_share, Decimal("210"))
        self.assertEqual(gl_balance(self.company, "4310"), Decimal("-300.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("90.00"))
        self.assertEqual(gl_balance(self.company, "1120"), Decimal("210.00"))
        self.assertEqual(gl_balance(self.company, "4710"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "5710"), Decimal("0.00"))
