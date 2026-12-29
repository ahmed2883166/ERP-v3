"""قائمة الفواتير القابلة للتخصيص: مفلترة بالطرف وبحالة السداد.

شاشة توزيع الشيك/الدفعة/الإيصال تطلب فواتير الطرف المختار وحدها
(`?supplier=` أو `?customer=`)، وتعرض غير المسددة والمسددة جزئيًا
(المتبقي > ٠) افتراضيًا. هذان التستات يثبتان أن الـendpoint يحترم
الطرف، وأن المتبقي المسرَد هو الباقي الفعلي لا الإجمالي.
"""

import datetime
from decimal import Decimal

from partners.services import create_supplier_with_opening
from procurement.tests import ProcurementBaseTests
from purchasing.services import create_supplier_payment


class PurchaseInvoicePartyFilterTests(ProcurementBaseTests):
    def setUp(self):
        super().setUp()
        self.other_supplier = create_supplier_with_opening(company=self.company, name="مورّد آخر", opening_balance=0)

    def _invoice_for(self, supplier, qty="2"):
        """فاتورة مرحّلة لمورّد محدّد — الإجمالي ١٠٠ لكل وحدة بلا ضريبة."""
        body = {
            "branch": self.branch.pk,
            "supplier": supplier.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": qty, "unit_cost": "50", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        posted = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        return invoice_id

    def _list(self, supplier, for_allocation=False):
        url = f"/api/purchasing/invoices/?company={self.company.pk}&supplier={supplier.pk}&status=POSTED"
        if for_allocation:
            url += "&for_allocation=1"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data.get("results", []) if isinstance(resp.data, dict) else resp.data
        return {row["id"]: row for row in rows}

    def test_supplier_filter_returns_only_that_suppliers_invoices(self):
        mine = self._invoice_for(self.supplier)
        theirs = self._invoice_for(self.other_supplier)

        rows = self._list(self.supplier)
        self.assertIn(mine, rows)
        self.assertNotIn(theirs, rows)

    def test_partially_paid_invoice_reports_the_remaining_balance(self):
        invoice_id = self._invoice_for(self.supplier)
        today = datetime.date.fromisoformat(str(self.today))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            payment_date=today,
            amount=Decimal("40"),
            user=self.user,
            allocations=[{"invoice": invoice_id, "amount": "40"}],
            confirm_negative_treasury=True,
        )

        row = self._list(self.supplier)[invoice_id]
        self.assertEqual(row["payment_status"], "partial")
        self.assertEqual(Decimal(row["remaining_amount"]), Decimal("60.00"))
        # المسددة جزئيًا تبقى في قائمة التخصيص (فلتر الخادم).
        self.assertIn(invoice_id, self._list(self.supplier, for_allocation=True))

    def test_fully_paid_invoice_is_excluded_from_the_allocation_list(self):
        invoice_id = self._invoice_for(self.supplier)
        today = datetime.date.fromisoformat(str(self.today))
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.bank,
            payment_date=today,
            amount=Decimal("100"),
            user=self.user,
            allocations=[{"invoice": invoice_id, "amount": "100"}],
            confirm_negative_treasury=True,
        )

        # بلا فلتر التخصيص تظهر (شاشة الفواتير تحتاجها)، ومع الفلتر تُستبعد.
        self.assertIn(invoice_id, self._list(self.supplier))
        self.assertNotIn(invoice_id, self._list(self.supplier, for_allocation=True))
