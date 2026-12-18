import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from audit.models import AuditLog
from core.models import Branch, User
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import PosSession, Product, SalesInvoice, Stock, StockAdjustment, StockTransfer, StockTransferLine
from retail.tests import make_approver, make_company
from treasury.models import TreasuryAccount
from warehouses.models import Warehouse, WarehouseTransfer, WarehouseTransferLine
from warehouses.services import post_warehouse_transfer


class FinalIsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.branch_b = Branch.objects.create(company=cls.company, name="فرع ب", is_main=False)
        roles = seed_default_roles(cls.company)
        cls.sales = User.objects.create_user(
            username="sales-is", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch
        )
        assign_role(cls.sales, roles["sales"], cls.company, cls.branch)
        cls.sales_b = User.objects.create_user(
            username="sales-is-b", password="x", role=User.Role.SALES, company=cls.company, branch=cls.branch_b
        )
        assign_role(cls.sales_b, roles["sales"], cls.company, cls.branch_b)
        cls.approver = make_approver(cls.company, cls.branch)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="IS-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.cash_b = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch_b,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("20"))
        Stock.objects.create(company=cls.company, branch=cls.branch_b, product=cls.product, quantity=Decimal("20"))
        PosSession.objects.create(company=cls.company, branch=cls.branch, treasury_account=cls.cash)
        PosSession.objects.create(company=cls.company, branch=cls.branch_b, treasury_account=cls.cash_b)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.branch_b.refresh_from_db()
        self.cash_b.refresh_from_db()
        self.product.refresh_from_db()
        self.sales.refresh_from_db()
        self.sales_b.refresh_from_db()

    def _pos(self, user, branch=None, treasury=None, **extra):
        self.client.force_authenticate(user=user)
        body = {
            "branch": (branch or self.branch).pk,
            "payment_method": "CASH",
            "treasury_account": (treasury or self.cash).pk,
            "items": [{"product": self.product.pk, "quantity": "1"}],
        }
        body.update(extra)
        return self.client.post("/api/retail/pos-sale/", body, format="json")

    def test_is01_sales_cannot_override_price_tax_or_discount(self):
        for extra in (
            {"items": [{"product": self.product.pk, "quantity": "1", "unit_price": "1", "tax_rate": "14"}]},
            {"items": [{"product": self.product.pk, "quantity": "1", "unit_price": "100", "tax_rate": "0"}]},
            {
                "items": [
                    {
                        "product": self.product.pk,
                        "quantity": "1",
                        "unit_price": "100",
                        "tax_rate": "14",
                        "discount_amount": "10",
                    }
                ]
            },
            {"invoice_discount": "10"},
        ):
            resp = self._pos(self.sales, **extra)
            self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), 0)
        resp = self._pos(self.sales)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["total"]), Decimal("114.00"))

    def test_is02_sales_cannot_sell_in_other_branch(self):
        resp = self._pos(self.sales, branch=self.branch_b, treasury=self.cash_b)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_is03_transfer_ship_and_receive_branch_guards(self):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch_b,
            number="TR-IS",
            transfer_date=datetime.date.today(),
            created_by=self.admin,
        )
        StockTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("4"))
        self.client.force_authenticate(user=self.sales_b)
        resp = self.client.post(f"/api/retail/transfers/{transfer.pk}/ship/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.client.force_authenticate(user=self.sales)
        resp = self.client.post(f"/api/retail/transfers/{transfer.pk}/ship/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/retail/transfers/{transfer.pk}/receive/",
            {"lines": [{"transfer_line": transfer.lines.get().pk, "quantity_received": "4"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.client.force_authenticate(user=self.sales_b)
        resp = self.client.post(
            f"/api/retail/transfers/{transfer.pk}/receive/",
            {"lines": [{"transfer_line": transfer.lines.get().pk, "quantity_received": "4"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_is04_adjustment_post_requires_approve_and_not_self(self):
        self.client.force_authenticate(user=self.sales)
        resp = self.client.post(
            "/api/retail/adjustments/",
            {
                "reason_kind": "CORRECTION",
                "branch": self.branch.pk,
                "kind": "ADJUSTMENT",
                "adjustment_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "counted_quantity": "12"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        adjustment_id = resp.data["id"]
        self.assertEqual(StockAdjustment.objects.get(pk=adjustment_id).created_by, self.sales)
        resp = self.client.post(f"/api/retail/adjustments/{adjustment_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/adjustments/{adjustment_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_is05_cross_branch_warehouse_transfer_posts_1200_by_branch(self):
        wh_a = Warehouse.objects.create(company=self.company, branch=self.branch, code="A", name="أ", is_default=True)
        wh_b = Warehouse.objects.create(company=self.company, branch=self.branch_b, code="B", name="ب", is_default=True)
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="is05",
            warehouse=wh_a,
        )
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=wh_a,
            to_warehouse=wh_b,
            number="WT-IS",
            transfer_date=datetime.date.today(),
            created_by=self.admin,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=self.product, quantity=Decimal("4"))
        post_warehouse_transfer(transfer, created_by=self.admin)
        entry = JournalEntry.objects.get(source_type="warehouse_transfer", source_id="WT-IS")
        lines = {(line.branch_id, line.debit, line.credit) for line in entry.lines.all()}
        self.assertIn((self.branch_b.pk, Decimal("40.00"), Decimal("0")), lines)
        self.assertIn((self.branch.pk, Decimal("0"), Decimal("40.00")), lines)
        self.assertEqual(JournalLine.objects.filter(entry=entry, account__code="1200").count(), 2)

    def test_is06_credit_override_audit_user_and_false_string(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل", opening_balance=0, credit_limit=Decimal("100")
        )
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            f"/api/retail/invoices/{invoice_id}/post/", {"allow_over_limit": "false"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {"allow_over_limit": True}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        log = AuditLog.objects.filter(resource_type="sales_invoice", object_id=invoice_id, action="approve").latest(
            "id"
        )
        self.assertEqual(log.user, self.admin)
        self.assertTrue(log.details["credit_limit_override"])
