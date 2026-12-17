"""عزل الفرع في التجزئة: الحركة والتكلفة والتشغيلات والسيريالات والجرد
وتقييم NRV وجلسات نقاط البيع وتقرير Z وبنود الفواتير وسلسلة البيع
والمخزون الافتتاحي.

القاعدة المفحوصة: مستخدم محدود بفرع (بلا core:branch_all) لا يقرأ ولا
ينشئ ولا يعدّل ولا يرحّل ولا يعكس مستند فرع آخر — لا بمرشح ?branch=
ولا بمعرفة رقم السجل — بينما فرعه يعمل كالمعتاد. والخدمات نفسها ترفض
مستند فرع آخر ولو وصل إليها المستدعي بمعرّفه (مصدر الحكم لا العرض).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.models import Branch, Company, User
from partners.services import create_customer_with_opening
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.costing import receive_stock
from retail.models import (
    InventoryValuationAssessment,
    OpeningStock,
    PosSession,
    Product,
    ProductBatch,
    ProductSerial,
    SalesInvoice,
    SalesInvoiceAdjustmentItem,
    SalesQuotation,
    SalesReturn,
    StockCountSession,
    StockCostLayer,
    StockMovement,
)
from retail.services import post_nrv_assessment, post_sales_return, reverse_opening_stock
from retail.tests import make_company
from treasury.models import TreasuryAccount

BASE = "/api/retail/"


class BranchIsolationBase(TestCase):
    """شركة بفرعين، ومدير فرع يملك كل الصلاحيات داخل فرعه بلا branch:all."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.other_branch = Branch.objects.create(company=cls.company, name="فرع آخر")
        other_company = Company.objects.create(name="شركة أخرى", currency=cls.company.currency)
        cls.foreign_branch = Branch.objects.create(company=other_company, name="فرع شركة أخرى")
        # كل الصلاحيات عدا «كل الفروع»: مدير فرع كامل الصلاحيات محدود بفرعه.
        role = Role.objects.create(company=cls.company, code="branch_manager", name_ar="مدير فرع")
        for perm in Permission.objects.exclude(action=Permission.Action.BRANCH_ALL):
            RolePermission.objects.create(role=role, permission=perm)
        cls.manager = User.objects.create_user(
            username="branch_manager",
            password="Bm1234567",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.manager, role, cls.company, cls.branch)
        cls.today = str(datetime.date.today())
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="BI-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="bi-own",
        )
        receive_stock(
            company=cls.company,
            branch=cls.other_branch,
            product=cls.product,
            quantity=Decimal("7"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="bi-other",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def _ids(self, resp):
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        return {row["id"] for row in rows}


class StockMovementCostLayerTests(BranchIsolationBase):
    def test_movements_scoped_to_own_branch(self):
        resp = self.client.get(BASE + "stock-movements/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = self._ids(resp)
        own = set(StockMovement.objects.filter(branch=self.branch).values_list("id", flat=True))
        self.assertTrue(own)
        self.assertEqual(ids, own)
        # مرشح صريح لفرع آخر مرفوض، ومعرف السجل المباشر غير موجود.
        resp = self.client.get(BASE + "stock-movements/", {"branch": self.other_branch.pk})
        self.assertEqual(resp.status_code, 403, resp.content)
        foreign = StockMovement.objects.filter(branch=self.other_branch).first()
        self.assertEqual(self.client.get(f"{BASE}stock-movements/{foreign.pk}/").status_code, 404)

    def test_cost_layers_scoped_to_own_branch(self):
        resp = self.client.get(BASE + "cost-layers/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = self._ids(resp)
        self.assertEqual(ids, set(StockCostLayer.objects.filter(branch=self.branch).values_list("id", flat=True)))
        resp = self.client.get(BASE + "cost-layers/", {"branch": self.other_branch.pk})
        self.assertEqual(resp.status_code, 403, resp.content)
        foreign = StockCostLayer.objects.filter(branch=self.other_branch).first()
        self.assertEqual(self.client.get(f"{BASE}cost-layers/{foreign.pk}/").status_code, 404)

    def test_ledger_refuses_foreign_branch(self):
        resp = self.client.get(BASE + "stock-movements/ledger/", {"product": self.product.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["closing_balance"]), Decimal("10"))
        resp = self.client.get(
            BASE + "stock-movements/ledger/", {"product": self.product.pk, "branch": self.other_branch.pk}
        )
        self.assertEqual(resp.status_code, 403, resp.content)


class BatchSerialTests(BranchIsolationBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.own_batch = ProductBatch.objects.create(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            batch_number="B-OWN",
            expiry_date=datetime.date.today() + datetime.timedelta(days=10),
            quantity=Decimal("4"),
        )
        cls.foreign_batch = ProductBatch.objects.create(
            company=cls.company,
            branch=cls.other_branch,
            product=cls.product,
            batch_number="B-OTHER",
            expiry_date=datetime.date.today() + datetime.timedelta(days=10),
            quantity=Decimal("3"),
        )
        cls.own_serial = ProductSerial.objects.create(
            company=cls.company, branch=cls.branch, product=cls.product, serial_number="SN-OWN"
        )
        cls.foreign_serial = ProductSerial.objects.create(
            company=cls.company, branch=cls.other_branch, product=cls.product, serial_number="SN-OTHER"
        )

    def test_batches_scoped(self):
        resp = self.client.get(BASE + "batches/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._ids(resp), {self.own_batch.pk})
        self.assertEqual(self.client.get(f"{BASE}batches/{self.foreign_batch.pk}/").status_code, 404)
        resp = self.client.get(BASE + "batches/", {"branch": self.other_branch.pk})
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_serials_scoped(self):
        resp = self.client.get(BASE + "serials/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._ids(resp), {self.own_serial.pk})
        self.assertEqual(self.client.get(f"{BASE}serials/{self.foreign_serial.pk}/").status_code, 404)
        resp = self.client.get(BASE + "serials/", {"branch": self.other_branch.pk})
        self.assertEqual(resp.status_code, 403, resp.content)


class StockCountSessionTests(BranchIsolationBase):
    def _session(self, branch, client=None, number=None):
        client = client or self.admin_client
        resp = client.post(
            BASE + "stock-counts/",
            {"branch": branch.pk, "count_date": self.today, "lines": [{"product": self.product.pk}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return StockCountSession.objects.get(pk=resp.data["id"])

    def test_list_and_detail_scoped(self):
        foreign = self._session(self.other_branch)
        own = self._session(self.branch)
        resp = self.client.get(BASE + "stock-counts/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._ids(resp), {own.pk})
        self.assertEqual(self.client.get(f"{BASE}stock-counts/{foreign.pk}/").status_code, 404)
        resp = self.client.get(BASE + "stock-counts/", {"branch": self.other_branch.pk})
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_create_rejects_foreign_branch_and_fills_own(self):
        resp = self.client.post(
            BASE + "stock-counts/",
            {"branch": self.other_branch.pk, "count_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(StockCountSession.objects.filter(branch=self.other_branch).exists())
        resp = self.client.post(BASE + "stock-counts/", {"count_date": self.today}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(StockCountSession.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)

    def test_edit_cannot_move_session_to_another_branch(self):
        own = self._session(self.branch)
        resp = self.client.patch(f"{BASE}stock-counts/{own.pk}/", {"branch": self.other_branch.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        own.refresh_from_db()
        self.assertEqual(own.branch_id, self.branch.pk)

    def test_foreign_session_actions_are_404(self):
        foreign = self._session(self.other_branch)
        for action in ("start", "submit-count", "approve", "cancel"):
            resp = self.client.post(f"{BASE}stock-counts/{foreign.pk}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 404, (action, resp.content))
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, StockCountSession.Status.DRAFT)

    def test_own_branch_flow_still_works(self):
        resp = self.client.post(
            BASE + "stock-counts/",
            {"count_date": self.today, "lines": [{"product": self.product.pk}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        session_id = resp.data["id"]
        resp = self.client.post(f"{BASE}stock-counts/{session_id}/start/")
        self.assertEqual(resp.status_code, 200, resp.content)
        line_id = resp.data["lines"][0]["id"]
        resp = self.client.post(
            f"{BASE}stock-counts/{session_id}/submit-count/",
            {"counts": [{"line_id": line_id, "counted_quantity": "9"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.admin_client.post(f"{BASE}stock-counts/{session_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNotNone(resp.data["adjustment_id"])


class NrvAssessmentTests(BranchIsolationBase):
    def _assessment(self, branch, client=None):
        client = client or self.admin_client
        resp = client.post(
            BASE + "nrv-assessments/",
            {
                "branch": branch.pk,
                "product": self.product.pk,
                "assessment_date": self.today,
                "nrv_per_unit": "40",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return InventoryValuationAssessment.objects.get(pk=resp.data["id"])

    def test_create_rejects_foreign_branch_and_fills_own(self):
        resp = self.client.post(
            BASE + "nrv-assessments/",
            {
                "branch": self.other_branch.pk,
                "product": self.product.pk,
                "assessment_date": self.today,
                "nrv_per_unit": "40",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(InventoryValuationAssessment.objects.filter(branch=self.other_branch).exists())
        resp = self.client.post(
            BASE + "nrv-assessments/",
            {"product": self.product.pk, "assessment_date": self.today, "nrv_per_unit": "40"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(InventoryValuationAssessment.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)

    def test_foreign_assessment_hidden_and_actions_404(self):
        foreign = self._assessment(self.other_branch)
        resp = self.client.get(BASE + "nrv-assessments/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn(foreign.pk, self._ids(resp))
        self.assertEqual(self.client.get(f"{BASE}nrv-assessments/{foreign.pk}/").status_code, 404)
        for action in ("post", "reverse"):
            resp = self.client.post(f"{BASE}nrv-assessments/{foreign.pk}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 404, (action, resp.content))
        # ومصدر الحكم في الخدمة: مستند فرع آخر مرفوض ولو وصل بمعرّفه.
        with self.assertRaisesMessage(ValueError, "تابع لفرع آخر"):
            post_nrv_assessment(foreign, created_by=self.manager, branch=self.branch)

    def test_own_branch_post_and_reverse_work(self):
        resp = self.client.post(
            BASE + "nrv-assessments/",
            {"product": self.product.pk, "assessment_date": self.today, "nrv_per_unit": "40"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        assessment_id = resp.data["id"]
        resp = self.client.post(f"{BASE}nrv-assessments/{assessment_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"{BASE}nrv-assessments/{assessment_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")


class PosSessionZReportTests(BranchIsolationBase):
    def test_pos_session_create_enforces_branch(self):
        body = {"branch": self.other_branch.pk, "treasury_account": self.cash.pk, "opening_balance": "500"}
        resp = self.client.post(BASE + "pos-sessions/", body, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(PosSession.objects.filter(branch=self.other_branch).exists())
        body.pop("branch")
        resp = self.client.post(BASE + "pos-sessions/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(PosSession.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)

    def test_foreign_pos_session_close_is_404(self):
        session = PosSession.objects.create(
            company=self.company,
            branch=self.other_branch,
            treasury_account=self.cash,
            opening_balance=Decimal("100"),
        )
        resp = self.client.post(f"{BASE}pos-sessions/{session.pk}/close/", {"counted_cash": "100"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        session.refresh_from_db()
        self.assertEqual(session.status, PosSession.Status.OPEN)

    def test_z_report_scoped_to_own_branch(self):
        resp = self.client.get(BASE + "z-report/", {"branch": self.branch.pk, "date": self.today})
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(BASE + "z-report/", {"branch": self.other_branch.pk, "date": self.today})
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.get(BASE + "z-report/", {"branch": self.foreign_branch.pk, "date": self.today})
        self.assertEqual(resp.status_code, 400, resp.content)


class InvoiceAdjustmentTests(BranchIsolationBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.item = SalesInvoiceAdjustmentItem.objects.create(
            company=cls.company,
            customer=cls.customer,
            name="إضافة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("10"),
            account=get_account(cls.company, "4200"),
            tax_rate=Decimal("0"),
        )

    def _invoice(self, branch, client=None):
        client = client or self.admin_client
        resp = client.post(
            BASE + "invoices/",
            {
                "branch": branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
                "adjustments": [{"item": self.item.pk, "amount": "10"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return SalesInvoice.objects.get(pk=resp.data["id"])

    def test_foreign_adjustment_hidden_and_immutable(self):
        invoice = self._invoice(self.other_branch)
        adjustment = invoice.adjustments.get()
        resp = self.client.get(BASE + "invoice-adjustments/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn(adjustment.pk, self._ids(resp))
        self.assertEqual(self.client.get(f"{BASE}invoice-adjustments/{adjustment.pk}/").status_code, 404)
        resp = self.client.patch(f"{BASE}invoice-adjustments/{adjustment.pk}/", {"amount": "500"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertEqual(self.client.delete(f"{BASE}invoice-adjustments/{adjustment.pk}/").status_code, 404)
        invoice.refresh_from_db()
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.amount, Decimal("10"))
        self.assertEqual(invoice.total, Decimal("210.00"))

    def test_own_branch_adjustment_edit_recomputes_invoice(self):
        invoice = self._invoice(self.branch)
        adjustment = invoice.adjustments.get()
        resp = self.client.patch(f"{BASE}invoice-adjustments/{adjustment.pk}/", {"amount": "50"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice.refresh_from_db()
        self.assertEqual(invoice.total, Decimal("250.00"))


class SalesChainBranchTests(BranchIsolationBase):
    def _quotation(self, branch, client=None):
        client = client or self.admin_client
        resp = client.post(
            BASE + "quotations/",
            {
                "branch": branch.pk,
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "valid_until": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return SalesQuotation.objects.get(pk=resp.data["id"])

    def test_quotation_create_rejects_foreign_branch_and_fills_own(self):
        resp = self.client.post(
            BASE + "quotations/",
            {
                "branch": self.other_branch.pk,
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(SalesQuotation.objects.filter(branch=self.other_branch).exists())
        resp = self.client.post(
            BASE + "quotations/",
            {
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesQuotation.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)

    def test_quotation_edit_cannot_move_branch(self):
        own = self._quotation(self.branch)
        resp = self.client.patch(f"{BASE}quotations/{own.pk}/", {"branch": self.other_branch.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        own.refresh_from_db()
        self.assertEqual(own.branch_id, self.branch.pk)

    def test_foreign_quotation_hidden_and_actions_404(self):
        foreign = self._quotation(self.other_branch)
        resp = self.client.get(BASE + "quotations/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn(foreign.pk, self._ids(resp))
        self.assertEqual(self.client.get(f"{BASE}quotations/{foreign.pk}/").status_code, 404)
        self.assertEqual(
            self.client.patch(f"{BASE}quotations/{foreign.pk}/", {"notes": "x"}, format="json").status_code,
            404,
        )
        for action in ("send", "accept", "convert_to_order"):
            resp = self.client.post(f"{BASE}quotations/{foreign.pk}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 404, (action, resp.content))

    def test_own_branch_quotation_accept_and_convert_work(self):
        resp = self.client.post(
            BASE + "quotations/",
            {
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "valid_until": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        quotation_id = resp.data["id"]
        self.assertEqual(self.client.post(f"{BASE}quotations/{quotation_id}/accept/").status_code, 200)
        resp = self.client.post(f"{BASE}quotations/{quotation_id}/convert_to_order/")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_order_create_rejects_foreign_branch_and_converts_own(self):
        resp = self.client.post(
            BASE + "orders/",
            {
                "branch": self.other_branch.pk,
                "customer": self.customer.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.post(
            BASE + "orders/",
            {
                "customer": self.customer.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        # أمر المسودة لا يُفوتر قبل التأكيد (قرار دفعة 4/5) — التأكيد جزء من
        # المسار الطبيعي، والتأكيد هنا لا يغيّر ما يخصّه الاختبار: فرع الفاتورة.
        resp = self.client.post(f"{BASE}orders/{order_id}/confirm/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"{BASE}orders/{order_id}/convert_to_invoice/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_foreign_order_convert_is_404(self):
        resp = self.admin_client.post(
            BASE + "orders/",
            {
                "branch": self.other_branch.pk,
                "customer": self.customer.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        resp = self.client.post(f"{BASE}orders/{order_id}/convert_to_invoice/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_return_create_rejects_foreign_branch(self):
        invoice = self.admin_client.post(
            BASE + "invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(invoice.status_code, 201, invoice.content)
        body = {
            "branch": self.other_branch.pk,
            "customer": self.customer.pk,
            "sales_invoice": invoice.data["id"],
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.data["lines"][0]["id"],
                    "quantity": "1",
                    "unit_price": "100",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post(BASE + "returns/", body, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(SalesReturn.objects.filter(branch=self.other_branch).exists())

    def test_foreign_return_post_and_reverse_are_404(self):
        foreign = SalesReturn.objects.create(
            company=self.company,
            branch=self.other_branch,
            customer=self.customer,
            number="SR-OTHER",
            return_date=datetime.date.today(),
        )
        for action in ("post", "reverse"):
            resp = self.client.post(f"{BASE}returns/{foreign.pk}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 404, (action, resp.content))
        # ومصدر الحكم في الخدمة نفسها.
        with self.assertRaisesMessage(ValueError, "تابع لفرع آخر"):
            post_sales_return(foreign, created_by=self.manager, branch=self.branch)


class OpeningStockTests(BranchIsolationBase):
    def _opening(self, branch, client=None):
        client = client or self.admin_client
        resp = client.post(
            BASE + "opening-stock/",
            {
                "branch": branch.pk,
                "product": self.product.pk,
                "quantity": "5",
                "unit_cost": "50",
                "opening_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return OpeningStock.objects.get(pk=resp.data["id"])

    def test_create_rejects_foreign_branch_and_fills_own(self):
        resp = self.client.post(
            BASE + "opening-stock/",
            {
                "branch": self.other_branch.pk,
                "product": self.product.pk,
                "quantity": "5",
                "unit_cost": "50",
                "opening_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.post(
            BASE + "opening-stock/",
            {"product": self.product.pk, "quantity": "5", "unit_cost": "50", "opening_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(OpeningStock.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)

    def test_foreign_reverse_is_404_and_service_refuses(self):
        entry = self._opening(self.other_branch)
        resp = self.client.post(f"{BASE}opening-stock/{entry.pk}/reverse/", {"reason": "خطأ"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        entry.refresh_from_db()
        self.assertEqual(entry.status, OpeningStock.Status.POSTED)
        with self.assertRaisesMessage(ValueError, "تابع لفرع آخر"):
            reverse_opening_stock(entry, reason="خطأ", created_by=self.manager, branch=self.branch)


class OtherCompanyBranchTests(BranchIsolationBase):
    def test_other_company_branch_is_unknown(self):
        resp = self.client.post(
            BASE + "stock-counts/",
            {"branch": self.foreign_branch.pk, "count_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            BASE + "quotations/",
            {
                "branch": self.foreign_branch.pk,
                "customer": self.customer.pk,
                "quotation_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            BASE + "nrv-assessments/",
            {
                "branch": self.foreign_branch.pk,
                "product": self.product.pk,
                "assessment_date": self.today,
                "nrv_per_unit": "40",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(StockCountSession.objects.filter(branch=self.foreign_branch).exists())
        self.assertFalse(SalesQuotation.objects.filter(branch=self.foreign_branch).exists())
        self.assertFalse(InventoryValuationAssessment.objects.filter(branch=self.foreign_branch).exists())
