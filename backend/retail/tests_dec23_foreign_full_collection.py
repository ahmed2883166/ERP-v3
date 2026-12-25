"""بند ١٦ (جرد ٢٣ ديسمبر) — تحصيل فاتورة أجنبية كاملة بزيادة فرق العملة.

فاتورة ١٠٠$ @40 = ٤٠٠٠، ثم إعادة تقييم @42 → الذمة ٤٢٠٠. العميل يحصّل
٤٢٠٠ كاملة: التوزيع التلقائي كان يأخذ المتبقي الأصلي (٤٠٠٠) ويترك ٢٠٠،
فيُسقط الشرط «مجموع التخصيصات = مبلغ الإيصال» التوزيع كله ويصير القبض
دفعة مقدمة والفاتورة تبقى مفتوحة رغم تحصيلها كاملة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from core.clock import today as clock_today
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from partners.services import create_customer_with_opening
from purchasing.models import PurchaseInvoice  # noqa: F401  (يضمن تحميل التطبيق قبل الحسابات)
from retail.costing import receive_stock
from retail.models import Product, ReceiptAllocation, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice, sales_invoice_payment_map
from retail.tests import make_company
from treasury.models import TreasuryAccount


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in rows), Decimal("0"))


class ForeignFullCollectionTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.day0 = clock_today() - datetime.timedelta(days=10)
        self.day1 = self.day0 + datetime.timedelta(days=1)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day0, rate=Decimal("40"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل دولار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="D23-FX-COLLECT",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )

    def _posted_usd_invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-D23-FX",
            invoice_date=self.day0,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            currency=self.usd,
            exchange_rate=Decimal("40"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        invoice.status = SalesInvoice.Status.APPROVED
        invoice.save(update_fields=["status"])
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.total, Decimal("4000.00"))
        return invoice

    def test_full_collection_above_original_remaining_settles_the_invoice(self):
        invoice = self._posted_usd_invoice()
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day1, rate=Decimal("42"))
        revalue_open_invoices(self.company, self.usd, self.day1, user=self.user)

        # العميل حصّل القيمة الدفترية كاملة (٤٢٠٠) بلا تخصيص يدوي.
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4200"),
            receipt_date=self.day1,
            created_by=self.user,
        )
        allocations = ReceiptAllocation.objects.filter(receipt=receipt)
        self.assertEqual(allocations.count(), 1)
        self.assertEqual(allocations.get().invoice_id, invoice.pk)
        self.assertEqual(allocations.get().amount, Decimal("4200.00"))
        self.assertEqual(
            sales_invoice_payment_map(self.company, [invoice]).get(invoice.pk, {}).get("remaining_amount"),
            Decimal("0.00"),
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        # لا دفعة مقدمة: المبلغ كله ذهب للفاتورة.
        self.assertEqual(gl(self.company, "2140"), Decimal("0"))

    def test_manual_allocation_without_foreign_amount_is_refused_with_guidance(self):
        invoice = self._posted_usd_invoice()
        day2 = self.day0 + datetime.timedelta(days=5)
        # بلا مبلغ أجنبي صريح يُشتق المبلغ الأجنبي من النقد ÷ سعر الصرف،
        # فيتجاوز متبقي الفاتورة بالأجنبي — والرسالة تسمّي المبلغ الأجنبي
        # المسدد بدل رفض مبهم.
        with self.assertRaisesMessage(ValueError, "المبلغ الأجنبي"):
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.cash,
                amount=Decimal("4200"),
                receipt_date=day2,
                created_by=self.user,
                allocations=[{"invoice": invoice.pk, "amount": Decimal("4200")}],
                manual_allocations=True,
            )

    def test_manual_allocation_with_foreign_amount_settles_the_invoice(self):
        invoice = self._posted_usd_invoice()
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day1, rate=Decimal("42"))
        revalue_open_invoices(self.company, self.usd, self.day1, user=self.user)
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("4200"),
            receipt_date=self.day1,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": Decimal("4200"), "amount_fc": Decimal("100")}],
            manual_allocations=True,
        )
        allocation = ReceiptAllocation.objects.get(receipt=receipt)
        self.assertEqual(allocation.amount, Decimal("4200.00"))
        self.assertEqual(allocation.amount_fc, Decimal("100.00"))
        self.assertEqual(
            sales_invoice_payment_map(self.company, [invoice]).get(invoice.pk, {}).get("remaining_amount"),
            Decimal("0.00"),
        )
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
