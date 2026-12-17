"""بند ٣/٦ من تقرير ١٧ ديسمبر — حقول total_fc لمرتجع أجنبي لا تُحفظ.

إنشاء المرتجع من الواجهة (Serializer.create) كان يحفظ الإجماليات
الأساسية وحدها: subtotal_fc / tax_total_fc / total_fc / exchange_rate
تُحسب في compute_return_totals ثم تُهمَل في update_fields، فتُقرأ من
قاعدة البيانات NULL وتُبنى عليها التقارير وإعادة التقييم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import get_or_create_currency
from currency.models import ExchangeRate
from partners.services import create_customer_with_opening
from purchasing.tests import make_company
from retail.models import (
    Product,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
)
from retail.services import post_sales_invoice

DAY = datetime.date(2026, 5, 4)


class ForeignReturnFcFieldsPersistedTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY, rate=Decimal("50"))
        self.customer = create_customer_with_opening(company=self.company, name="عميل تصدير", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="بضاعة تصدير",
            sku="EXP-FC-1",
            purchase_price=Decimal("0"),
            sale_price=Decimal("1000"),
            cost_method="FIFO",
            is_service=True,
            tax_rate=Decimal("0"),
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-FX-FC",
            invoice_date=DAY,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
            currency=self.usd,
            exchange_rate=Decimal("50"),
        )
        self.invoice_line = SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("1000"),
            unit_price=Decimal("1"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_return_via_api(self):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "sales_invoice": self.invoice.pk,
                "return_date": DAY.isoformat(),
                "lines": [
                    {
                        "product": self.product.pk,
                        "invoice_line": self.invoice_line.pk,
                        "quantity": "400",
                        "unit_price": "1",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_fc_totals_are_saved_not_only_computed(self):
        return_id = self._create_return_via_api()
        stored = SalesReturn.objects.get(pk=return_id)
        self.assertEqual(stored.exchange_rate, Decimal("50"))
        self.assertEqual(stored.subtotal_fc, Decimal("400.00"))
        self.assertEqual(stored.total_fc, Decimal("400.00"))
        self.assertEqual(stored.tax_total_fc, Decimal("0.00"))
        # الإجمالي بالأساسي 400 × 50 = 20,000 — محسوبًا من اللقطة المحفوظة.
        self.assertEqual(stored.total, Decimal("20000.00"))

    def test_posting_uses_the_saved_rate(self):
        return_id = self._create_return_via_api()
        resp = self.client.post(f"/api/retail/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        stored = SalesReturn.objects.get(pk=return_id)
        self.assertEqual(stored.status, SalesReturn.Status.POSTED)
        self.assertEqual(stored.total_fc, Decimal("400.00"))
        self.assertEqual(stored.total, Decimal("20000.00"))
