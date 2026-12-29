"""قائمة فواتير البيع القابلة للتحصيل: مرحّلة وغير مسددة فقط.

`?for_allocation=1` هو فلتر الخادم الذي تستخدمه شاشات التحصيل (إيصال
العميل، توزيع الشيك الوارد). التستات تثبت ثلاث حالات: المرحّلة تظهر،
المسودة لا تظهر (خريطة السداد تعطيها متبقيًا وحالة «غير مسدد» فكانت
تعبر بلا شرط الحالة)، والمسددة بالكامل لا تظهر.
"""

import datetime
from decimal import Decimal

from retail.models import SalesInvoice
from retail.services import create_customer_receipt
from retail.tests_bundle_b import BundleBBase


class SalesInvoiceAllocationFilterTests(BundleBBase):
    def _list(self, for_allocation=False):
        url = f"/api/retail/invoices/?company={self.company.pk}&customer={self.customer.pk}"
        if for_allocation:
            url += "&for_allocation=1"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data.get("results", []) if isinstance(resp.data, dict) else resp.data
        return {row["id"]: row for row in rows}

    def test_posted_invoice_appears_and_draft_does_not(self):
        posted = self._post_invoice(qty="2")
        draft = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": self.today,
                "lines": [{"product": self.product.pk, "quantity": "2", "unit_price": "100", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(draft.status_code, 201, draft.content)
        draft_id = draft.data["id"]
        self.assertEqual(SalesInvoice.objects.get(pk=draft_id).status, SalesInvoice.Status.DRAFT)

        rows = self._list(for_allocation=True)
        self.assertIn(posted["id"], rows)
        self.assertNotIn(draft_id, rows)

    def test_fully_paid_invoice_is_excluded(self):
        invoice_data = self._post_invoice(qty="2")
        invoice = SalesInvoice.objects.get(pk=invoice_data["id"])
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            receipt_date=datetime.date.fromisoformat(str(self.today)),
            amount=Decimal(invoice.total),
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": str(invoice.total)}],
            manual_allocations=True,
        )

        self.assertIn(invoice.pk, self._list())
        self.assertNotIn(invoice.pk, self._list(for_allocation=True))
