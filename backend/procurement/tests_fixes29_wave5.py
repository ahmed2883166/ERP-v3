"""fixes29 wave5 — procurement: قفل طلب الشراء عند التحويل، وقفل مرتجع
المورّد عند ترحيل الاسترداد."""

from decimal import Decimal

from procurement.models import PurchaseRequisition, SupplierRefund
from procurement.services import (
    convert_requisition_to_order,
    convert_requisition_to_rfq,
    post_supplier_refund,
)
from purchasing.models import PurchaseReturn

from .tests import RefundTests, RequisitionTests


class RequisitionConversionLockTests(RequisitionTests):
    def test_convert_to_rfq_refuses_stale_requisition(self):
        req = self._reviewed_req()
        stale = PurchaseRequisition.objects.get(pk=req.pk)
        convert_requisition_to_rfq(req, user=self.user)
        req.refresh_from_db()
        self.assertEqual(req.status, PurchaseRequisition.Status.CONVERTED)
        with self.assertRaises(ValueError):
            convert_requisition_to_rfq(stale, user=self.user)
        self.assertEqual(PurchaseRequisition.objects.filter(converted_rfq__isnull=False, pk=req.pk).count(), 1)

    def test_convert_to_order_refuses_stale_requisition(self):
        req = self._reviewed_req()
        stale = PurchaseRequisition.objects.get(pk=req.pk)
        convert_requisition_to_order(req, self.supplier, user=self.user)
        req.refresh_from_db()
        self.assertEqual(req.status, PurchaseRequisition.Status.CONVERTED)
        with self.assertRaises(ValueError):
            convert_requisition_to_order(stale, self.supplier, user=self.user)


class SupplierRefundLockTests(RefundTests):
    def test_refund_uses_locked_return_total(self):
        ret = self._make_supplier_return()
        created = self._create_supplier_refund(ret["id"], "100")
        refund = SupplierRefund.objects.select_related("purchase_return").get(pk=created["id"])
        self.assertEqual(refund.purchase_return.total, Decimal("100.00"))
        # إجمالي المرتجع ينخفض في قاعدة البيانات بعد تحميل نسخة الاسترداد:
        # القفل وإعادة القراءة هما ما يجعل الفحص يرى القيمة الجديدة.
        PurchaseReturn.objects.filter(pk=ret["id"]).update(total=Decimal("50"))
        with self.assertRaises(ValueError) as ctx:
            post_supplier_refund(refund, user=self.user)
        self.assertIn("يتجاوز المتبقي", str(ctx.exception))
