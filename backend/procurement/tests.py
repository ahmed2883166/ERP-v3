"""اختبارات المشتريات الداخلية: طلبات شراء، تكاليف إضافية،
استرداد نقدي، استلام خدمة (البنود 3، 5، 6، 10)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from permissions.services import assign_role, seed_default_roles
from procurement.models import (
    CustomerRefund,
    LandedCostDocument,
    PurchaseRequisition,
    SupplierRefund,
)
from purchasing.models import PurchaseInvoice, PurchaseOrder
from retail.costing import consume_stock, current_unit_cost, stock_value
from retail.models import Product, Stock, StockCostLayer
from retail.services import create_customer_receipt
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ProcurementBaseTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        roles = seed_default_roles(cls.company)
        cls.approver = User.objects.create_user(
            username="approver", password="x", role=User.Role.ACCOUNTANT, company=cls.company, branch=cls.branch
        )
        assign_role(cls.approver, roles["accountant"], cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد اختبار", opening_balance=0)
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل اختبار", opening_balance=Decimal("1000")
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            current_balance=Decimal("50000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.bank.refresh_from_db()
        self.cash.refresh_from_db()

    # -- مساعدات ------------------------------------------------------
    def _create_order(self, qty="10", product=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "order_date": self.today,
            "lines": [{"product": (product or self.product).pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/orders/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _approve_order(self, order_id):
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _create_invoice(self, qty="10", order_id=None, po_line_id=None, product=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": (product or self.product).pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        if order_id:
            body["purchase_order"] = order_id
            body["lines"][0]["purchase_order_line"] = po_line_id
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _as_approver(self, url):
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(url)
        self.client.force_authenticate(user=self.user)
        return resp

    def _post_invoice(self, invoice_id):
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _posted_invoice(self, qty="10"):
        inv = self._create_invoice(qty=qty)
        self._post_invoice(inv["id"])
        return PurchaseInvoice.objects.get(pk=inv["id"])

    def _cash_balance(self):
        self.cash.refresh_from_db()
        return self.cash.current_balance

    def _bank_balance(self):
        self.bank.refresh_from_db()
        return self.bank.current_balance

    def _journal_lines(self, entry, account_code):
        return list(entry.lines.filter(account__code=account_code))


# ---------------------------------------------------------------------------
# 3) طلبات الشراء الداخلية
# ---------------------------------------------------------------------------


class RequisitionTests(ProcurementBaseTests):
    def _create_req(self, qty="5"):
        body = {
            "branch": self.branch.pk,
            "requisition_date": self.today,
            "department": "المخازن",
            "purpose": "تعبئة مخزون",
            "lines": [{"product": self.product.pk, "quantity": qty, "estimated_unit_cost": "50"}],
        }
        resp = self.client.post("/api/procurement/requisitions/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _reviewed_req(self):
        req = self._create_req()
        resp = self.client.post(f"/api/procurement/requisitions/{req['id']}/submit/")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self._as_approver(f"/api/procurement/requisitions/{req['id']}/review/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseRequisition.objects.get(pk=req["id"])

    def test_requisition_flow_submit_review(self):
        req = self._create_req()
        self.assertEqual(req["status"], "DRAFT")
        self.assertEqual(req["total"], "250.00")
        # المسودة بلا رقم: الرقم يُستهلك عند التقديم (أول خروج من المسودة).
        self.assertEqual(req["number"], f"مسودة #{req['id']}")
        resp = self.client.post(f"/api/procurement/requisitions/{req['id']}/review/")
        self.assertEqual(resp.status_code, 400)  # لا مراجعة قبل التقديم
        resp = self.client.post(f"/api/procurement/requisitions/{req['id']}/submit/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "SUBMITTED")
        self.assertTrue(resp.data["number"].startswith("PRQ-"), resp.data["number"])
        resp = self._as_approver(f"/api/procurement/requisitions/{req['id']}/review/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVIEWED")
        self.assertEqual(resp.data["reviewer"], self.approver.pk)

    def test_convert_to_rfq(self):
        req = self._reviewed_req()
        resp = self.client.post(
            f"/api/procurement/requisitions/{req.id}/convert_rfq/", {"title": "عروض تعبئة"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "CONVERTED")
        req.refresh_from_db()
        self.assertIsNotNone(req.converted_rfq_id)
        self.assertEqual(req.converted_rfq.lines.count(), 1)
        self.assertEqual(req.converted_rfq.lines.first().quantity, Decimal("5"))
        # تحويل ثانٍ مرفوض.
        resp = self.client.post(f"/api/procurement/requisitions/{req.id}/convert_rfq/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_convert_to_order(self):
        req = self._reviewed_req()
        resp = self.client.post(
            f"/api/procurement/requisitions/{req.id}/convert_order/", {"supplier": self.supplier.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        order = req.converted_order
        self.assertIsNotNone(order)
        self.assertEqual(order.status, PurchaseOrder.Status.DRAFT)
        self.assertEqual(order.total, Decimal("250.00"))
        self.assertEqual(order.lines.first().unit_cost, Decimal("50"))
        # أمر الشراء الناتج قابل للاعتماد والاستلام عاديًا.
        self._approve_order(order.pk)
        inv = self._create_invoice(qty="5", order_id=order.pk, po_line_id=order.lines.first().pk)
        self._post_invoice(inv["id"])
        # بند ورقة القرار ٢: فاتورة على أمر لم تُستلم بضاعته لا تُدخل مخزونًا؛
        # قيمتها تُعلَّق على 2020 حتى إذن الاستلام.
        self.assertFalse(Stock.objects.filter(branch=self.branch, product=self.product).exists())
        from accounting.services import trial_balance

        gl = {
            row["code"]: str(row["closing_balance"]) for row in trial_balance(self.company, date_to=self.today)["rows"]
        }
        self.assertEqual(gl.get("2020", "0.00"), "250.00")

    def test_convert_before_review_rejected(self):
        req = self._create_req()
        resp = self.client.post(f"/api/procurement/requisitions/{req['id']}/convert_rfq/", {}, format="json")
        self.assertEqual(resp.status_code, 400)


# ---------------------------------------------------------------------------
# 5) التكاليف الإضافية
# ---------------------------------------------------------------------------


class LandedCostTests(ProcurementBaseTests):
    def _create_landed(self, invoice_id, amount="100", kind="FREIGHT", basis="VALUE"):
        body = {
            "branch": self.branch.pk,
            "purchase_invoice": invoice_id,
            "document_date": self.today,
            "allocation_basis": basis,
            "cost_lines": [{"kind": kind, "description": "شحن", "amount": amount}],
        }
        resp = self.client.post("/api/procurement/landed-costs/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_fifo_full_on_hand_raises_layer_cost(self):
        inv = self._posted_invoice(qty="10")
        doc = self._create_landed(inv.pk, amount="150")
        self.assertEqual(doc["total_amount"], "150.00")
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        layer = StockCostLayer.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(layer.unit_cost, Decimal("65.0000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("650.00"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        self.assertEqual(sum(l.debit for l in self._journal_lines(entry, "1200")), Decimal("150"))
        self.assertEqual(sum(l.credit for l in self._journal_lines(entry, "2000")), Decimal("150"))
        # العكس يعيد التكلفة القديمة.
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        layer.refresh_from_db()
        self.assertEqual(layer.unit_cost, Decimal("50.0000"))
        self.assertEqual(stock_value(self.company, self.branch, self.product), Decimal("500.00"))

    def test_fifo_partial_consumption_splits_inventory_and_cogs(self):
        inv = self._posted_invoice(qty="10")
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("4"),
            source_type="test",
            source_id="1",
        )
        doc = self._create_landed(inv.pk, amount="100")
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        # المتبقي 6 × 10 = 60 مخزون، والمصروف 4 × 10 = 40 تكلفة مبيعات.
        layer = StockCostLayer.objects.get(branch=self.branch, product=self.product)
        self.assertEqual(layer.unit_cost, Decimal("60.0000"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        self.assertEqual(sum(l.debit for l in self._journal_lines(entry, "1200")), Decimal("60"))
        self.assertEqual(sum(l.debit for l in self._journal_lines(entry, "5000")), Decimal("40"))
        self.assertEqual(sum(l.credit for l in self._journal_lines(entry, "2000")), Decimal("100"))
        # العكس مسموح (الاستهلاك كان قبل الترحيل).
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        layer.refresh_from_db()
        self.assertEqual(layer.unit_cost, Decimal("50.0000"))

    def test_reverse_refused_after_later_stock_movement(self):
        inv = self._posted_invoice(qty="10")
        doc = self._create_landed(inv.pk, amount="100")
        self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            source_type="test",
            source_id="2",
        )
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/reverse/")
        self.assertEqual(resp.status_code, 400)

    def test_avg_raises_average(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف متوسط",
            sku="AVG1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
        )
        inv = self._create_invoice(qty="10", product=product)
        self._post_invoice(inv["id"])
        doc = self._create_landed(inv["id"], amount="100")
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(current_unit_cost(self.company, self.branch, product), Decimal("60.0000"))
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("600.00"))
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(current_unit_cost(self.company, self.branch, product), Decimal("50.0000"))

    def test_std_goes_to_variance(self):
        product = Product.objects.create(
            company=self.company,
            name="صنف معياري",
            sku="STD1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="STD",
            standard_cost=Decimal("50"),
        )
        inv = self._create_invoice(qty="10", product=product)
        self._post_invoice(inv["id"])
        doc = self._create_landed(inv["id"], amount="100")
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        # المخزون يبقى بالمعياري 500؛ التكلفة كلها فرق معياري.
        self.assertEqual(stock_value(self.company, self.branch, product), Decimal("500.00"))
        entry = JournalEntry.objects.get(pk=resp.data["journal_entry"])
        self.assertEqual(sum(l.debit for l in self._journal_lines(entry, "5100")), Decimal("100"))
        self.assertEqual(self._journal_lines(entry, "1200"), [])

    def test_quantity_basis_allocation(self):
        product_b = Product.objects.create(
            company=self.company,
            name="صنف ب",
            sku="B1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            cost_method="FIFO",
        )
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today,
            "lines": [
                {"product": self.product.pk, "quantity": "10", "unit_cost": "50", "tax_rate": "0"},
                {"product": product_b.pk, "quantity": "30", "unit_cost": "10", "tax_rate": "0"},
            ],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self._post_invoice(resp.data["id"])
        # 120 تكلفة على 40 وحدة = 3 للوحدة لكل صنف.
        doc = self._create_landed(resp.data["id"], amount="120", basis="QUANTITY")
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        doc_obj = LandedCostDocument.objects.get(pk=doc["id"])
        allocs = {a.product_id: a for a in doc_obj.allocations.all()}
        self.assertEqual(allocs[self.product.pk].allocated_amount, Decimal("30.00"))
        self.assertEqual(allocs[product_b.pk].allocated_amount, Decimal("90.00"))
        self.assertEqual(current_unit_cost(self.company, self.branch, self.product), Decimal("53.0000"))
        self.assertEqual(current_unit_cost(self.company, self.branch, product_b), Decimal("13.0000"))

    def test_post_requires_posted_invoice(self):
        inv = self._create_invoice(qty="10")  # مسودة — غير مرحّلة
        doc = self._create_landed(inv["id"], amount="100")
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        self.assertEqual(resp.status_code, 400)


# ---------------------------------------------------------------------------
# 6) الاسترداد النقدي
# ---------------------------------------------------------------------------


class RefundTests(ProcurementBaseTests):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # مورّد دفعنا له 500 مقدمًا (رصيد افتتاحي مدين): الاسترداد النقدي
        # منه لا يكون إلا بما دفعناه فعلًا وبقي رصيده مدينًا (A3).
        cls.supplier.opening_balance = Decimal("-500")
        cls.supplier.save(update_fields=["opening_balance"])

    def _make_receipt(self, amount="400"):
        return create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            receipt_date=datetime.date.today(),
            created_by=self.user,
        )

    def _create_customer_refund(self, receipt_id, amount):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "receipt": receipt_id,
            "treasury_account": self.cash.pk,
            "refund_date": self.today,
            "amount": amount,
        }
        resp = self.client.post("/api/procurement/customer-refunds/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_customer_refund_flow(self):
        receipt = self._make_receipt("400")
        self.assertEqual(self._cash_balance(), Decimal("10400"))
        ref = self._create_customer_refund(receipt.pk, "150")
        resp = self.client.post(f"/api/procurement/customer-refunds/{ref['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "POSTED")
        self.assertEqual(self._cash_balance(), Decimal("10250"))
        refund = CustomerRefund.objects.get(pk=ref["id"])
        entry = refund.treasury_transaction.journal_entry
        self.assertEqual(sum(l.debit for l in self._journal_lines(entry, "1100")), Decimal("150"))
        self.assertEqual(sum(l.credit for l in self._journal_lines(entry, "1000")), Decimal("150"))
        # استرداد يتجاوز المتبقي من الإيصال مرفوض (المتبقي 250).
        ref2 = self._create_customer_refund(receipt.pk, "300")
        resp = self.client.post(f"/api/procurement/customer-refunds/{ref2['id']}/post/")
        self.assertEqual(resp.status_code, 400)
        # العكس يعيد الرصيد.
        resp = self.client.post(f"/api/procurement/customer-refunds/{ref['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._cash_balance(), Decimal("10400"))

    def test_customer_refund_insufficient_treasury(self):
        receipt = self._make_receipt("400")
        self.cash.current_balance = Decimal("10")
        self.cash.save(update_fields=["current_balance"])
        ref = self._create_customer_refund(receipt.pk, "150")
        resp = self.client.post(f"/api/procurement/customer-refunds/{ref['id']}/post/")
        self.assertEqual(resp.status_code, 409, resp.content)

    def _make_supplier_return(self):
        inv = self._posted_invoice(qty="10")
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": inv.pk,
            "return_date": self.today,
            "lines": [
                {
                    "product": self.product.pk,
                    "quantity": "2",
                    "unit_cost": "50",
                    "tax_rate": "0",
                    "invoice_line": inv.lines.first().pk,
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/returns/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _create_supplier_refund(self, return_id, amount, method="CASH", account=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_return": return_id,
            "method": method,
            "treasury_account": (account or self.cash).pk,
            "refund_date": self.today,
            "amount": amount,
        }
        resp = self.client.post("/api/procurement/supplier-refunds/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_supplier_refund_flow(self):
        ret = self._make_supplier_return()
        self.assertEqual(ret["total"], "100.00")
        ref = self._create_supplier_refund(ret["id"], "100")
        resp = self.client.post(f"/api/procurement/supplier-refunds/{ref['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._cash_balance(), Decimal("10100"))
        refund = SupplierRefund.objects.get(pk=ref["id"])
        entry = refund.treasury_transaction.journal_entry
        self.assertEqual(sum(l.debit for l in self._journal_lines(entry, "1000")), Decimal("100"))
        self.assertEqual(sum(l.credit for l in self._journal_lines(entry, "2000")), Decimal("100"))
        # استرداد ثانٍ على نفس المرتجع مرفوض (اكتمل المبلغ).
        ref2 = self._create_supplier_refund(ret["id"], "10")
        resp = self.client.post(f"/api/procurement/supplier-refunds/{ref2['id']}/post/")
        self.assertEqual(resp.status_code, 400)
        # العكس يخصم من الخزينة.
        resp = self.client.post(f"/api/procurement/supplier-refunds/{ref['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._cash_balance(), Decimal("10000"))

    def test_supplier_refund_method_must_match_account(self):
        ret = self._make_supplier_return()
        ref = self._create_supplier_refund(ret["id"], "50", method="BANK", account=self.cash)
        resp = self.client.post(f"/api/procurement/supplier-refunds/{ref['id']}/post/")
        self.assertEqual(resp.status_code, 400)
        ref = self._create_supplier_refund(ret["id"], "50", method="BANK", account=self.bank)
        resp = self.client.post(f"/api/procurement/supplier-refunds/{ref['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._bank_balance(), Decimal("50050"))


# ---------------------------------------------------------------------------
# 10) استلام خدمة من المورّد
# ---------------------------------------------------------------------------


class ServiceAcceptanceTests(ProcurementBaseTests):
    def _service_order(self, qty="10"):
        order = self._create_order(qty=qty)
        self._approve_order(order["id"])
        return PurchaseOrder.objects.get(pk=order["id"])

    def _create_acceptance(self, order, qty="10", pol_id=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_order": order.pk,
            "acceptance_date": self.today,
            "lines": [{"purchase_order_line": pol_id or order.lines.first().pk, "quantity_accepted": qty}],
        }
        resp = self.client.post("/api/procurement/service-acceptances/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_gate_counts_accepted_acceptances_only(self):
        """استلام **مسودة** لا يحجب الفوترة ولا يغطيها: البوابة تعمل على
        الاستلام المعتمد وحده (مراجعة 16 ديسمبر، بند 17 — قبلها كانت
        ورقة مسودة تحجب فاتورة سليمة)."""
        order = self._service_order()
        self._create_acceptance(order)
        inv = self._create_invoice(qty="10", order_id=order.pk, po_line_id=order.lines.first().pk)
        resp = self.client.post(f"/api/purchasing/invoices/{inv['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_gate_partial_coverage(self):
        order = self._service_order()
        acc = self._create_acceptance(order, qty="5")
        self._as_approver(f"/api/procurement/service-acceptances/{acc['id']}/accept/")
        # فاتورة 10 والاستلام المعتمد 5 فقط — مرفوضة.
        inv = self._create_invoice(qty="10", order_id=order.pk, po_line_id=order.lines.first().pk)
        resp = self.client.post(f"/api/purchasing/invoices/{inv['id']}/post/")
        self.assertEqual(resp.status_code, 400)
        # فاتورة 5 تمر؛ واستلام ثانٍ بـ 5 يكمل التغطية.
        inv2 = self._create_invoice(qty="5", order_id=order.pk, po_line_id=order.lines.first().pk)
        resp = self.client.post(f"/api/purchasing/invoices/{inv2['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_goods_order_without_acceptance_posts_normally(self):
        order = self._service_order()
        inv = self._create_invoice(qty="10", order_id=order.pk, po_line_id=order.lines.first().pk)
        resp = self.client.post(f"/api/purchasing/invoices/{inv['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_acceptance_over_order_quantity_rejected(self):
        order = self._service_order()
        acc = self._create_acceptance(order, qty="11")
        resp = self._as_approver(f"/api/procurement/service-acceptances/{acc['id']}/accept/")
        self.assertEqual(resp.status_code, 400)

    def test_cancelled_acceptance_does_not_block(self):
        order = self._service_order()
        acc = self._create_acceptance(order)
        resp = self.client.post(f"/api/procurement/service-acceptances/{acc['id']}/cancel/")
        self.assertEqual(resp.status_code, 200, resp.content)
        inv = self._create_invoice(qty="10", order_id=order.pk, po_line_id=order.lines.first().pk)
        resp = self.client.post(f"/api/purchasing/invoices/{inv['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
