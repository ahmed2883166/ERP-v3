"""أساس خصم المنبع للعميل يشمل بنود الإضافة/الخصم المرنة (بند 1/17).

الضريبة تُحسب على صافي البنود + البنود المرنة − خصم المستند، والتقرير
يعرض `subtotal − discount_total`، و`subtotal` المخزّن يشمل البنود المرنة
(compute_invoice_totals يضيفها) — الاختبار يثبّت التطابق بين الأساس
المعروض والمبلغ المخزّن.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceAdjustment, SalesInvoiceAdjustmentItem, SalesInvoiceLine
from retail.services import compute_invoice_totals
from tax.services import withholding_tax_report


class CustomerWhtBaseAdjustmentsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.adjustment_item = SalesInvoiceAdjustmentItem.objects.create(
            company=cls.company,
            customer=cls.customer,
            name="نقل",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=SalesInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("5000"),
            account=get_account(cls.company, "4100"),
        )

    def test_report_base_includes_flexible_addition(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-ADJ",
            invoice_date=datetime.date(2026, 1, 15),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            wht_rate=Decimal("1"),
            discount_total_fc=Decimal("900"),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=1, unit_price=Decimal("100000"), tax_rate=Decimal("0")
        )
        SalesInvoiceAdjustment.objects.create(
            invoice=invoice,
            item=self.adjustment_item,
            name="نقل",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            amount=Decimal("5000"),
            account=get_account(self.company, "4100"),
        )
        compute_invoice_totals(invoice)
        invoice.status = SalesInvoice.Status.POSTED
        invoice.save()

        # الأساس: 100,000 + 5,000 − 900 = 104,100، وخصم المنبع 1% = 1,041.
        self.assertEqual(invoice.subtotal, Decimal("105000.00"))
        self.assertEqual(invoice.wht_amount, Decimal("1041.00"))

        report = withholding_tax_report(self.company, datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
        row = report["customers"][0]
        self.assertEqual(Decimal(row["base"]), Decimal("104100.00"))
        self.assertEqual(Decimal(row["wht_amount"]), Decimal("1041.00"))
