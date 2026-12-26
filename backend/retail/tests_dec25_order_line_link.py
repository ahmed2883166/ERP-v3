"""بند #378 — ربط سطر فاتورة البيع بسطر أمر البيع، وتحرير الحجز على الرابط.

قبل الإصلاح: `_release_order_invoiced` كان يطابق **بالمنتج**، فأمر فيه
الصنف نفسه على سطرين (أو مسودة أُضيف لها بند يدوي بنفس الصنف) كان
تحرير حجزه يصيب السطر الأول دائمًا — فيبقى السطر الحقيقي محجوزًا أبدًا
ويُفوتر الآخر مرتين. بعد الإصلاح: كل سطر فاتورة يعرف سطر أمره
(`sales_order_line`)، والتحرير يمشي على الرابط، ومطابقة المنتج تبقى
للسطور القديمة التي لا رابط لها فقط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.services import create_customer_with_opening
from audit.services import log_action
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesOrder, SalesOrderLine
from retail.services import convert_order_to_invoice
from retail.tests import make_company


class OrderLineLinkTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل رابط", opening_balance=0)
        self.today = datetime.date.today()
        # صنف واحد على سطرين: هذا هو الشرط الذي كانت المطابقة بالمنتج تفشل فيه.
        self.product = Product.objects.create(
            company=self.company,
            name="صنف مكرر",
            sku="LINK-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.order = SalesOrder.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="SO-LINK-1",
            order_date=self.today,
            status=SalesOrder.Status.CONFIRMED,
        )
        self.line_a = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.line_b = SalesOrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=Decimal("5"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _convert(self, quantities):
        return convert_order_to_invoice(self.order, created_by=self.user, line_quantities=quantities)

    def _invoiced(self, line):
        line.refresh_from_db()
        return line.invoiced_quantity

    def test_conversion_links_the_invoice_line_to_its_order_line(self):
        # الفاتورة لا تحمل الصنف نفسه مرتين (uniq_invoice_product)، فكل
        # تحويل يحمل سطر أمر واحدًا هنا — والرابط هو ما يُثبت أي سطر.
        invoice = self._convert({self.line_b.pk: "2"})
        line = invoice.lines.get()
        self.assertEqual(line.sales_order_line_id, self.line_b.pk)

    def test_deleting_draft_releases_the_linked_line_only(self):
        # فاتورتان على نفس الصنف من سطرين مختلفين: تحرير فاتورة السطر الثاني
        # كان يخصم من السطر الأول لأن المطابقة بالمنتج تبدأ به.
        self._convert({self.line_a.pk: "4"})
        second = self._convert({self.line_b.pk: "3"})
        self.assertEqual(self._invoiced(self.line_a), Decimal("4"))
        self.assertEqual(self._invoiced(self.line_b), Decimal("3"))

        resp = self.client.delete(f"/api/retail/invoices/{second.pk}/?company={self.company.pk}")
        self.assertIn(resp.status_code, (200, 204), resp.content)
        self.assertEqual(self._invoiced(self.line_a), Decimal("4"))
        self.assertEqual(self._invoiced(self.line_b), Decimal("0"))

    def test_legacy_line_without_link_still_releases_by_product(self):
        # سطور ما قبل الهجرة بلا رابط: المطابقة بالمنتج تبقى تعمل لها.
        self.line_a.invoiced_quantity = Decimal("3")
        self.line_a.save(update_fields=["invoiced_quantity"])
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_order=self.order,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            created_by=self.user,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("3"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.assertIsNone(invoice.lines.get().sales_order_line_id)
        # فاتورة تحويل حقيقية تحمل حدث إنشاء بمصدر الأمر في سجل التدقيق؛ هو
        # الدليل الذي يفرّقها عن فاتورة رأسها مربوط بالأمر وسطورها يدوية
        # (تلك لا تثبت أنها استهلكت حجزًا، فلا يجوز تحرير حجزها).
        log_action(
            user=self.user,
            company=self.company,
            branch=self.branch,
            action="create",
            resource_type="sales_invoice",
            object_id=invoice.pk,
            details={"source": "sales_order", "order": self.order.number},
        )
        resp = self.client.delete(f"/api/retail/invoices/{invoice.pk}/?company={self.company.pk}")
        self.assertIn(resp.status_code, (200, 204), resp.content)
        self.assertEqual(self._invoiced(self.line_a), Decimal("0"))

    def test_editing_draft_quantity_moves_the_reservation(self):
        invoice = self._convert({self.line_a.pk: "4"})
        self.assertEqual(self._invoiced(self.line_a), Decimal("4"))
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice.pk}/",
            {
                "lines": [
                    {"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"},
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # الحجز يتبع الكمية الجديدة لا القديمة، ويبقى مربوطًا بسطر الأمر نفسه.
        self.assertEqual(self._invoiced(self.line_a), Decimal("2"))
        self.assertEqual(self._invoiced(self.line_b), Decimal("0"))
        line = SalesInvoice.objects.get(pk=invoice.pk).lines.get()
        self.assertEqual(line.sales_order_line_id, self.line_a.pk)

        resp = self.client.delete(f"/api/retail/invoices/{invoice.pk}/?company={self.company.pk}")
        self.assertIn(resp.status_code, (200, 204), resp.content)
        self.assertEqual(self._invoiced(self.line_a), Decimal("0"))
