"""إعادة تقييم تاريخية: تسويات/مرتجعات بعد as_of_date لا تتسرب للمعاينة.

فاتورة بيع وشراء بعملة أجنبية في يونيو، معاينة إعادة تقييم في
30 يونيو، ثم تحصيل/دفع جزئي (ومرتجع) في يوليو: معاينة يونيو —
المتبقي والفرق — يجب أن تبقى كما كانت قبل تسويات يوليو تمامًا،
بينما الخرائط بلا تاريخ (السلوك الحالي) ترى أثر يوليو.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import get_or_create_currency
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PaymentAllocation, PurchaseInvoice, PurchaseReturn, SupplierPayment
from purchasing.services import purchase_invoice_payment_map
from retail.models import CustomerReceipt, ReceiptAllocation, SalesInvoice, SalesReturn
from retail.services import sales_invoice_payment_map
from treasury.models import TreasuryAccount

from .models import ExchangeRate
from .services import invoice_revaluation_preview
from .tests import make_company

JUNE_1 = datetime.date(2026, 6, 1)
JUNE_30 = datetime.date(2026, 6, 30)
JULY_15 = datetime.date(2026, 7, 15)


class RevaluationAsOfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=JUNE_1, rate=Decimal("40"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=JUNE_30, rate=Decimal("50"))
        # بيع 100$ @40 = 4000، شراء 200$ @40 = 8000 — كلاهما 1 يونيو.
        self.sales = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="S-USD-JUN",
            invoice_date=JUNE_1,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("4000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("100"),
        )
        self.purchase = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="P-USD-JUN",
            invoice_date=JUNE_1,
            status=PurchaseInvoice.Status.POSTED,
            total=Decimal("8000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("200"),
        )

    def _june_preview(self):
        return invoice_revaluation_preview(self.company, self.usd, JUNE_30)

    def _assert_june_numbers(self, preview):
        by_kind = {d["invoice_kind"]: d for d in preview["details"]}
        # بيع: 100$ متبقية × 50 = 5000 مقابل دفتري 4000 → +1000.
        self.assertEqual(by_kind["SALES"]["remaining_fc"], "100.00")
        self.assertEqual(by_kind["SALES"]["remaining_base_original"], "4000.00")
        self.assertEqual(by_kind["SALES"]["carrying_base"], "4000.00")
        self.assertEqual(by_kind["SALES"]["difference"], "1000.00")
        # شراء: 200$ متبقية × 50 = 10000 مقابل دفتري 8000 → +2000.
        self.assertEqual(by_kind["PURCHASE"]["remaining_fc"], "200.00")
        self.assertEqual(by_kind["PURCHASE"]["remaining_base_original"], "8000.00")
        self.assertEqual(by_kind["PURCHASE"]["carrying_base"], "8000.00")
        self.assertEqual(by_kind["PURCHASE"]["difference"], "2000.00")

    def test_july_pool_settlements_and_returns_do_not_leak_into_june_preview(self):
        before = self._june_preview()
        self._assert_june_numbers(before)

        # يوليو: تحصيل جزئي 2000 (تجمع FIFO بلا تخصيص) + مرتجع بيع
        # 1000، ودفع جزئي 4000 (تجمع) + مرتجع شراء 2000.
        CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            number="R-JUL",
            receipt_date=JULY_15,
            amount=Decimal("2000"),
        )
        SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.sales,
            number="SR-JUL",
            return_date=JULY_15,
            status=SalesReturn.Status.POSTED,
            total=Decimal("1000"),
        )
        SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            number="PAY-JUL",
            payment_date=JULY_15,
            amount=Decimal("4000"),
        )
        PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=self.purchase,
            number="PR-JUL",
            return_date=JULY_15,
            status=PurchaseReturn.Status.POSTED,
            total=Decimal("2000"),
        )

        after = self._june_preview()
        self.assertEqual(after, before)
        self._assert_june_numbers(after)

        # الخرائط حتى 30 يونيو: المتبقي الكامل؛ وبلا تاريخ (السلوك
        # الحالي) ترى أثر يوليو — فالاختبار ليس فارغًا.
        self.assertEqual(
            sales_invoice_payment_map(self.company, [self.sales], as_of_date=JUNE_30)[self.sales.pk][
                "remaining_amount"
            ],
            Decimal("4000"),
        )
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [self.purchase], as_of_date=JUNE_30)[self.purchase.pk][
                "remaining_amount"
            ],
            Decimal("8000"),
        )
        self.assertEqual(
            sales_invoice_payment_map(self.company, [self.sales])[self.sales.pk]["remaining_amount"],
            Decimal("1000"),  # 4000 − مرتجع 1000 − تحصيل 2000
        )
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [self.purchase])[self.purchase.pk]["remaining_amount"],
            Decimal("2000"),  # 8000 − مرتجع 2000 − دفع 4000
        )

    def test_july_allocated_settlements_do_not_leak_into_june_preview(self):
        before = self._june_preview()
        self._assert_june_numbers(before)

        # يوليو بتخصيصات مخزَّنة صريحة على الفاتورتين.
        receipt = CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            number="R-JUL-ALLOC",
            receipt_date=JULY_15,
            amount=Decimal("2000"),
        )
        ReceiptAllocation.objects.create(receipt=receipt, invoice=self.sales, amount=Decimal("2000"))
        payment = SupplierPayment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            number="PAY-JUL-ALLOC",
            payment_date=JULY_15,
            amount=Decimal("4000"),
        )
        PaymentAllocation.objects.create(payment=payment, invoice=self.purchase, amount=Decimal("4000"))

        after = self._june_preview()
        self.assertEqual(after, before)
        self._assert_june_numbers(after)

        self.assertEqual(
            sales_invoice_payment_map(self.company, [self.sales], as_of_date=JUNE_30)[self.sales.pk][
                "remaining_amount"
            ],
            Decimal("4000"),
        )
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [self.purchase], as_of_date=JUNE_30)[self.purchase.pk][
                "remaining_amount"
            ],
            Decimal("8000"),
        )
        # بلا تاريخ: التخصيصات تُحتسب كما كانت دائمًا.
        self.assertEqual(
            sales_invoice_payment_map(self.company, [self.sales])[self.sales.pk]["remaining_amount"],
            Decimal("2000"),
        )
        self.assertEqual(
            purchase_invoice_payment_map(self.company, [self.purchase])[self.purchase.pk]["remaining_amount"],
            Decimal("4000"),
        )
