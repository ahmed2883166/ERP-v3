"""L-017: نسبة الخصم تُخفَّف ببنود الإضافة وتُقرَّب لأسفل فيمرّ خصم فوق الحد.

العيب على الكود (`approvals/services.py`):
- المقام كان `subtotal_fc + خصم البنود`، و`subtotal_fc` يشمل بنود
  الإضافة/الخصم المرنة. بند إضافة يكبر المقام فيُخفّض النسبة: فاتورة
  بنودها 1,000 وخصمها 200 (20%) مع بند إضافة 500 كانت تُحسب
  200/1,200 = 16.67% فتمرّ تحت حد 15%... بل تحت 18% أيضًا.
- النسبة كانت تُقرَّب لأقرب قرشين: خصم 15.004% يصبح 15.00% فيمرّ عند
  حد 15% بالضبط.

الإصلاح: المقام إجمالي البنود قبل أي خصم وبلا بنود الإضافة، والنسبة
تُقرَّب **لأعلى** (ROUND_CEILING) فلا تُخفّض نسبة تجاوزت الحد ولو بكسر.

ملاحظة نطاق: «تجزئة فواتير بلا تجميع» — السياسة على مستوى المستند
الواحد بناًء على تصميم الاعتماد الحالي (طلب اعتماد على مستند)، وتجميع
الخصومات بين مستندات مختلفة ميزة مستقلة لا إصلاح عيب هنا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from approvals.models import DiscountApprovalPolicy
from approvals.services import (
    check_discount_policy,
    invoice_discount_components,
    invoice_gross_before_discount,
    sales_invoice_discount,
)
from partners.services import create_customer_with_opening
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceAdjustmentItem,
    SalesInvoiceLine,
)
from retail.tests import make_company


class DiscountPercentageIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="DISC-1", sale_price=Decimal("100"), cost_method="FIFO"
        )

    def _invoice(self, *, quantity="10", price="100", line_discount="0", header="0"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            discount_total=Decimal(header),
            discount_total_fc=Decimal(header),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
            discount_amount=Decimal(line_discount),
            line_total=(Decimal(quantity) * Decimal(price) - Decimal(line_discount)),
        )
        invoice.subtotal = Decimal(quantity) * Decimal(price) - Decimal(line_discount)
        invoice.subtotal_fc = invoice.subtotal
        invoice.save(update_fields=["subtotal", "subtotal_fc"])
        return invoice

    def _addition(self, invoice, amount):
        item = SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="تحميل إضافي",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=SalesInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal(str(amount)),
            account=get_account(self.company, "4000"),
            apply_by_default=False,
            is_active=True,
        )
        invoice.adjustments.create(
            invoice=invoice,
            item=item,
            name="تحميل إضافي",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            amount=Decimal(str(amount)),
            account=get_account(self.company, "4000"),
        )
        # compute_invoice_totals يجمع البنود في الإجمالي الفرعي.
        invoice.subtotal = (invoice.subtotal or Decimal("0")) + Decimal(str(amount))
        invoice.subtotal_fc = invoice.subtotal
        invoice.save(update_fields=["subtotal", "subtotal_fc"])

    def test_gross_before_discount_counts_line_header_and_manual_discounts(self):
        """خصم بند + خصم مستند + فرق سعر يدوي مع بعض: الإجمالي قبل الخصم 1000 لا 950."""
        invoice = self._invoice(quantity="10", price="90", line_discount="50", header="30")
        invoice.manual_price_discount = Decimal("100")  # 10 قطع × (100 كتالوج − 90 بيع)
        invoice.subtotal = Decimal("850")  # 900 − 50 خصم بند
        invoice.subtotal_fc = invoice.subtotal
        invoice.discount_total = Decimal("30")
        invoice.save(update_fields=["manual_price_discount", "subtotal", "subtotal_fc", "discount_total"])

        gross_fc, discount_fc = invoice_discount_components(invoice)

        self.assertEqual(gross_fc, Decimal("1000"))  # 10 × 100 كتالوج
        self.assertEqual(discount_fc, Decimal("180"))  # 50 + 30 + 100
        self.assertEqual(invoice_gross_before_discount(invoice), Decimal("1000.00"))
        pct, amount = sales_invoice_discount(invoice)
        self.assertEqual(pct, Decimal("18.00"))
        self.assertEqual(amount, Decimal("180.00"))

    def test_addition_line_does_not_dilute_the_discount_percentage(self):
        """خصم ٢٠% مع بند إضافة: النسبة تفضل ٢٠% لا ١٦.٦٧%."""
        invoice = self._invoice(line_discount="200")
        self._addition(invoice, "500")

        pct, amount = sales_invoice_discount(invoice)

        self.assertEqual(pct, Decimal("20.00"))
        self.assertEqual(amount, Decimal("200.00"))
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("18"), is_active=True
        )
        blocked, _reason = check_discount_policy(self.company, "SALES_INVOICE", pct, amount)
        self.assertTrue(blocked, "بند الإضافة كان يخفي خصمًا فوق الحد")

    def test_percentage_rounds_up_so_a_hair_over_the_cap_is_caught(self):
        """١٥.٠٠٤% تُقرَّب لأعلى ١٥.٠١% فتُرفض عند حد ١٥% — لا تُقرَّب لأسفل."""
        invoice = self._invoice(line_discount="150.04")

        pct, _amount = sales_invoice_discount(invoice)

        self.assertEqual(pct, Decimal("15.01"))
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("15"), is_active=True
        )
        blocked, _reason = check_discount_policy(self.company, "SALES_INVOICE", pct, Decimal("150.04"))
        self.assertTrue(blocked)

    def test_discount_exactly_at_the_cap_still_passes(self):
        """١٥% بالظبط لا تُرفض — التقريب لأعلى لا يخلق تجاوزًا من لا شيء."""
        invoice = self._invoice(line_discount="150")

        pct, amount = sales_invoice_discount(invoice)

        self.assertEqual(pct, Decimal("15.00"))
        DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("15"), is_active=True
        )
        blocked, _reason = check_discount_policy(self.company, "SALES_INVOICE", pct, amount)
        self.assertFalse(blocked)
