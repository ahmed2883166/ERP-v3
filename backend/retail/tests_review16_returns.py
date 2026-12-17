"""مراجعة 2026-12-13 — القسم الخامس/أولًا، البند 3:
مرتجع بيع لعميل مختلف أو لمنتج غير موجود في الفاتورة الأصلية.

المرتجع يمسّ ذمم العميل والمخزون والقيد، فبلا فحص العميل والمنتج
يُخصم من ذمة عميل لم يبع له أحد ويعود منتج لم يُبع على الفاتورة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.services import get_account, post_journal
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine, Stock
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company


class SalesReturnCustomerAndProductGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer_a = create_customer_with_opening(company=cls.company, name="عميل أ", opening_balance=0)
        cls.customer_b = create_customer_with_opening(company=cls.company, name="عميل ب", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مباع",
            sku="SOLD-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.other_product = Product.objects.create(
            company=cls.company,
            name="صنف لم يُبع",
            sku="NEVER-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("90"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.today = datetime.date.today()
        cls._receive(cls, cls.product, "10", "50")
        cls._receive(cls, cls.other_product, "10", "40")
        cls.invoice = cls._posted_invoice(
            cls,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.customer_a.refresh_from_db()
        self.customer_b.refresh_from_db()
        self.other_product.refresh_from_db()
        self.product.refresh_from_db()

    def _receive(self, product, quantity, unit_cost):
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id=f"recv-{product.sku}-{quantity}",
        )
        value = Decimal(quantity) * Decimal(unit_cost)
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="استلام مخزون",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": value, "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": value},
            ],
            created_by=self.user,
        )

    def _posted_invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer_a,
            number="INV-R16",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def _gl(self, code):
        return JournalLine.objects.filter(
            entry__company=self.company, account=get_account(self.company, code)
        ).aggregate(net=Sum("debit") - Sum("credit"))["net"] or Decimal("0")

    def _return_body(self, **overrides):
        line = self.invoice.lines.get()
        body = {
            "branch": self.branch.pk,
            "customer": self.customer_b.pk,
            "sales_invoice": self.invoice.pk,
            "return_date": str(self.today),
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": line.pk,
                    "quantity": "1",
                    "unit_price": "100",
                    "tax_rate": "0",
                }
            ],
        }
        body.update(overrides)
        return body

    def test_return_for_another_customer_is_rejected_at_service(self):
        line = self.invoice.lines.get()
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer_b,
            sales_invoice=self.invoice,
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=line,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receivable_before = self._gl("1100")
        with self.assertRaises(ValueError):
            post_sales_return(ret, created_by=self.user)
        # لا ترحيل ولا حركة على ذمة عميل آخر.
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)
        self.assertEqual(self._gl("1100"), receivable_before)

    def test_return_for_another_customer_is_rejected_by_api(self):
        response = self.client.post("/api/retail/returns/", self._return_body(), format="json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_return_line_product_not_in_invoice_is_rejected(self):
        # بند غير مرتبط ببند الفاتورة أصلاً: منتج لم يُبع على هذه الفاتورة.
        body = self._return_body()
        body["lines"] = [
            {
                "product": self.other_product.pk,
                "quantity": "1",
                "unit_price": "90",
                "tax_rate": "0",
            }
        ]
        response = self.client.post("/api/retail/returns/", body, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(SalesReturn.objects.filter(company=self.company).count(), 0)

    def test_return_of_product_without_invoice_link_is_rejected(self):
        # مرتجع مرتبط بفاتورة لكن بنده بلا ربط: المنتج ليس في الفاتورة.
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer_a,
            sales_invoice=self.invoice,
            return_date=self.today,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.other_product,
            quantity=Decimal("1"),
            unit_price=Decimal("90"),
            tax_rate=Decimal("0"),
        )
        stock_before = Stock.objects.get(branch=self.branch, product=self.other_product).quantity
        with self.assertRaises(ValueError):
            post_sales_return(ret, created_by=self.user)
        self.assertEqual(Stock.objects.get(branch=self.branch, product=self.other_product).quantity, stock_before)

    def test_matching_customer_return_still_posts(self):
        # الحارس لا يمنع المرتجع السليم.
        response = self.client.post(
            "/api/retail/returns/", self._return_body(customer=self.customer_a.pk), format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        ret = SalesReturn.objects.get(pk=response.data["id"])
        post_sales_return(ret, created_by=self.user)
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
