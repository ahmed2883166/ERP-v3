"""أحداث التدقيق في المشتريات: حالة أمر الشراء والدفعات المقدمة.

الأمر كان يسجّل إنشاء/ترحيل/اعتماد من الواجهة، لكن تغيّر حالته من
الاستلام (APPROVED ← PARTIAL ← RECEIVED) واستهلاك الدفعة المقدمة على
فاتورة وعكسه كانت تمرّ بلا أثر لمين حرّكها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseOrder, SupplierAdvance
from purchasing.services import create_supplier_advance, reverse_purchase_invoice
from retail.models import Product
from treasury.models import TreasuryAccount

from .tests import make_approver, make_company


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("created_at", "pk"))


class PurchasingStateAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("20000"),
            opening_balance=Decimal("20000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="AUD1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()
        self.cash.refresh_from_db()
        self.supplier.refresh_from_db()

    def _approved_order(self, qty="10"):
        resp = self.client.post(
            "/api/purchasing/orders/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "order_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/purchasing/orders/{order_id}/approve/")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseOrder.objects.get(pk=order_id)

    def _post_invoice_on_order(self, order, qty):
        line = order.lines.first()
        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": self.today,
                "purchase_order": order.pk,
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": qty,
                        "unit_cost": "50",
                        "tax_rate": "0",
                        "purchase_order_line": line.pk,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return invoice_id

    def _post_grn(self, order, qty="4"):
        from decimal import Decimal

        from django.utils import timezone

        from purchasing.models import GoodsReceiptLine, GoodsReceiptNote
        from purchasing.services import post_goods_receipt

        grn = GoodsReceiptNote.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_order=order,
            number=f"GRN-AUD-{qty}",
            receipt_date=timezone.localdate(),
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=grn,
            purchase_order_line=order.lines.first(),
            product=self.product,
            received_quantity=Decimal(qty),
            unit_cost=Decimal("50"),
        )
        return post_goods_receipt(grn, user=self.user)

    def test_receipt_status_change_is_logged_with_actor_and_transition(self):
        order = self._approved_order(qty="10")
        # الاستلام الحقيقي هو ما يحرّك حالة الأمر: فاتورة على أمر لم تُستلم
        # بضاعته لا تُعلنه مستلمًا (بند ورقة القرار ٢).
        self._post_grn(order, "4")

        rows = [
            row
            for row in events(self.company, "purchase_order", order.pk)
            if row.details.get("event") == "receipt_status_refresh"
        ]
        self.assertEqual(len(rows), 1, [r.details for r in rows])
        row = rows[0]
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.label, order.number)
        self.assertEqual(row.details["status_from"], "APPROVED")
        self.assertEqual(row.details["status_to"], "PARTIAL")

    def test_advance_consumption_is_logged_with_amount_and_invoice(self):
        advance = create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=Decimal("5000"),
            advance_date=datetime.date.today(),
            user=self.user,
        )
        invoice_id = self._post_invoice_on_order(self._approved_order(qty="60"), "60")  # 3,000

        advance.refresh_from_db()
        self.assertEqual(advance.consumed_amount, Decimal("3000"))
        rows = [
            row
            for row in events(self.company, "supplier_advance", advance.pk)
            if row.details.get("event") == "consume_on_invoice"
        ]
        self.assertEqual(len(rows), 1, [r.details for r in rows])
        row = rows[0]
        self.assertEqual(row.user, self.user)
        self.assertEqual(row.details["invoice"], invoice_id)
        self.assertEqual(Decimal(row.details["amount"]), Decimal("3000"))
        self.assertEqual(Decimal(row.details["consumed_before"]), Decimal("0"))
        self.assertEqual(Decimal(row.details["consumed_after"]), Decimal("3000"))
        self.assertEqual(row.details["status"], SupplierAdvance.Status.PARTIALLY_CONSUMED)

    def test_reversing_the_invoice_logs_the_advance_consumption_reversal(self):
        advance = create_supplier_advance(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            amount=Decimal("5000"),
            advance_date=datetime.date.today(),
            user=self.user,
        )
        invoice_id = self._post_invoice_on_order(self._approved_order(qty="60"), "60")

        from purchasing.models import PurchaseInvoice

        reverse_purchase_invoice(PurchaseInvoice.objects.get(pk=invoice_id), user=self.user)

        advance.refresh_from_db()
        self.assertEqual(advance.consumed_amount, Decimal("0"))
        rows = [
            row
            for row in events(self.company, "supplier_advance", advance.pk)
            if row.details.get("event") == "reverse_consumption"
        ]
        self.assertEqual(len(rows), 1, [r.details for r in rows])
        row = rows[0]
        self.assertEqual(row.action, "reverse")
        self.assertEqual(row.user, self.user)
        self.assertEqual(Decimal(row.details["amount"]), Decimal("3000"))
        self.assertEqual(row.details["invoice"], invoice_id)
