"""BUG-017: عكس فاتورة اقتناء لا يمسح الاقتناء مع وجود فاتورة أخرى."""

from purchasing.models import PurchaseInvoice

from assets.tests import AssetsTestBase


class Bug017Tests(AssetsTestBase):
    def test_reverse_first_invoice_keeps_acquired_with_second_invoice(self):
        data = self._create_asset()
        invoice_ids = []
        for amount in ("80000", "40000"):
            resp = self.client.post(
                f"/api/assets/assets/{data['id']}/acquire_invoice/?company={self.company.id}",
                {"supplier": self.supplier.id, "amount": amount, "invoice_date": "2027-01-01"},
                format="json",
            )
            self.assertEqual(resp.status_code, 200, resp.content)
            invoice_ids.append(resp.data["invoice"])
        resp = self.client.post(
            f"/api/purchasing/invoices/{invoice_ids[0]}/reverse/?company={self.company.id}",
            {},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        asset = self._asset(data["id"])
        self.assertTrue(asset.is_acquired)
        second = PurchaseInvoice.objects.get(pk=invoice_ids[1])
        self.assertEqual(asset.acquisition_journal_id, second.journal_entry_id)
