"""عكس فاتورة شراء مباشرة بضريبة غير قابلة للاسترداد: دفتر المخزون = 1200.

الضريبة غير القابلة للاسترداد تُرسمل على تكلفة الوحدة عند الترحيل،
فكان عكس الفاتورة يسحب الكمية بسعر البند وحده ويترك نصيب الضريبة في
متوسط التكلفة: دفتر المخزون أعلى من 1200 بعد العكس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart, trial_balance
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules, activate_module
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import stock_value
from retail.models import Product
from tax.models import TaxCode

from .models import PurchaseInvoice
from .services import reverse_purchase_invoice

Y = datetime.date.today().year
TODAY = str(datetime.date.today())


def _balance(company, code):
    rows = trial_balance(company, datetime.date(Y, 1, 1), datetime.date(Y, 12, 31))["rows"]
    for row in rows:
        if row["code"] == code:
            return (Decimal(row["debit"] or 0) - Decimal(row["credit"] or 0)).quantize(Decimal("0.01"))
    return Decimal("0.00")


class NonRecoverableReversalTests(TestCase):
    def _setup(self, method):
        company = create_company_with_setup(name=f"شركة {method}")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "retail")
        activate_module(company, "purchasing")
        activate_module(company, "tax")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        create_fiscal_year(company, Y)
        user = User.objects.create_user(
            username=f"admin_{method}", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        client = APIClient()
        client.force_authenticate(user=user)
        supplier = create_supplier_with_opening(company=company, name=f"مورّد {method}", opening_balance=0)
        product = Product.objects.create(
            company=company,
            name=f"صنف {method}",
            sku=f"SKU-{method}",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=method,
        )
        tax = TaxCode.objects.create(
            company=company, code=f"NR{method}", name="غير قابلة", rate=Decimal("14"), is_recoverable=False
        )
        return company, branch, user, client, supplier, product, tax

    def _invoice(self, client, supplier, product, qty, unit, tax=None):
        line = {"product": product.pk, "quantity": str(qty), "unit_cost": str(unit)}
        if tax is not None:
            line["tax_rate"] = "14"
            line["tax_code"] = tax.pk
        branch = product.company.branches.filter(is_main=True).first()
        resp = client.post(
            "/api/purchasing/invoices/",
            {"branch": branch.pk, "supplier": supplier.pk, "invoice_date": TODAY, "lines": [line]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/")
        self.assertEqual(posted.status_code, 200, posted.content)
        return PurchaseInvoice.objects.get(pk=resp.data["id"])

    def _assert_book_equals_gl(self, company, branch, product, label):
        self.assertEqual(
            _balance(company, "1200"),
            stock_value(company, branch, product).quantize(Decimal("0.01")),
            f"{label}: دفتر المخزون لا يساوي 1200",
        )

    def _run_blended(self, method):
        company, branch, user, client, supplier, product, tax = self._setup(method)
        first = self._invoice(client, supplier, product, 3, "33.33", tax)
        self._invoice(client, supplier, product, 3, "50")
        self._assert_book_equals_gl(company, branch, product, "قبل العكس")
        reverse_purchase_invoice(first, user=user)
        self._assert_book_equals_gl(company, branch, product, "بعد العكس")
        self.assertEqual(_balance(company, "1200"), Decimal("150.00"))

    def test_avg_reversal_keeps_book_equal_to_gl(self):
        self._run_blended("AVG")

    def test_fifo_reversal_keeps_book_equal_to_gl(self):
        self._run_blended("FIFO")

    def test_single_nonrecoverable_invoice_reversal_zeroes_both(self):
        company, branch, user, client, supplier, product, tax = self._setup("AVG")
        invoice = self._invoice(client, supplier, product, 3, "33.33", tax)
        self.assertEqual(_balance(company, "1200"), Decimal("113.99"))
        reverse_purchase_invoice(invoice, user=user)
        self.assertEqual(_balance(company, "1200"), Decimal("0.00"))
        self.assertEqual(stock_value(company, branch, product).quantize(Decimal("0.01")), Decimal("0.00"))
