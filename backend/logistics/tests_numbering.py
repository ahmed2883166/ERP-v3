"""ترقيم بوالص النقل وقت التأكيد لا وقت الإنشاء."""

import datetime

from .models import Waybill
from .tests import LogisticsBase
from core.dates_ar import fmt_date_ar


class WaybillNumberingTests(LogisticsBase):
    def confirm(self, waybill_id):
        return self.client.post(f"/api/logistics/waybills/{waybill_id}/confirm/", {}, format="json")

    def test_draft_waybill_has_no_number_and_confirm_assigns_it(self):
        waybill = self.waybill(client_price="12000")
        self.assertEqual(waybill["number"], "")
        resp = self.confirm(waybill["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["number"].startswith("WB-"))

    def test_many_drafts_coexist_without_numbers(self):
        first = self.waybill(client_price="12000")
        second = self.waybill(client_price="12000")
        self.assertEqual((first["number"], second["number"]), ("", ""))

    def test_confirm_backdated_before_last_confirmed_refused(self):
        newer = self.waybill(client_price="12000", pickup_date=str(self.today))
        self.assertEqual(self.confirm(newer["id"]).status_code, 200)
        older = self.waybill(client_price="12000", pickup_date=str(self.today - datetime.timedelta(days=5)))
        resp = self.confirm(older["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(fmt_date_ar(self.today), str(resp.data))
        stored = Waybill.objects.get(pk=older["id"])
        self.assertEqual(stored.status, Waybill.Status.DRAFT)
        self.assertEqual(stored.number, "")

    def test_cancelled_draft_keeps_no_number(self):
        waybill = self.waybill(client_price="12000")
        resp = self.client.post(f"/api/logistics/waybills/{waybill['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["number"], "")
