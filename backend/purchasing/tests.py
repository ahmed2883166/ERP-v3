"""اختبارات المشتريات: أمر → استلام → قيد → دفعة → مرتجع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import (
    PurchaseInvoice,
    PurchaseOrder,
    SupplierPayment,
)
from purchasing.services import supplier_outstanding
from retail.models import Product, Stock
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة الاختبار")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PurchasingFlowTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد اختبار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("10000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.today = str(datetime.date.today())

    def _create_order(self, qty="10"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "order_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/orders/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _create_invoice(self, qty="10", order_id=None, po_line_id=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        if order_id:
            body["purchase_order"] = order_id
            body["lines"][0]["purchase_order_line"] = po_line_id
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _stock(self):
        stock = Stock.objects.filter(branch=self.branch, product=self.product).first()
        return stock.quantity if stock else Decimal("0")

    def test_order_approve_flow(self):
        order = self._create_order()
        self.assertEqual(order["status"], "DRAFT")
        resp = self.client.post(f"/api/purchasing/orders/{order['id']}/approve/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "APPROVED")

    def test_receipt_increases_stock_and_posts_journal(self):
        invoice = self._create_invoice()
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(self._stock(), Decimal("10"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["1200"][0], Decimal("500.00"))  # مدين مخزون
        self.assertEqual(lines["2000"][1], Decimal("500.00"))  # دائن مورّد

    def test_partial_receipt_updates_order_status(self):
        order = self._create_order(qty="10")
        self.client.post(f"/api/purchasing/orders/{order['id']}/approve/")
        po_line = PurchaseOrder.objects.get(pk=order["id"]).lines.first()
        invoice = self._create_invoice(qty="4", order_id=order["id"], po_line_id=po_line.pk)
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        order_obj = PurchaseOrder.objects.get(pk=order["id"])
        self.assertEqual(order_obj.status, "PARTIAL")
        self.assertEqual(order_obj.lines.first().received_quantity, Decimal("4"))
        # الاستلام الثاني يكمل الكمية → RECEIVED
        invoice2 = self._create_invoice(qty="6", order_id=order["id"], po_line_id=po_line.pk)
        resp2 = self.client.post(f"/api/purchasing/invoices/{invoice2['id']}/post/")
        self.assertEqual(resp2.status_code, 200, resp2.content)
        order_obj.refresh_from_db()
        self.assertEqual(order_obj.status, "RECEIVED")

    def test_receipt_more_than_order_refused(self):
        order = self._create_order(qty="5")
        self.client.post(f"/api/purchasing/orders/{order['id']}/approve/")
        po_line = PurchaseOrder.objects.get(pk=order["id"]).lines.first()
        invoice = self._create_invoice(qty="6", order_id=order["id"], po_line_id=po_line.pk)
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock(), Decimal("0"))

    def test_reverse_invoice_removes_stock_and_reverses_journal(self):
        invoice = self._create_invoice()
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("10"))
        journal_id = resp.data["journal_entry"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self._stock(), Decimal("0"))
        entry = JournalEntry.objects.get(pk=journal_id)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)

    def test_reverse_invoice_after_selling_part_refused(self):
        from partners.services import create_customer_with_opening
        from retail.models import SalesInvoice, SalesInvoiceLine
        from retail.services import (
            approve_sales_invoice,
            post_sales_invoice,
            submit_sales_invoice,
        )
        from retail.tests import make_approver

        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        # بيع 4 من 10
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        sale = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-X",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=sale, product=self.product, quantity=Decimal("4"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        approver = make_approver(self.company, self.branch)
        submit_sales_invoice(sale, user=self.user)
        approve_sales_invoice(sale, user=approver)
        post_sales_invoice(sale, created_by=self.user)
        # عكس الاستلام مرفوض لأن جزءًا بِيع
        resp = self.client.post(f"/api/purchasing/invoices/{invoice['id']}/reverse/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._stock(), Decimal("6"))

    def test_supplier_payment_refused_on_insufficient_balance(self):
        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        # الرصيد 10000 لكن المستحق 500 — دفعة 600 تتجاوز المستحق
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash.pk,
            "payment_date": self.today,
            "amount": "600",
        }
        resp = self.client.post("/api/purchasing/payments/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_supplier_payment_refused_on_insufficient_cash(self):
        self.cash.current_balance = Decimal("100")
        self.cash.save(update_fields=["current_balance"])
        invoice = self._create_invoice(qty="10")
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        # المستحق 500 والرصيد 100 — الدفعة مرفوضة
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash.pk,
            "payment_date": self.today,
            "amount": "500",
        }
        resp = self.client.post("/api/purchasing/payments/", body, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SupplierPayment.objects.count(), 0)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100"))

    def test_supplier_payment_success_and_outstanding(self):
        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("500.00"))
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "treasury_account": self.cash.pk,
            "payment_date": self.today,
            "amount": "300",
        }
        resp = self.client.post("/api/purchasing/payments/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("9700"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("200.00"))

    def test_purchase_return_decreases_stock_and_payable(self):
        invoice = self._create_invoice()
        self.client.post(f"/api/purchasing/invoices/{invoice['id']}/post/")
        pi = PurchaseInvoice.objects.get(pk=invoice["id"])
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": pi.pk,
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": pi.lines.first().pk,
                    "quantity": "3",
                    "unit_cost": "50",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._stock(), Decimal("7"))
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("350.00"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["2000"][0], Decimal("150.00"))
        self.assertEqual(lines["1200"][1], Decimal("150.00"))
