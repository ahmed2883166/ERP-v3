"""فرز ١٦ ديسمبر — إعادة إنتاج بنود المراجعة الباقية على main (ed7669d).

اختبارات إثبات فقط: كل اختبار يعبّر عن السلوك الصحيح المطلوب، فيفشل الآن
على main ويُفترض أن ينجح بعد الإصلاح. لا يعدّل كود إنتاج.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.services import get_account
from cash_commitments.models import CashCommitment
from cash_commitments.services import pay_commitment
from printing.documents import build_sales_invoice
from retail.models import Product, SalesInvoice, StockAdjustment, StockAdjustmentLine
from retail.services import post_stock_adjustment
from retail.tests import make_company
from treasury.models import TreasuryAccount


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()


class ServiceProductAdjustmentTests(Base):
    """بند ٢/٨ — تسوية مخزون على منتج خدمة تنشئ مخزونًا وقيد ١٢٠٠/٤٢٠٠."""

    def test_adjustment_on_service_product_is_rejected(self):
        product = Product.objects.create(
            company=self.company,
            name="خدمة استشارة",
            sku="SVC-TRIAGE-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
            is_service=True,
        )
        adjustment = StockAdjustment.objects.create(
            reason_kind=StockAdjustment.Reason.COUNT,
            company=self.company,
            branch=self.branch,
            adjustment_date=datetime.date(2026, 12, 16),
            created_by=self.user,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment,
            product=product,
            system_quantity=Decimal("0"),
            counted_quantity=Decimal("10"),
            unit_cost=Decimal("100"),
        )
        # المطلوب: رفض التسوية على منتج خدمة كالافتتاحي وإذن الاستلام.
        # الخدمة ترفض بـValueError مثل حارس السيريال في نفس الدالة (تُترجم 400 في الـview).
        with self.assertRaises(ValueError):
            post_stock_adjustment(adjustment, created_by=self.user)


class CancelledCommitmentPaymentTests(Base):
    """بند ٦/١ — دفع التزام نقدي ملغي يرحّل نقدية وقيدًا ويبقى ملغيًا."""

    def test_paying_cancelled_commitment_is_rejected(self):
        treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرز",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            currency=self.company.currency,
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        commitment = CashCommitment.objects.create(
            company=self.company,
            type=CashCommitment.Type.OTHER,
            title="إيجار ملغي",
            amount=Decimal("1234"),
            currency=self.company.currency,
            due_date=datetime.date(2026, 12, 20),
            payable_account=get_account(self.company, "2120"),
            status=CashCommitment.Status.CANCELLED,
            created_by=self.user,
        )
        # المطلوب: رفض دفع التزام ملغي قبل أي أثر على الخزينة والدفتر.
        with self.assertRaises(ValidationError):
            pay_commitment(
                commitment,
                amount=Decimal("1234"),
                treasury_account=treasury,
                created_by=self.user,
            )
        self.assertEqual(treasury.current_balance, Decimal("10000"))


class CashInvoicePrintTests(Base):
    """بند ٢/١٤ — طباعة فاتورة نقدية بلا عميل تنهار."""

    def test_printing_invoice_without_customer_does_not_crash(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=None,
            invoice_date=datetime.date(2026, 12, 16),
            currency=self.company.currency,
            created_by=self.user,
        )
        doc = build_sales_invoice(invoice, self.company, "a4")
        self.assertTrue(doc.get("meta"))
