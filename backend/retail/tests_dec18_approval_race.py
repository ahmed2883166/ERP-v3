"""سباق اعتماد/رفض فاتورة بيع: لا يفوز آخر حفظ بسجل متناقض.

اعتماد ورفض متزامنان كانا يقرآن الحالة PENDING معًا ثم يحفظان، فينتج
status=REJECTED مع approved_by مضبوط (أو العكس) — سجل اعتماد على فاتورة
مرفوضة. القفل وإعادة القراءة داخل المعاملة يجعلان واحدًا فقط يفوز.
"""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase

from core.models import User
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, Stock
from retail.services import approve_sales_invoice, reject_sales_invoice
from retail.tests import make_company


def _run_pair(first, second):
    results = []

    def worker(fn):
        try:
            results.append(("ok", fn()))
        except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
            results.append(("err", str(exc)))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(fn,)) for fn in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


class InvoiceApprovalRaceTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        roles = seed_default_roles(self.company)
        self.creator = User.objects.create_user(
            username="creator-race", password="x", role=User.Role.SALES, company=self.company, branch=self.branch
        )
        assign_role(self.creator, roles["sales"], self.company, self.branch)
        self.approver = User.objects.create_user(
            username="approver-race", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.approver, roles["accountant"], self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل سباق", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف سباق",
            sku="RACE-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("50"))

    def _pending_invoice(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.creator)
        resp = client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        from retail.services import submit_sales_invoice

        return submit_sales_invoice(SalesInvoice.objects.get(pk=resp.data["id"]), user=self.creator)

    def test_concurrent_approve_and_reject_leave_one_consistent_state(self):
        invoice = self._pending_invoice()
        results = _run_pair(
            lambda: approve_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), user=self.approver),
            lambda: reject_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), user=self.approver, reason="رفض"),
        )
        outcomes = [status for status, _ in results]
        self.assertEqual(outcomes.count("ok"), 1, results)
        invoice.refresh_from_db()
        if invoice.status == SalesInvoice.Status.APPROVED:
            self.assertEqual(invoice.approved_by_id, self.approver.pk)
            self.assertIsNotNone(invoice.approved_at)
            self.assertEqual(invoice.rejection_reason, "")
        else:
            self.assertEqual(invoice.status, SalesInvoice.Status.REJECTED)
            self.assertIsNone(invoice.approved_by_id)
            self.assertIsNone(invoice.approved_at)
            self.assertEqual(invoice.rejection_reason, "رفض")

    def test_second_approval_after_approval_is_refused(self):
        invoice = self._pending_invoice()
        approve_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), user=self.approver)
        with self.assertRaisesMessage(ValueError, "ليست بانتظار الاعتماد"):
            approve_sales_invoice(SalesInvoice.objects.get(pk=invoice.pk), user=self.approver)
