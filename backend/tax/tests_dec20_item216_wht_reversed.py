"""٢١٦ — خصم المنبع: الرصيد القائم على 2130/1140 لا حركة الفترة وحدها.

التقرير كان يعرض حركة الفترة فقط: خصمًا خُصم فعلًا في فاتورة أُعيدت، أو
خصمًا لسنة سابقة، يختفي بلا رصيد يقابله — والمستخدم لا يعرف كم يستحق
فعلًا على 2130 للمورّد أو على 1140 للعميل. وكذلك مرتجع فاتورة معكوسة كان
يُخصم بعد أن خرجت الفاتورة نفسها من الحساب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from tax.services import withholding_tax_report

D = Decimal


class WithholdingOutstandingTests(TestCase):
    def setUp(self):
        from tax.tests import VatReturnTests

        VatReturnTests.setUp(self)

    def _post_invoice_with_wht(self, invoice_date=None, wht_rate="3"):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(invoice_date or self.today),
            "wht_rate": wht_rate,
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "1000", "tax_rate": "14"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return invoice_id

    def test_outstanding_shows_the_standing_balance_not_only_the_period(self):
        # فاتورة الشهر ده (30) + فاتورة الشهر اللي فات (30): الحركة 30 والرصيد 60.
        self._post_invoice_with_wht()
        previous = self.month_start - datetime.timedelta(days=1)
        self._post_invoice_with_wht(invoice_date=previous)

        report = withholding_tax_report(self.company, self.month_start, self.month_end)
        self.assertEqual(D(report["totals"]["supplier_wht"]), D("30.00"))
        self.assertEqual(D(report["outstanding"]["payable_2130"]), D("60.00"))

    def test_reversing_the_invoice_clears_the_standing_balance(self):
        invoice_id = self._post_invoice_with_wht()
        today = datetime.date.today()
        report = withholding_tax_report(self.company, self.month_start, today)
        self.assertEqual(D(report["outstanding"]["payable_2130"]), D("30.00"))

        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        report = withholding_tax_report(self.company, self.month_start, today)
        # الفاتورة خرجت وقيد العكس قفل 2130: لا 30 ولا −30.
        self.assertEqual(D(report["totals"]["supplier_wht"]), D("0.00"))
        self.assertEqual(D(report["outstanding"]["payable_2130"]), D("0.00"))
