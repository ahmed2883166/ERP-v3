"""مراجعة ١٨ ديسمبر — دفعة الخدمي ٢ (M-099 · M-103 · M-106 · M-098).

كل اختبار يثبت عيبًا قبل الإصلاح ويمرّ بعده:

- M-099: فاتورة خدمة مبنية من أمر/دورة آجلة كان يُقبل تغيير طريقة دفعها
  أو حساب تحصيلها أو خصم منبعها رغم تجميد باقي شروطها.
- M-103: تقرير الخدمة لم يكن يرسل عدد الفواتير لكل عقد/عميل، فعمود
  «فواتير» في الشاشة يظهر صفرًا دائمًا.
- M-106: لا سقف لساعات الفني — ١٠٠ ساعة بدل ١٠ تُفوتر بلا تنبيه.
- M-098: بنود الإضافة/الخصم المرنة تدخل فاتورة الخدمة ولا تدخل تقريرها.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from retail.models import SalesInvoice, SalesInvoiceAdjustmentItem

from .tests import ServicesBase


class LinkedInvoiceTermsTests(ServicesBase):
    """M-099 — الشروط المالية للفاتورة المرتبطة مجمّدة بالكامل."""

    def _draft_service_invoice(self):
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_payment_method_change_on_linked_service_invoice_is_refused(self):
        invoice_id = self._draft_service_invoice()
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice_id}/",
            {"payment_method": SalesInvoice.PaymentMethod.CASH},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_wht_change_on_linked_service_invoice_is_allowed(self):
        """خصم المنبع يتحدد من بيانات المورّد على الفاتورة لا من البوليصة.

        قاعدة مراجعة ١٦/١٢ (`test_withholding_rate_still_settable_before_posting`):
        تجميده على فاتورة مرتبطة بمستند كان يمنع تعديله المشروع.
        """
        invoice_id = self._draft_service_invoice()
        resp = self.client.patch(
            f"/api/retail/invoices/{invoice_id}/",
            {"wht_rate": "5"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["wht_rate"]), Decimal("5"))


class ReportInvoiceCountTests(ServicesBase):
    """M-103 — عدد الفواتير في تقرير الخدمة ليس صفرًا دائمًا."""

    def test_revenue_by_contract_reports_invoice_count(self):
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.post_sales_invoice(resp.data["id"])

        report = self.client.get("/api/services/reports/")
        self.assertEqual(report.status_code, 200, report.content)
        rows = report.data["revenue_by_customer"]
        self.assertTrue(rows, report.data)
        self.assertEqual(rows[0]["invoices"], 1, rows)
        self.assertEqual(Decimal(rows[0]["revenue"]), Decimal("500.00"))


class TechnicianHoursCapTests(ServicesBase):
    """M-106 — سقف معقول لساعات التنفيذ."""

    def test_absurd_hours_are_refused(self):
        order = self.make_order(
            amount="0",
            hourly_rate="100",
            order_date=str(self.today - datetime.timedelta(days=5)),
        )
        self.client.post(
            f"/api/services/orders/{order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        # ٥ أيام × ٢٤ ساعة = ١٢٠ ساعة سقفًا؛ ١٠٠٠ ساعة خطأ إدخال واضح.
        resp = self.client.post(
            f"/api/services/orders/{order['id']}/complete/",
            {"actual_hours": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_normal_hours_still_pass(self):
        order = self.make_order(amount="0", hourly_rate="100")
        done = self.run_order_to_done(order["id"], actual_hours="6")
        self.assertEqual(done["status"], "DONE")
        self.assertEqual(done["service_charge"], "600.00")


class ReportAdjustmentsTests(ServicesBase):
    """M-098 — بنود الإضافة/الخصم تدخل الفاتورة والتقرير معًا."""

    def test_default_customer_adjustment_reaches_the_report(self):
        SalesInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="تحميل خدمة توصيل",
            kind=SalesInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=SalesInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("100"),
            account=get_account(self.company, "4200"),
            apply_by_default=True,
            is_active=True,
        )
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.subtotal, Decimal("600.00"))
        self.post_sales_invoice(invoice_id)

        report = self.client.get("/api/services/reports/")
        self.assertEqual(report.status_code, 200, report.content)
        self.assertEqual(Decimal(report.data["invoice_adjustments_total"]), Decimal("100.00"))
        self.assertEqual(Decimal(report.data["total_revenue"]), Decimal("600.00"))
        # الفاتورة والتقرير يتفقان — لا فرق ١٠٠ بينهما.
        invoice.refresh_from_db()
        self.assertEqual(Decimal(report.data["total_revenue"]), invoice.subtotal)
