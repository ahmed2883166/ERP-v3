"""M-088 — حجز أمر البيع في الفوترة الجزئية: الإلغاء والخصم والربط (٢٦ ديسمبر ٢٠٢٦).

ثلاثة عيوب محاسبية في الشجرة الحالية (قبل هذا الإصلاح):

1. إلغاء فاتورة تحويل **معتمدة** كان يترك كمية بند الأمر محجوزة أبدًا: لا
   فاتورة تُرحَّل ولا حجز يُحرَّر، فلا تُفوتر بقية الكمية ولا يصير الأمر
   «مفوترًا» كاملًا. الحذف (للمسودة) والعكس (للمرحّلة) كانا يحرّران، والإلغاء
   وحده لا.
2. خصم البند كان يُوزَّع بالتناسب في كل فاتورة على حدة: مليم واحد على كمية
   موزّعة على ثلاث فواتير كان يُقرَّب إلى صفر في كل واحدة، فيضيع الخصم ولا
   يظهر في أي فاتورة ويبقى إجمالي الفواتير أعلى من إجمالي الأمر.
3. تحرير الحجز كان يطابق المنتج في سطور بلا رابط، فحذف فاتورة يدوية رأسها
   مربوط بالأمر كان يحرّر حجز فاتورة تحويل أخرى ⇒ نفس الكمية تُفوتر مرتين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from audit.services import log_action
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesOrder, SalesOrderLine
from retail.services import (
    approve_sales_invoice,
    post_sales_invoice,
    cancel_approved_sales_invoice,
    compute_order_totals,
    convert_order_to_invoice,
    delete_sales_invoice_draft,
    submit_sales_invoice,
)
from retail.tests import make_approver, make_company


def scenario(cls):
    cls.company, cls.branch, cls.user = make_company()
    cls.approver = make_approver(cls.company, cls.branch)
    cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
    cls.product = Product.objects.create(
        company=cls.company,
        name="صنف",
        sku="ORD-01",
        sale_price=Decimal("1"),
        purchase_price=Decimal("0.20"),
    )
    receive_stock(
        company=cls.company,
        branch=cls.branch,
        product=cls.product,
        quantity=Decimal("10"),
        unit_cost=Decimal("0.20"),
        source_type="test",
        source_id="order-stock",
    )
    cls.order = SalesOrder.objects.create(
        company=cls.company,
        branch=cls.branch,
        customer=cls.customer,
        number="SO-01",
        order_date=datetime.date.today(),
        status=SalesOrder.Status.CONFIRMED,
        discount_total=Decimal("0.01"),
    )
    cls.line = SalesOrderLine.objects.create(
        order=cls.order,
        product=cls.product,
        quantity=Decimal("3"),
        unit_price=Decimal("1"),
        discount_amount=Decimal("0.01"),
    )
    compute_order_totals(cls.order)
    cls.order.save()


class PartialOrderReservationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        scenario(cls)

    def _convert(self, qty="1"):
        return convert_order_to_invoice(self.order, created_by=self.user, line_quantities={self.line.pk: Decimal(qty)})

    def _approve(self, invoice):
        submit_sales_invoice(invoice, user=self.user)
        return approve_sales_invoice(invoice, user=self.approver)

    def _manual_draft(self, status=SalesInvoice.Status.DRAFT):
        """فاتورة رأسها مربوط بالأمر وسطرها يدوي (بلا رابط بند أمر)."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_order=self.order,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=status,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=self.product, quantity=Decimal("1"), unit_price=Decimal("1")
        )
        return invoice

    def test_cancel_approved_conversion_releases_reservation(self):
        invoice = self._convert("1")
        self._approve(invoice)
        cancel_approved_sales_invoice(invoice, user=self.approver, reason="اختبار الإلغاء")
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("0"))
        # الكمية المحرّرة تُفوتر من جديد، ولا قيد محاسبي من الإلغاء.
        self.assertEqual(self._convert("1").lines.get().quantity, Decimal("1"))
        self.assertFalse(AuditLog.objects.filter(company=self.company, resource_type="sales_order").exists())

    def test_cancel_twice_is_refused_and_does_not_release_twice(self):
        first = self._convert("1")
        second = self._convert("1")
        self._approve(first)
        cancel_approved_sales_invoice(first, user=self.approver, reason="إلغاء")
        with self.assertRaises(ValueError):
            cancel_approved_sales_invoice(first, user=self.approver, reason="مرة ثانية")
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("1"))
        self.assertEqual(second.status, SalesInvoice.Status.DRAFT)

    def test_three_partial_conversions_conserve_line_and_document_discount(self):
        invoices = [self._convert() for _ in range(3)]
        rows = [(inv.discount_total, inv.lines.get().discount_amount) for inv in invoices]
        # خصم البند مليم واحد على ٣ وحدات: يُعطى مرة واحدة، لا يضيع ولا يتكرر.
        self.assertEqual(sum(row[1] for row in rows), Decimal("0.01"))
        # خصم المستند كذلك.
        self.assertEqual(sum(row[0] for row in rows), Decimal("0.01"))
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("3"))

    def test_manual_draft_delete_does_not_release_conversion_reservation(self):
        self._convert("2")
        manual = self._manual_draft()
        delete_sales_invoice_draft(manual, created_by=self.user)
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("2"))
        self.assertEqual(self._convert("1").lines.get().quantity, Decimal("1"))

    def test_manual_invoice_cancel_does_not_release_conversion_reservation(self):
        self._convert("2")
        manual = self._manual_draft(status=SalesInvoice.Status.APPROVED)
        cancel_approved_sales_invoice(manual, user=self.approver, reason="ربط يدوي")
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("2"))

    def test_manual_draft_delete_reports_warning_and_logs_it(self):
        self._convert("2")
        manual = self._manual_draft()
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.delete(f"/api/retail/invoices/{manual.pk}/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("لم يُحرَّر", response.data["order_reservation_warning"])
        warning = AuditLog.objects.get(
            company=self.company,
            resource_type="sales_order",
            object_id=self.order.pk,
            action=AuditLog.Action.WARN,
        )
        self.assertEqual(warning.details["invoice_id"], manual.pk)
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("2"))

    def test_legacy_conversion_without_link_still_releases(self):
        """فاتورة تحويل سبقت هجرة 0081 (بلا رابط): سجل التدقيق يثبت التحويل."""
        legacy = self._manual_draft()
        log_action(
            user=self.user,
            company=self.company,
            branch=self.branch,
            action="create",
            resource_type="sales_invoice",
            object_id=legacy.pk,
            details={"source": "sales_order", "order": self.order.number},
        )
        self.line.invoiced_quantity = Decimal("1")
        self.line.save(update_fields=["invoiced_quantity"])
        delete_sales_invoice_draft(legacy, created_by=self.user)
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("0"))

    def test_reverse_response_carries_the_unreleased_reservation_warning(self):
        """مسار العكس هو أكثر مسار يحرّر حجز فاتورة مرحّلة — التحذير لازم يوصل منه."""
        self._convert("1")
        manual = self._manual_draft()
        submit_sales_invoice(manual, user=self.user)
        approve_sales_invoice(manual, user=self.approver)
        post_sales_invoice(manual, created_by=self.approver)
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.post(f"/api/retail/invoices/{manual.pk}/reverse/", {"reason": "اختبار العكس"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("لم يُحرَّر", response.data["order_reservation_warning"])
        self.line.refresh_from_db()
        self.assertEqual(self.line.invoiced_quantity, Decimal("1"))
