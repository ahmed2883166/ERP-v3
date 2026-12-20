"""M-031 — اعتماد نقطة البيع يُسجَّل باسم صاحبه صريحًا.

تعديل السعر أو الخصم في نقطة البيع يمرّ بصلاحية retail:approve، والفاتورة
تُرحَّل فورًا. كان المستند يُرحَّل بلا approved_by إطلاقًا (أو «اعتمده
منشئه» في المسار المبسّط)، فلا يُعرف من قرر الخصم. الآن يُكتب الفاعل
وسطر تدقيق approve بـsource=pos_override.
"""

from decimal import Decimal

from audit.models import AuditLog
from retail.models import SalesInvoice
from retail.tests_pos_server_price import PosServerPriceTests


class PosApprovalRecordingTests(PosServerPriceTests):
    def _sale_with_discount(self):
        body = self._payload()
        body["invoice_discount"] = "10"
        # LM-001 (PR #485، أحدث من التست): أي خصم في نقطة البيع يشترط
        # سببًا مكتوبًا — الحارس أُضيف بعد كتابة التست فصار الرفض 400.
        body["override_reason"] = "خصم عميل دائم"
        return self._post(self.admin, body)

    def test_discounted_pos_sale_records_who_approved(self):
        resp = self._sale_with_discount()
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertEqual(invoice.approved_by_id, self.admin.pk)
        self.assertIsNotNone(invoice.approved_at)
        log = AuditLog.objects.filter(resource_type="sales_invoice", object_id=invoice.pk, action="approve").first()
        self.assertIsNotNone(log)
        self.assertEqual(log.user_id, self.admin.pk)
        self.assertEqual(log.details.get("source"), "pos_override")
        # «مين» و«ليه» في سجل واحد: السبب المكتوب في سجل الاعتماد نفسه،
        # ومعه سجل الإنشاء اللي بيحمل تفاصيل الخصم.
        self.assertEqual(log.details.get("override_reason"), "خصم عميل دائم")
        create_log = AuditLog.objects.filter(
            resource_type="sales_invoice", object_id=invoice.pk, action="create"
        ).first()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.details.get("override_reason"), "خصم عميل دائم")

    def test_plain_pos_sale_records_no_approval(self):
        resp = self._post(self.admin, self._payload())
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice = SalesInvoice.objects.get(pk=resp.data["id"])
        self.assertIsNone(invoice.approved_by_id)
        self.assertEqual(Decimal(invoice.discount_total), Decimal("0.00"))
