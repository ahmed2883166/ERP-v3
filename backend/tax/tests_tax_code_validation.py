"""TAX-01/TAX-02: تصنيف الأكواد وسريانها عند إنشاء الفواتير."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, Stock
from tax.models import TaxCode
from tax.services import seed_tax_codes


class TaxCodeValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="admin",
            password="x",
            role=User.Role.ADMIN,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = timezone.localdate()
        cls.codes = {c.code: c for c in seed_tax_codes(cls.company)}

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _sales_invoice(self, line, invoice_date=None):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(invoice_date or self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100", **line}],
        }
        return self.client.post("/api/retail/invoices/", body, format="json")

    def _purchase_invoice(self, line, invoice_date=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(invoice_date or self.today),
            "lines": [{"product": self.product.pk, "quantity": "1", "unit_cost": "50", **line}],
        }
        return self.client.post("/api/purchasing/invoices/", body, format="json")

    def _make_code(self, code, **kwargs):
        defaults = {"company": self.company, "code": code, "name": code, "rate": Decimal("14")}
        defaults.update(kwargs)
        return TaxCode.objects.create(**defaults)

    def test_expired_code_rejected_on_sales_and_purchase(self):
        expired = self._make_code("OLD-14", valid_to=self.today - datetime.timedelta(days=1))
        resp = self._sales_invoice({"tax_code": expired.pk})
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self._purchase_invoice({"tax_code": expired.pk})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_future_and_inactive_code_rejected(self):
        future = self._make_code("NEW-14", valid_from=self.today + datetime.timedelta(days=1))
        resp = self._sales_invoice({"tax_code": future.pk})
        self.assertEqual(resp.status_code, 400, resp.content)
        inactive = self._make_code("OFF-14", is_active=False)
        resp = self._purchase_invoice({"tax_code": inactive.pk})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_code_effective_on_invoice_date_accepted(self):
        # كود منتهٍ اليوم لكنه كان ساريًا بتاريخ فاتورة سابقة يُقبل.
        code = self._make_code(
            "HIST-14",
            valid_from=self.today - datetime.timedelta(days=60),
            valid_to=self.today - datetime.timedelta(days=30),
        )
        resp = self._sales_invoice({"tax_code": code.pk}, invoice_date=self.today - datetime.timedelta(days=45))
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["lines"][0]["tax_rate"]), Decimal("14"))

    def test_matching_explicit_rate_accepted(self):
        resp = self._purchase_invoice({"tax_code": self.codes["VAT-5-SCHEDULE"].pk, "tax_rate": "5"})
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_code_ending_30_june_refused_for_1_july_invoice(self):
        year = self.today.year
        code = self._make_code(
            "MIDYEAR-14",
            valid_from=datetime.date(year, 1, 1),
            valid_to=datetime.date(year, 6, 30),
        )
        resp = self._sales_invoice({"tax_code": code.pk}, invoice_date=datetime.date(year, 7, 1))
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self._purchase_invoice({"tax_code": code.pk}, invoice_date=datetime.date(year, 7, 1))
        self.assertEqual(resp.status_code, 400, resp.content)
        # وفاتورة 30 يونيو نفسها (آخر يوم سريان) تُقبل.
        resp = self._sales_invoice({"tax_code": code.pk}, invoice_date=datetime.date(year, 6, 30))
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_editing_code_rate_does_not_change_past_invoice(self):
        code = self.codes["VAT-14"]
        resp = self._sales_invoice({"tax_code": code.pk})
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("14.00"))
        # تعديل نسبة الكود بعدها لا يمس أرقام الفاتورة السابقة:
        # النسبة المخزنة على البند لقطة وقت الإنشاء.
        resp = self.client.patch(f"/api/tax/tax-codes/{code.pk}/", {"rate": "15"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(f"/api/retail/invoices/{invoice_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["lines"][0]["tax_rate"]), Decimal("14"))
        self.assertEqual(Decimal(resp.data["tax_total"]), Decimal("14.00"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("114.00"))

    def test_inconsistent_classification_rejected(self):
        for payload in (
            {"code": "X1", "name": "معفاة بنسبة", "rate": "14", "category": "EXEMPT", "is_recoverable": False},
            {"code": "X2", "name": "صفر بنسبة", "rate": "5", "category": "ZERO_RATED", "is_recoverable": True},
            {"code": "X3", "name": "جدول قابل", "rate": "5", "category": "SCHEDULE", "is_recoverable": True},
            {"code": "X4", "name": "معفاة قابلة", "rate": "0", "category": "EXEMPT", "is_recoverable": True},
        ):
            resp = self.client.post("/api/tax/tax-codes/", payload, format="json")
            self.assertEqual(resp.status_code, 400, (payload, resp.content))
        self.assertFalse(TaxCode.objects.filter(company=self.company, code__startswith="X").exists())
