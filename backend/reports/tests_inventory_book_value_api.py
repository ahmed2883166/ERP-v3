"""مطابقة قيمة المخزون مع 1200 يجب أن تكون مرئية من الـAPI (بند ٢٠٥).

`inventory_book_value_reconciliation` كانت مكتوبة ومختبَرة لكن بلا أي
مستدعٍ في البرنامج: لا مسار ولا شاشة. فأي فرق بين قيمة صفوف المخزون
ورصيد حساب المخزون 1200 — حركة رُحّلت على الحساب بلا تحديث قيمة الصف،
أو العكس — كان موجودًا في الكود ولا يراه أحد.

هنا يثبت أن الفرق يظهر على المسار: صفر قبل القيد اليدوي، و٣٠٠٠ بعد قيد
مدين على 1200 بلا حركة مخزون مقابلة، مع تعليم الفرع كحاجة لمراجعة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product
from retail.tests import make_company
from warehouses.models import Warehouse


class InventoryBookValueApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.today = datetime.date.today()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مطابقة",
            sku="IBV-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("90"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="IBV", name="مخزن المطابقة", is_default=True
        )
        invoice = PurchaseInvoice.objects.create(
            company=cls.company, branch=cls.branch, supplier=cls.supplier, invoice_date=cls.today
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice, product=cls.product, quantity=Decimal("10"), unit_cost=Decimal("50"), tax_rate=Decimal("0")
        )
        post_purchase_invoice(invoice, cls.user)
        cls.client_api = APIClient()
        cls.client_api.force_authenticate(user=cls.user)

    def _report(self):
        response = self.client_api.get("/api/reports/inventory-book-value/")
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response.json()

    def test_endpoint_is_reachable(self):
        payload = self._report()
        self.assertEqual(payload["inventory_book_value"], "500.00")
        self.assertEqual(payload["gl_1200_balance"], "500.00")
        self.assertEqual(payload["difference"], "0.00")
        self.assertEqual(payload["rows_needing_review"], 0)
        self.assertEqual(len(payload["branches"]), 1)
        self.assertEqual(payload["branches"][0]["branch_id"], self.branch.pk)

    def test_manual_1200_entry_without_stock_shows_as_difference(self):
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد يدوي على حساب المخزون بلا حركة مخزون",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        payload = self._report()
        self.assertEqual(payload["inventory_book_value"], "500.00")
        self.assertEqual(payload["gl_1200_balance"], "3500.00")
        self.assertEqual(payload["difference"], "-3000.00")
        self.assertEqual(payload["rows_needing_review"], 1)
        row = payload["branches"][0]
        self.assertTrue(row["needs_review"])
        self.assertEqual(row["difference"], "-3000.00")
