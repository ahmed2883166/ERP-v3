"""FINAL report PP-01..04, PP-06, PP-07 regression tests."""

import datetime
from decimal import Decimal

from core.models import Branch
from partners.services import create_supplier_with_opening
from core.services import create_company_with_setup
from procurement.tests import ProcurementBaseTests
from purchasing.models import (
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseOrder,
    PurchaseOrderLine,
)
from purchasing.services import supplier_outstanding
from reports.services import ap_aging, partner_statement
from retail.models import Product, StockCostLayer
from tax.models import TaxCode


class PpFinalTests(ProcurementBaseTests):
    def _landed(self, invoice_id, amount="400"):
        resp = self.client.post(
            "/api/procurement/landed-costs/",
            {
                "branch": self.branch.pk,
                "purchase_invoice": invoice_id,
                "document_date": self.today,
                "allocation_basis": "VALUE",
                "cost_lines": [{"kind": "FREIGHT", "description": "شحن", "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/procurement/landed-costs/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_pp01_landed_in_outstanding_aging_statement_and_payment(self):
        inv = self._posted_invoice(qty="2")  # 100
        self._landed(inv.pk, "400")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("500.00"))
        aging = ap_aging(self.company, datetime.date.today())
        self.assertEqual(Decimal(aging["total"]), Decimal("500.00"))
        stmt = partner_statement(
            self.company,
            "supplier",
            self.supplier,
            datetime.date.today() - datetime.timedelta(days=1),
            datetime.date.today(),
        )
        self.assertEqual(Decimal(stmt["closing_balance"]), Decimal("500.00"))
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": self.today,
                "amount": "500",
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("0.00"))

    def test_pp01_reversed_landed_leaves_outstanding(self):
        inv = self._posted_invoice(qty="2")
        doc = self._landed(inv.pk, "400")
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("500.00"))
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("100.00"))

    def test_pp02_cross_company_order_and_receipt_lines_rejected(self):
        other_company = create_company_with_setup(name="شركة أخرى")
        other_branch = other_company.branches.filter(is_main=True).first()
        other_supplier = create_supplier_with_opening(company=other_company, name="مورّد آخر", opening_balance=0)
        other_product = Product.objects.create(
            company=other_company, name="صنف آخر", sku="B1", purchase_price=Decimal("50"), sale_price=Decimal("100")
        )
        order = PurchaseOrder.objects.create(
            company=other_company,
            branch=other_branch,
            supplier=other_supplier,
            number="PO-X",
            order_date=datetime.date.today(),
        )
        pol = PurchaseOrderLine.objects.create(
            order=order, product=other_product, quantity=Decimal("1"), unit_cost=Decimal("50"), tax_rate=Decimal("0")
        )
        grn = GoodsReceiptNote.objects.create(
            company=other_company,
            branch=other_branch,
            supplier=other_supplier,
            purchase_order=order,
            number="GRN-X",
            receipt_date=datetime.date.today(),
        )
        grl = GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=pol,
            product=other_product,
            received_quantity=Decimal("1"),
            unit_cost=Decimal("50"),
        )
        for field, value in (("purchase_order_line", pol.pk), ("goods_receipt_line", grl.pk)):
            resp = self.client.post(
                "/api/purchasing/invoices/",
                {
                    "branch": self.branch.pk,
                    "supplier": self.supplier.pk,
                    "invoice_date": self.today,
                    "lines": [
                        {
                            "product": self.product.pk,
                            "quantity": "1",
                            "unit_cost": "50",
                            "tax_rate": "0",
                            field: value,
                        }
                    ],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 400, (field, resp.content))

    def test_pp03_create_in_other_branch_rejected(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.client.force_authenticate(user=self.approver)  # accountant, main branch
        bodies = [
            (
                "/api/purchasing/invoices/",
                {
                    "branch": branch2.pk,
                    "supplier": self.supplier.pk,
                    "invoice_date": self.today,
                    "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "50", "tax_rate": "0"}],
                },
            ),
            (
                "/api/purchasing/returns/",
                {
                    "branch": branch2.pk,
                    "supplier": self.supplier.pk,
                    "return_date": self.today,
                    "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "50", "tax_rate": "0"}],
                },
            ),
            (
                "/api/purchasing/payments/",
                {
                    "branch": branch2.pk,
                    "supplier": self.supplier.pk,
                    "treasury_account": self.cash.pk,
                    "payment_date": self.today,
                    "amount": "10",
                },
            ),
        ]
        for url, body in bodies:
            resp = self.client.post(url, body, format="json")
            self.assertEqual(resp.status_code, 403, (url, resp.content))
        # GRN: order in branch2 created by admin, receipt attempt by approver
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": branch2.pk,
                "supplier": self.supplier.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order = PurchaseOrder.objects.get(pk=resp.data["id"])
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(
            "/api/purchasing/goods-receipts/",
            {
                "branch": branch2.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "receipt_date": self.today,
                "lines": [{"purchase_order_line": order.lines.first().pk, "received_quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_pp04_self_review_and_self_accept_rejected(self):
        resp = self.client.post(
            "/api/procurement/requisitions/",
            {
                "branch": self.branch.pk,
                "requisition_date": self.today,
                "department": "المخازن",
                "purpose": "تعبئة",
                "requester": self.approver.pk,  # spoof attempt: creator is requester
                "lines": [{"product": self.product.pk, "quantity": "1", "estimated_unit_cost": "50"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["requester"], self.user.pk)
        self.client.post(f"/api/procurement/requisitions/{resp.data['id']}/submit/")
        resp = self.client.post(f"/api/procurement/requisitions/{resp.data['id']}/review/")
        self.assertEqual(resp.status_code, 400, resp.content)

        order = self._create_order(qty="1")
        self._approve_order(order["id"])
        order = PurchaseOrder.objects.get(pk=order["id"])
        resp = self.client.post(
            "/api/procurement/service-acceptances/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "purchase_order": order.pk,
                "acceptance_date": self.today,
                "lines": [{"purchase_order_line": order.lines.first().pk, "quantity_accepted": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/procurement/service-acceptances/{resp.data['id']}/accept/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_pp06_nonrecoverable_tax_layer_value_equals_gl(self):
        code = TaxCode.objects.create(
            company=self.company, code="NR14", name="غير قابلة", rate=Decimal("14"), is_recoverable=False
        )
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": self.today,
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": "3",
                        "unit_cost": "33.33",
                        "tax_rate": "14",
                        "tax_code": code.pk,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        inv = PurchaseInvoice.objects.get(pk=resp.data["id"])
        gl_1200 = sum(
            (line.debit - line.credit for line in inv.journal_entry.lines.filter(account__code="1200")),
            Decimal("0"),
        )
        layer_value = sum(
            (layer.quantity * layer.unit_cost for layer in StockCostLayer.objects.filter(product=self.product)),
            Decimal("0"),
        )
        self.assertEqual(gl_1200, Decimal("113.99"))
        self.assertEqual(layer_value, Decimal("113.99"))

    def test_pp07_destroy_posted_returns_400_not_500(self):
        inv = self._posted_invoice(qty="1")
        resp = self.client.delete(f"/api/purchasing/invoices/{inv.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        doc = self._landed(inv.pk, "10")
        resp = self.client.delete(f"/api/procurement/landed-costs/{doc['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
