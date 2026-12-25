"""رسالة رفض المرتجع على بند خدمة: الكمية قبل القيمة (مراجعة ١٦/١٢/٢٠٢٦).

سطر الخدمة في الفاتورة كميته وحدات ومبلغه كلي. سقفه سقف **قيمة** لا كمية
(M-094: خدمة قيمتها ٥٠٠ تُردّ ٣٠٠ ثم ٢٠٠، وسقف الكمية كان يمنع الثاني).
لكن حين يتجاوز المرتجع الكمية المباعة **والقيمة** معًا، كانت الرسالة تتكلم
عن القيمة وحدها — والمستخدم يرجّع كمية فيقرأ سببًا لا يخص ما فعله.

السلوك لم يتغيّر: نفس الرفض ونفس السقف. الرسالة تقود بالكمية حين تكون
الكمية متجاوزة أيضًا، وتبقى رسالة قيمة خالصة حين تكون الكمية سليمة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company


class ServiceLineRefusalMessageTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.service = Product.objects.create(
            company=self.company,
            name="خدمة نقل",
            sku="SVC-MSG-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SI-SVC-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        self.invoice_line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.service,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        self.invoice = invoice

    def _return(self, number, qty, price):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=self.invoice,
            return_date=self.today,
            number=number,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.service,
            invoice_line=self.invoice_line,
            quantity=Decimal(qty),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
        )
        return ret

    def test_quantity_message_leads_when_quantity_and_value_both_exceeded(self):
        # ٦ مرحّلة: ٦٠٠ قيمة و٦ كمية. الثاني ٦: ١٢ > ١٠ كمية، و١٢٠٠ > ١٠٠٠ قيمة.
        post_sales_return(self._return("SR-MSG-1", "6", "100"), created_by=self.user, branch=self.branch)
        second = self._return("SR-MSG-2", "6", "100")
        with self.assertRaisesMessage(ValueError, "تتجاوز الكمية المباعة") as ctx:
            post_sales_return(second, created_by=self.user, branch=self.branch)
        message = str(ctx.exception)
        # الكمية أولًا، والقيمة تبقى مذكورة في نفس الرسالة.
        self.assertLess(message.index("الكمية المباعة"), message.index("قيمة البند المباع"))
        self.assertIn("12", message)
        self.assertIn("1200", message)
        second.refresh_from_db()
        self.assertEqual(second.status, SalesReturn.Status.DRAFT)

    def test_value_only_message_when_quantity_is_within_sold(self):
        # ٨٠٠ قيمة و٢ كمية، ثم ٦٠٠ قيمة و٢ كمية: الكمية ٤ ≤ ١٠، القيمة ١٤٠٠ > ١٠٠٠.
        post_sales_return(self._return("SR-MSG-3", "2", "400"), created_by=self.user, branch=self.branch)
        second = self._return("SR-MSG-4", "2", "300")
        with self.assertRaisesMessage(ValueError, "تتجاوز قيمة البند المباع") as ctx:
            post_sales_return(second, created_by=self.user, branch=self.branch)
        self.assertNotIn("الكمية المباعة", str(ctx.exception))
