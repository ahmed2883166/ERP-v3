"""بند ٤ و٥ (عالٍ) — الشيك الأجنبي المؤجل: وارد لا يعترف بفرق العملة، وصادر لا يُسجَّل.

من التقرير النهائي (7 أنشطة، رأس a186f2c3):
- بند ٤: فاتورة 1,000$ بسعر 30 (1100 = 30,000) وشيك وارد مؤجل 31,000.
  المتوقع 1100 صفر وربح محقق 1,000 في 4710. الفعلي 1100 = −1,000 دائن
  شبحي و4710 صفر حتى بعد التحصيل.
- بند ٥: شيك صادر أجنبي مؤجل مقابل فاتورة شراء متبقٍّ عليها 2,000 USD،
  بمبلغ محلي 62,000 و`amount_fc=2000` — كان يُرفض «المبلغ الأجنبي
  المسدد (2066.67) يتجاوز المتبقي (2000)» لأن المحلي يُعاد تحويله بسعر
  مختلف، لأن `_plan_allocations` تُسقط `amount_fc`.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque
from cheques.services import create_cheque
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from treasury.models import TreasuryAccount

# تواريخ نسبية: الشيك المؤجل يشترط استحقاقًا اليوم أو بعده.
PAY_DAY = datetime.date.today()
RATE_DAY = PAY_DAY - datetime.timedelta(days=40)


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class ForeignPostDatedChequeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        # سعر التسجيل 30 — ويبقى هو الفعّال يوم السداد إلا لو أضاف الاختبار سعرًا.
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=RATE_DAY, rate=Decimal("30"))
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك أجنبي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("500000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أجنبي",
            sku="FX-CHQ",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1000"),
            cost_method="FIFO",
            is_service=True,
        )

    def _sales_invoice(self, customer, amount_fc="1000"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="SI-FX-CHQ",
            invoice_date=RATE_DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("30"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(amount_fc),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    # ————— بند ٤ —————

    def test_foreign_post_dated_receipt_recognizes_realized_gain(self):
        # سعر التحصيل 31 (الشيك 31,000 لفاتورة 1,000$ مسجلة بسعر 30).
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=PAY_DAY, rate=Decimal("31"))
        customer = create_customer_with_opening(company=self.company, name="عميل تصدير", opening_balance=0)
        invoice = self._sales_invoice(customer)
        self.assertEqual(invoice.total, Decimal("30000.00"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("30000.00"))

        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-FX-IN",
            bank_name="بنك مصر",
            amount=Decimal("31000"),
            issue_date=PAY_DAY,
            due_date=PAY_DAY + datetime.timedelta(days=20),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "31000", "amount_fc": "1000"}],
        )
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)

        # 1100 يُقفل بقيمته الدفترية (30,000) والفرق المحقق 1,000 في 4710.
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0.00"))
        # ربح محقق = دائن 4710 (رصيد مدين-دائن سالب).
        self.assertEqual(gl_balance(self.company, "4710"), Decimal("-1000.00"))
        self.assertEqual(gl_balance(self.company, "1125"), Decimal("31000.00"))

    # ————— بند ٥ —————

    def test_foreign_post_dated_issued_cheque_is_accepted(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد أجنبي", opening_balance=0)
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            number="P-FX-CHQ",
            invoice_date=RATE_DAY,
            currency=self.usd,
            exchange_rate=Decimal("30"),
            total=Decimal("2000"),
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("2000"),
            unit_cost=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()

        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-FX-OUT",
            bank_name="بنك مصر",
            amount=Decimal("62000"),
            issue_date=PAY_DAY,
            due_date=PAY_DAY + datetime.timedelta(days=20),
            supplier=supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "62000", "amount_fc": "2000"}],
        )
        # قبل الإصلاح: ValueError «المبلغ الأجنبي المسدد (2066.67) يتجاوز المتبقي (2000)».
        # قبل الإصلاح كان `create_cheque` نفسه يرفع:
        # «المبلغ الأجنبي المسدد (2066.67) يتجاوز المتبقي (2000)».
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        self.assertIsNotNone(cheque.post_dated_interim_entry_id)
        self.assertEqual(gl_balance(self.company, "2000"), Decimal("0.00"))
