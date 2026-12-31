"""اختبارات خصم العميل التلقائي + تاريخ الاستحقاق + حد الائتمان."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules, activate_activity
from partners.models import PaymentTerm
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, Stock
from retail.services import create_customer_advance, customer_outstanding
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def make_approver(company, branch):
    roles = seed_default_roles(company)
    approver = User.objects.create_user(
        username="approver", password="<redacted>", role=User.Role.ACCOUNTANT, company=company, branch=branch
    )
    assign_role(approver, roles["accountant"], company, branch)
    return approver


class CustomerDiscountAndCreditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.today = str(datetime.date.today())
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("100"))

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()

    def _customer(self, **kw):
        return create_customer_with_opening(company=self.company, **kw)

    def _create_invoice(self, customer, quantity="2", **extra):
        body = {
            "branch": self.branch.pk,
            "customer": customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        body.update(extra)
        return self.client.post("/api/retail/invoices/", body, format="json")

    def _post_approved(self, invoice_id, allow_over_limit=False):
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        assert resp.status_code == 200, resp.content
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        assert resp.status_code == 200, resp.content
        self.client.force_authenticate(user=self.user)
        return self.client.post(
            f"/api/retail/invoices/{invoice_id}/post/",
            {"allow_over_limit": allow_over_limit} if allow_over_limit else {},
            format="json",
        )

    def test_customer_percent_discount_applies_automatically(self):
        customer = self._customer(name="عميل", discount_percent=Decimal("10"))
        resp = self._create_invoice(customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["discount_total"]), Decimal("20"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("180"))

    def test_explicit_discount_overrides_customer_discount(self):
        customer = self._customer(name="عميل", discount_percent=Decimal("10"))
        resp = self._create_invoice(customer, discount_total="5")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["discount_total"]), Decimal("5"))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("195"))

    def test_no_customer_discount_means_zero(self):
        customer = self._customer(name="عميل")
        resp = self._create_invoice(customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["discount_total"]), Decimal("0"))

    def test_due_date_from_customer_term(self):
        term = PaymentTerm.objects.create(company=self.company, name="آجل 30", days=30)
        customer = self._customer(name="عميل", payment_term=term)
        resp = self._create_invoice(customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        expected = datetime.date.today() + datetime.timedelta(days=30)
        self.assertEqual(resp.data["due_date"], str(expected))

    def test_credit_limit_refuses_over_limit_posting(self):
        customer = self._customer(name="عميل", credit_limit=Decimal("100"))
        resp = self._create_invoice(customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_approved(resp.data["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حد الائتمان", str(resp.data))

    def test_credit_limit_counts_allocatable_advance(self):
        # دفعة مقدمة 150 تغطي جزءًا من فاتورة 200 وحد الائتمان 100:
        # المستحق الصافي 50 فقط، فالبيع مغطى ولا يُرفض (M-087).
        customer = self._customer(name="عميل", credit_limit=Decimal("100"))
        create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            amount=Decimal("150"),
            advance_date=datetime.date.today(),
            created_by=self.user,
        )
        resp = self._create_invoice(customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_approved(resp.data["id"])
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_credit_limit_override_with_approve_permission(self):
        customer = self._customer(name="عميل", credit_limit=Decimal("100"))
        resp = self._create_invoice(customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_approved(resp.data["id"], allow_over_limit=True)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("200"))

    def test_credit_limit_zero_means_unlimited(self):
        customer = self._customer(name="عميل", credit_limit=Decimal("0"))
        resp = self._create_invoice(customer)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self._post_approved(resp.data["id"])
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_cash_invoice_ignores_credit_limit(self):
        customer = self._customer(name="عميل", credit_limit=Decimal("100"))
        body = {
            "branch": self.branch.pk,
            "customer": customer.pk,
            "payment_method": "CASH",
            "treasury_account": self.cash.pk,
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "5", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        # الفاتورة النقدية تحتاج اعتمادًا مثل الآجلة، لكن الترحيل لا يرفضها
        # لتجاوز حد الائتمان (الحد للآجل فقط).
        resp = self._post_approved(resp.data["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
