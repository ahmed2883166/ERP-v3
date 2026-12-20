"""مراجعة ١٨ ديسمبر — دفعة الخدمي ١ (بنود في الموديول، بلا هجرة).

كل اختبار هنا يثبت عيبًا في الكود قبل الإصلاح ويمرّ بعده:

- M-097: إيراد الخدمة كان يُرحَّل على 4000 (إيرادات المبيعات) لا 4100،
  وبنود الخدمة بلا كود ضريبي فتظهر في تفصيلة الإقرار تحت «بدون كود».
- M-102: `billable_amount` في الـAPI كان يستبعد أجرة الساعات لأمر تحت
  اشتراك شهري بلا مبلغ ثابت، بينما الفاتورة الدورية تُفوترها فعلًا.
- M-105: مسودة فاتورة الخدمة تُخرج الأمر من «منفذ غير مفوتر» قبل أي
  إيراد، فيختفي من إقفال الشهر بين المسودة والترحيل.
- M-100: تاريخ فاتورة الخدمة كان يُقبل في المستقبل أو قبل إنجاز الأمر.
- MH-010: تاريخ حركة المخزون كان يوم الصرف الفعلي (اليوم) بينما القيد
  بتاريخ الصرف المُدخل، فيختلف تاريخ الحركة عن تاريخ القيد.
- L-042: تغيير الفني أو «خارج نطاق الاشتراك» بعد الإنجاز كان يمرّ بلا أثر
  في سجل التدقيق.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalLine
from audit.models import AuditLog
from hr.models import Employee
from retail.models import SalesInvoice, StockMovement
from tax.models import TaxCode
from tax.services import vat_by_code

from .tests import ServicesBase


class ServiceRevenueAccountAndTaxCodeTests(ServicesBase):
    """M-097 — حساب إيراد الخدمة وكود الضريبة في تفصيلة الإقرار."""

    def test_service_revenue_posts_to_services_account_4100(self):
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_sales_invoice(invoice_id)
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        credits = {}
        for line in JournalLine.objects.filter(entry=invoice.journal_entry):
            credits[line.account.code] = credits.get(line.account.code, Decimal("0")) + line.credit
        self.assertEqual(credits.get("4100"), Decimal("500.00"), credits)
        self.assertFalse(credits.get("4000"), credits)

    def test_service_line_carries_tax_code_in_vat_breakdown(self):
        TaxCode.objects.create(
            company=self.company,
            code="VAT14",
            name="ضريبة عامة 14%",
            rate=Decimal("14"),
            category=TaxCode.Category.GENERAL,
            is_active=True,
        )
        order = self.make_order(amount="1000", tax_rate="14")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_sales_invoice(invoice_id)

        breakdown = vat_by_code(self.company, self.today, self.today)["output"]["rows"]
        coded = [row for row in breakdown if row["code"]]
        uncoded = [row for row in breakdown if not row["code"]]
        self.assertEqual(len(coded), 1, breakdown)
        self.assertEqual(coded[0]["code"], "VAT14")
        self.assertEqual(Decimal(coded[0]["base"]), Decimal("1000.00"))
        self.assertEqual(Decimal(coded[0]["tax"]), Decimal("140.00"))
        self.assertFalse([row for row in uncoded if Decimal(row["base"]) != 0], breakdown)


class BillableAmountApiTests(ServicesBase):
    """M-102 — المبلغ القابل للفوترة في الـAPI يطابق الفوترة الفعلية."""

    def _monthly_contract(self):
        contract = self.make_contract(
            title="اشتراك شهري",
            billing_mode="MONTHLY",
            price="1000",
            hourly_rate="100",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        return contract

    def test_hourly_order_under_subscription_reports_billable_hours(self):
        contract = self._monthly_contract()
        order = self.make_order(contract=contract["id"], amount="0", hourly_rate="100")
        self.run_order_to_done(order["id"], actual_hours="3")
        resp = self.client.get(f"/api/services/orders/{order['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["service_charge"], "300.00")
        # الفاتورة الدورية تُفوتر أجرة الساعات صراحةً (order.amount = 0)،
        # فالـAPI يجب أن يقول 300 لا صفرًا.
        self.assertEqual(resp.data["billable_amount"], "300.00")

    def test_fixed_amount_under_subscription_stays_covered(self):
        contract = self._monthly_contract()
        order = self.make_order(contract=contract["id"], amount="400")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.get(f"/api/services/orders/{order['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        # المبلغ الثابت تحت الاشتراك مغطى بالاشتراك (قرار ١٦/١٢) — لا يُفوتر.
        self.assertEqual(resp.data["billable_amount"], "0.00")

    def test_outside_subscription_amount_is_billable(self):
        contract = self._monthly_contract()
        order = self.make_order(
            contract=contract["id"],
            amount="400",
            bill_outside_subscription=True,
        )
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.get(f"/api/services/orders/{order['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["billable_amount"], "400.00")


class DraftInvoiceVisibilityTests(ServicesBase):
    """M-105 — مسودة فاتورة الخدمة لا تُخفي الأمر من تقرير غير المفوتر."""

    def test_draft_service_invoice_keeps_order_visible_until_posted(self):
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]

        report = self.client.get("/api/services/reports/")
        self.assertEqual(report.status_code, 200, report.content)
        rows = {row["id"]: row for row in report.data["unbilled_done"]}
        self.assertIn(order["id"], rows)
        self.assertEqual(rows[order["id"]]["invoice_status"], "DRAFT")
        self.assertEqual(Decimal(report.data["unbilled_total"]), Decimal("500.00"))
        self.assertEqual(Decimal(report.data["total_revenue"]), Decimal("0.00"))

        self.post_sales_invoice(invoice_id)
        report = self.client.get("/api/services/reports/")
        rows = {row["id"]: row for row in report.data["unbilled_done"]}
        self.assertNotIn(order["id"], rows)
        self.assertEqual(Decimal(report.data["unbilled_total"]), Decimal("0.00"))
        self.assertEqual(Decimal(report.data["total_revenue"]), Decimal("500.00"))


class InvoiceDatePolicyTests(ServicesBase):
    """M-100 — سياسة واحدة لتاريخ فاتورة الخدمة."""

    def _done_order(self):
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        return order

    def test_future_invoice_date_is_refused(self):
        order = self._done_order()
        future = self.today + datetime.timedelta(days=5)
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(future)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_invoice_date_before_completion_is_refused(self):
        order = self._done_order()
        before = self.today - datetime.timedelta(days=3)
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(before)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_cycle_invoice_date_before_period_is_refused(self):
        contract = self.make_contract(
            title="اشتراك",
            billing_mode="MONTHLY",
            price="1000",
            start_date=str(self.today.replace(day=1)),
        )
        self.activate_contract(contract["id"])
        before = self.today.replace(day=1) - datetime.timedelta(days=3)
        resp = self.client.post(
            f"/api/services/contracts/{contract['id']}/generate-cycle/",
            {"period": str(self.today), "invoice_date": str(before)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class MaterialIssueDateTests(ServicesBase):
    """MH-010 — تاريخ حركة المخزون يطابق تاريخ قيد الصرف."""

    def test_backdated_issue_moves_stock_on_the_issue_date(self):
        product = self.make_product()
        order = self.make_order(amount="500", tax_rate="0")
        self.add_material(order["id"], product, quantity="2")
        self.client.post(
            f"/api/services/orders/{order['id']}/assign/", {"technician": self.technician.pk}, format="json"
        )
        self.client.post(f"/api/services/orders/{order['id']}/start/", {}, format="json")
        issue_date = self.today - datetime.timedelta(days=10)
        resp = self.client.post(
            f"/api/services/orders/{order['id']}/consume-materials/",
            {"issue_date": str(issue_date)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        movement = StockMovement.objects.get(
            company=self.company, product=product, kind=StockMovement.Kind.SERVICE_ISSUE
        )
        self.assertEqual(movement.movement_date, issue_date)
        from accounting.models import JournalEntry

        entry = JournalEntry.objects.get(source_type="service_material_issue")
        self.assertEqual(entry.entry_date, issue_date)


class DoneOrderChangeAuditTests(ServicesBase):
    """L-042 — تغيير الفني أو نطاق الفوترة بعد الإنجاز يُسجَّل أثره."""

    def test_technician_change_after_completion_is_audited(self):
        second = Employee.objects.create(
            company=self.company,
            code="TECH-2",
            full_name_ar="فني ثانٍ",
            branch=self.branch,
            hire_date=datetime.date.today(),
            status="active",
        )
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.patch(
            f"/api/services/orders/{order['id']}/",
            {"technician": second.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(
            AuditLog.objects.filter(
                resource_type="service_order",
                object_id=str(order["id"]),
                details__event="technician_change",
            ).exists(),
            list(AuditLog.objects.filter(resource_type="service_order").values("action", "details")),
        )

    def test_billing_scope_flip_after_completion_is_audited(self):
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.patch(
            f"/api/services/orders/{order['id']}/",
            {"bill_outside_subscription": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(
            AuditLog.objects.filter(
                resource_type="service_order",
                object_id=str(order["id"]),
                details__event="billing_scope_change",
            ).exists(),
            list(AuditLog.objects.filter(resource_type="service_order").values("action", "details")),
        )
