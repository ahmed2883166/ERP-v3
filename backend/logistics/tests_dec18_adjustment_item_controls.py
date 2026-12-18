"""ضوابط بنود الإضافة/الخصم المرنة على فواتير النقل (M-072).

قبل الإصلاح: أي حساب دليل (حتى أصل أو حقوق ملكية) يُقبل كحساب مقابل،
ونسبة تتجاوز 100% أو صفر أو ضريبة 120% تمرّ بلا فحص.
"""

from decimal import Decimal

from accounting.models import ChartOfAccount
from accounting.services import get_account

from .tests import LogisticsBase


class AdjustmentItemControlTests(LogisticsBase):
    def _payload(self, **overrides):
        payload = {
            "customer": self.shipper.pk,
            "name": "بند تحكم",
            "kind": "ADDITION",
            "calc_type": "PERCENT",
            "value": "5",
            "account": get_account(self.company, "4010").pk,
            "tax_rate": "14",
        }
        payload.update(overrides)
        return payload

    def _post(self, **overrides):
        return self.client.post("/api/logistics/invoice-adjustment-items/", self._payload(**overrides), format="json")

    def test_valid_percentage_item_is_accepted(self):
        self.assertEqual(self._post().status_code, 201)

    def test_percentage_above_hundred_is_refused(self):
        resp = self._post(value="150")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("100", str(resp.content, "utf-8"))

    def test_zero_value_is_refused(self):
        self.assertEqual(self._post(value="0").status_code, 400)

    def test_legacy_zero_row_can_be_renamed(self):
        # صف قديم مخزَّن بصفر: تعديل الاسم وحده يمرّ، وتغيير القيمة لصفر يُرفض.
        from logistics.models import TransportInvoiceAdjustmentItem

        item = TransportInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.shipper,
            name="قديم",
            kind="ADDITION",
            calc_type="FIXED",
            value=0,
            account=get_account(self.company, "4010"),
        )
        rename = self.client.patch(
            f"/api/logistics/invoice-adjustment-items/{item.pk}/", {"name": "اسم جديد"}, format="json"
        )
        self.assertEqual(rename.status_code, 200, rename.content)
        zero = self.client.patch(f"/api/logistics/invoice-adjustment-items/{item.pk}/", {"value": "0"}, format="json")
        self.assertEqual(zero.status_code, 400, zero.content)

    def test_tax_rate_above_hundred_is_refused(self):
        self.assertEqual(self._post(tax_rate="120").status_code, 400)

    def test_legacy_bad_tax_rate_row_can_be_renamed(self):
        from logistics.models import TransportInvoiceAdjustmentItem

        item = TransportInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.shipper,
            name="قديم",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("100"),
            account=get_account(self.company, "4010"),
            tax_rate=Decimal("120"),
        )
        rename = self.client.patch(
            f"/api/logistics/invoice-adjustment-items/{item.pk}/", {"name": "اسم جديد"}, format="json"
        )
        self.assertEqual(rename.status_code, 200, rename.content)
        bad = self.client.patch(
            f"/api/logistics/invoice-adjustment-items/{item.pk}/", {"tax_rate": "120"}, format="json"
        )
        self.assertEqual(bad.status_code, 400, bad.content)

    def test_asset_account_is_refused_for_an_addition(self):
        asset = ChartOfAccount.objects.filter(company=self.company, kind=ChartOfAccount.Kind.ASSET).first()
        resp = self._post(account=asset.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("account", str(resp.content, "utf-8"))

    def test_expense_account_is_allowed_for_a_deduction(self):
        expense = ChartOfAccount.objects.filter(company=self.company, kind=ChartOfAccount.Kind.EXPENSE).first()
        self.assertEqual(
            self._post(kind="DEDUCTION", calc_type="FIXED", value="500", account=expense.pk).status_code, 201
        )
