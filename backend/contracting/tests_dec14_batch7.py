"""دفعة 14 ديسمبر — 7 (مقاولات): تعديل بند مقايسة تحت المنفَّذ.

40. بند المقايسة كان يُعدَّل بحرية بعد اعتماد المستخلصات: تخفيض كميته تحت
    الكمية المنفَّذة يجعل المستخلص المعتمد يشير إلى كمية أكبر من كمية
    المقايسة، وحذفه يكسر سطور المستخلصات (PROTECT → 500).
"""

from contracting.tests import ContractingBillingTests


class BOQItemExecutedGuardTests(ContractingBillingTests):
    def test_quantity_cannot_drop_below_executed(self):
        billing = self._make_billing(qty="40")
        self._approve(billing["id"])
        resp = self.client.patch(f"/api/contracting/boq-items/{self.boq_id}/", {"quantity": "30"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المنفَّذ", resp.content.decode())
        from contracting.models import BOQItem

        self.assertEqual(BOQItem.objects.get(pk=self.boq_id).quantity, 100)

    def test_quantity_above_executed_still_allowed(self):
        billing = self._make_billing(qty="40")
        self._approve(billing["id"])
        resp = self.client.patch(f"/api/contracting/boq-items/{self.boq_id}/", {"quantity": "90"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_delete_executed_item_refused(self):
        billing = self._make_billing(qty="40")
        self._approve(billing["id"])
        resp = self.client.delete(f"/api/contracting/boq-items/{self.boq_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        from contracting.models import BOQItem

        self.assertTrue(BOQItem.objects.filter(pk=self.boq_id).exists())

    def test_draft_billing_does_not_freeze_quantity(self):
        self._make_billing(qty="40")
        resp = self.client.patch(f"/api/contracting/boq-items/{self.boq_id}/", {"quantity": "30"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
