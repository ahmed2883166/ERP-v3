"""اختبارات سجل التدقيق: تسجيل تلقائي لدورة الفاتورة والقيد،
تسجيل القيم القديمة والجديدة عند التعديل، فلاتر، وثبات السجل."""
import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class AuditLogTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.approver = make_approver(self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل اختبار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company, name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        self.product = Product.objects.create(
            company=self.company, name="صنف أ", sku="A1",
            purchase_price=Decimal("50"), sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(
            company=self.company, branch=self.branch,
            product=self.product, quantity=Decimal("10"))
        self.today = str(datetime.date.today())

    def _create_invoice(self):
        body = {
            "branch": self.branch.pk, "customer": self.customer.pk,
            "payment_method": "CREDIT", "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "2",
                       "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _entries(self, resource_type, object_id):
        return AuditLog.objects.filter(
            company=self.company, resource_type=resource_type,
            object_id=object_id).order_by("created_at")

    def _post_invoice(self, invoice_id):
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_invoice_lifecycle_logged(self):
        inv_id = self._create_invoice()
        self.assertEqual(
            [e.action for e in self._entries("sales_invoice", inv_id)],
            ["create"])
        self._post_invoice(inv_id)
        resp = self.client.post(
            f"/api/retail/invoices/{inv_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(
            [e.action for e in self._entries("sales_invoice", inv_id)],
            ["create", "submit", "approve", "post", "reverse"])

    def test_journal_entry_logged_on_post(self):
        inv_id = self._create_invoice()
        self._post_invoice(inv_id)
        journal_id = SalesInvoice.objects.get(pk=inv_id).journal_entry_id
        self.assertIsNotNone(journal_id)
        entries = self._entries("journal_entry", journal_id)
        self.assertTrue(any(e.action == "post" for e in entries))

    def test_update_records_old_and_new(self):
        inv_id = self._create_invoice()
        resp = self.client.patch(
            f"/api/retail/invoices/{inv_id}/",
            {"lines": [{"product": self.product.pk, "quantity": "2",
                        "price": "120"}]},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entries("sales_invoice", inv_id).filter(
            action="update").first()
        self.assertIsNotNone(entry)
        changes = entry.details.get("changes", [])
        price_change = [c for c in changes
                        if c.get("field") == "بند «صنف أ» — السعر"]
        self.assertEqual(len(price_change), 1)
        self.assertEqual(price_change[0]["old"], "100.00")
        self.assertEqual(price_change[0]["new"], "120.00")

    def test_audit_log_is_read_only(self):
        inv_id = self._create_invoice()
        log = self._entries("sales_invoice", inv_id).first()
        for method in ("put", "patch", "delete"):
            resp = getattr(self.client, method)(
                f"/api/audit/logs/{log.pk}/", {}, format="json")
            self.assertEqual(resp.status_code, 405, (method, resp.content))
        self.assertTrue(AuditLog.objects.filter(pk=log.pk).exists())

    def test_audit_log_filters(self):
        inv_id = self._create_invoice()
        self._post_invoice(inv_id)
        resp = self.client.get("/api/audit/logs/?action=approve",
                               format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["user_name"], "approver")
        resp = self.client.get(
            f"/api/audit/logs/?resource_type=sales_invoice&object_id={inv_id}",
            format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 4)
        self.assertEqual(
            [row["action"] for row in resp.data],
            ["post", "approve", "submit", "create"])
