"""M-104 — أعمار ذمم الخدمة وفلتر الفترة لغير المفوتر.

قبل الإصلاح: تقرير الخدمة يعرض الإيراد بالفترة فقط، و«غير المفوتر» بكل
الأوامر بلا فلتر، ولا أعمار ذمم خاصة بالخدمة (فتُقرأ من تقرير العملاء
العام بلا تمييز نشاط الخدمة). بعد الإصلاح: فلتر الفترة يشمل غير المفوتر،
وأعمار الذمم تُبنى على فواتير الخدمة المرحّلة وحدها بالمتبقي الفعلي.
"""

import datetime
from decimal import Decimal

from retail.models import SalesInvoice

from .tests import ServicesBase


class ServiceAgingAndPeriodFilterTests(ServicesBase):
    def _posted_service_invoice(self, amount="500"):
        order = self.make_order(amount=amount, tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        resp = self.client.post(
            "/api/services/orders/create-invoice/",
            {"order_ids": [order["id"]], "invoice_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.post_sales_invoice(invoice_id)
        return SalesInvoice.objects.get(pk=invoice_id), order

    def test_service_aging_buckets_by_due_date(self):
        invoice, _order = self._posted_service_invoice("500")
        # استحقاق متأخر ٤٥ يومًا: الشريحة ٣١-٦٠.
        SalesInvoice.objects.filter(pk=invoice.pk).update(
            due_date=self.today - datetime.timedelta(days=45)
        )
        report = self.client.get("/api/services/reports/")
        self.assertEqual(report.status_code, 200, report.content)
        aging = report.data["aging"]
        buckets = {row["bucket"]: Decimal(row["amount"]) for row in aging["buckets"]}
        self.assertEqual(buckets["31-60"], Decimal("500.00"))
        self.assertEqual(Decimal(aging["total"]), Decimal("500.00"))
        self.assertEqual(len(aging["invoices"]), 1)
        self.assertEqual(aging["invoices"][0]["days_overdue"], 45)
        self.assertEqual(Decimal(aging["invoices"][0]["remaining"]), Decimal("500.00"))

    def test_paid_service_invoice_leaves_aging(self):
        invoice, _order = self._posted_service_invoice("500")
        receipt = self.client.post(
            "/api/retail/customer-receipts/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self._cash_account().pk,
                "amount": "500",
                "receipt_date": str(self.today),
                "allocations_input": [{"invoice": invoice.pk, "amount": "500"}],
            },
            format="json",
        )
        self.assertEqual(receipt.status_code, 201, receipt.content)
        report = self.client.get("/api/services/reports/")
        self.assertEqual(Decimal(report.data["aging"]["total"]), Decimal("0.00"))
        self.assertEqual(report.data["aging"]["invoices"], [])

    def test_unbilled_respects_period_filter(self):
        order = self.make_order(amount="500", tax_rate="0")
        self.run_order_to_done(order["id"], actual_hours="2")
        future_from = self.today + datetime.timedelta(days=1)
        report = self.client.get("/api/services/reports/", {"date_from": str(future_from)})
        self.assertEqual(report.status_code, 200, report.content)
        self.assertEqual(report.data["unbilled_done"], [])
        self.assertEqual(Decimal(report.data["unbilled_total"]), Decimal("0.00"))

        report = self.client.get("/api/services/reports/", {"date_from": str(self.today)})
        rows = {row["id"]: row for row in report.data["unbilled_done"]}
        self.assertIn(order["id"], rows)
        self.assertEqual(Decimal(report.data["unbilled_total"]), Decimal("500.00"))

    def _cash_account(self):
        from accounting.services import get_account
        from treasury.models import TreasuryAccount

        account, _ = TreasuryAccount.objects.get_or_create(
            company=self.company,
            name="الصندوق",
            defaults={
                "kind": TreasuryAccount.Kind.CASH,
                "account": get_account(self.company, "1000"),
                "branch": self.branch,
            },
        )
        return account
