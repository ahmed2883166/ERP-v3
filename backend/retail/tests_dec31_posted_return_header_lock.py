"""٣١ ديسمبر — رأس مرتجع البيع المرحّل مقفل.

كان `SalesReturnSerializer.update` يمنع تعديل **البنود** فقط، فرأس المرتجع
المرحّل (العميل، الفاتورة الأصلية، حساب رد المبلغ، التاريخ) كان يُعدَّل بعد أن
أثّر المرتجع في المخزون والدفاتر: قيد عكس البيع وضريبته، رد النقد من الخزينة،
وخصم ذمة العميل. فيتغيّر المستند الذي يقرأه المحاسب بينما القيد والحركة
يبقيان على الحالة القديمة — كشف العميل لا يطابق مستنده.

بعد الإصلاح: كل حقل في رأس المرتجع المرحّل له أثر محاسبي أو مستندي مقفل
(العميل، الفاتورة الأصلية، حساب رد المبلغ، التاريخ، القائمة، الفرع، والبنود)
والتصحيح بعكس المرتجع وإنشاء غيره. الملاحظات تبقى مكتوبة على المستند المرحّل
لأنها لا تدخل في قيد ولا حركة. المسودة تبقى قابلة للتعديل كاملةً.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesReturn
from retail.tests import make_company
from warehouses.models import Warehouse

TODAY = datetime.date.today()
TOMORROW = TODAY + datetime.timedelta(days=1)


class PostedSalesReturnHeaderLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مرتجع", opening_balance=0)
        cls.other_customer = create_customer_with_opening(company=cls.company, name="عميل آخر", opening_balance=0)
        cls.warehouse = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="RH", name="مخزن", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مرتجع",
            sku="RH-P",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="seed-rh",
            warehouse=cls.warehouse,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _posted_invoice(self, quantity="4", customer=None):
        customer = customer or self.customer
        body = {
            "branch": self.branch.pk,
            "customer": customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(TODAY),
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        created = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        posted = self.client.post(f"/api/retail/invoices/{created.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=created.data["id"])

    def _return_via_api(self, invoice, quantity="1", notes=None):
        """مرتجع مسودة من شاشة المرتجع نفسها (نفس حمولة الواجهة)."""
        invoice_line = invoice.lines.first()
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "sales_invoice": invoice.pk,
            "return_date": str(TODAY),
            "notes": notes,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice_line.pk,
                    "quantity": quantity,
                    "unit_price": "100",
                    "tax_rate": "0",
                }
            ],
        }
        created = self.client.post("/api/retail/returns/", body, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        return SalesReturn.objects.get(pk=created.data["id"])

    def _posted_return(self, invoice):
        sales_return = self._return_via_api(invoice)
        posted = self.client.post(f"/api/retail/returns/{sales_return.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.status, SalesReturn.Status.POSTED)
        self.assertIsNotNone(sales_return.journal_entry_id)
        return sales_return

    def test_posted_return_customer_cannot_change(self):
        # التغيير الذي يفتحه الثغر فعلًا: عميل آخر **وفاتورته** معًا، فيمرّ
        # من فحص تطابق العميل/الفاتورة ويُعيد كتابة مستند مرحّل على ذمة غير
        # ذمته — بينما القيد والحركة بقيَا على العميل الأول.
        invoice = self._posted_invoice()
        other_invoice = self._posted_invoice(customer=self.other_customer)
        sales_return = self._posted_return(invoice)
        journal_id = sales_return.journal_entry_id

        response = self.client.patch(
            f"/api/retail/returns/{sales_return.pk}/",
            {"customer": self.other_customer.pk, "sales_invoice": other_invoice.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400, response.content)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.customer_id, self.customer.pk)
        self.assertEqual(sales_return.sales_invoice_id, invoice.pk)
        self.assertEqual(sales_return.journal_entry_id, journal_id)

    def test_posted_return_date_and_treasury_cannot_change(self):
        invoice = self._posted_invoice()
        sales_return = self._posted_return(invoice)

        for body in ({"return_date": str(TOMORROW)}, {"sales_invoice": None}):
            response = self.client.patch(f"/api/retail/returns/{sales_return.pk}/", body, format="json")
            self.assertEqual(response.status_code, 400, f"{body}: {response.content}")

        sales_return.refresh_from_db()
        self.assertEqual(sales_return.return_date, TODAY)
        self.assertEqual(sales_return.sales_invoice_id, invoice.pk)

    def test_posted_return_notes_still_editable(self):
        # الملاحظات لا تدخل في قيد ولا حركة: تبقى مكتوبة على المستند بعد
        # الترحيل، فلا يُقفل المستند على المستخدم في غير ما يمسّ الحسابات.
        invoice = self._posted_invoice()
        sales_return = self._posted_return(invoice)
        journal_id = sales_return.journal_entry_id

        response = self.client.patch(
            f"/api/retail/returns/{sales_return.pk}/", {"notes": "مرجع الرد: عيب صناعة"}, format="json"
        )

        self.assertEqual(response.status_code, 200, response.content)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.notes, "مرجع الرد: عيب صناعة")
        self.assertEqual(sales_return.status, SalesReturn.Status.POSTED)
        self.assertEqual(sales_return.journal_entry_id, journal_id)

    def test_reversed_return_header_cannot_change(self):
        invoice = self._posted_invoice()
        sales_return = self._posted_return(invoice)
        reversed_response = self.client.post(f"/api/retail/returns/{sales_return.pk}/reverse/", {}, format="json")
        self.assertEqual(reversed_response.status_code, 200, reversed_response.content)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.status, SalesReturn.Status.REVERSED)

        response = self.client.patch(
            f"/api/retail/returns/{sales_return.pk}/", {"customer": self.other_customer.pk}, format="json"
        )

        self.assertEqual(response.status_code, 400, response.content)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.customer_id, self.customer.pk)

    def test_draft_return_notes_still_editable(self):
        invoice = self._posted_invoice()
        sales_return = self._return_via_api(invoice)

        response = self.client.patch(
            f"/api/retail/returns/{sales_return.pk}/", {"notes": "سبب الرد: عيب صناعة"}, format="json"
        )

        self.assertEqual(response.status_code, 200, response.content)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.notes, "سبب الرد: عيب صناعة")
        self.assertEqual(sales_return.status, SalesReturn.Status.DRAFT)
