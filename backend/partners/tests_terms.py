"""اختبارات شروط السداد وخصم العميل (الخدمات + الواجهة)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import PaymentTerm
from partners.services import (
    create_customer_with_opening,
    customer_discount_amount,
    default_payment_term,
    due_date_for,
    ensure_default_payment_terms,
)
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PaymentTermsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"
        self.today = datetime.date.today()

    def test_default_terms_created(self):
        terms = ensure_default_payment_terms(self.company)
        self.assertEqual(len(terms), 5)
        default = default_payment_term(self.company)
        self.assertEqual(default.name, "نقدي")
        self.assertEqual(default.days, 0)
        # التكرار لا يضيف شروطًا جديدة.
        ensure_default_payment_terms(self.company)
        self.assertEqual(PaymentTerm.objects.filter(company=self.company).count(), 5)

    def test_one_default_per_company(self):
        term = PaymentTerm.objects.create(company=self.company, name="آجل 45", days=45, is_default=True)
        self.assertIsNotNone(term.pk)
        # شرط افتراضي ثانٍ مرفوض.
        with self.assertRaises(Exception):
            PaymentTerm.objects.create(company=self.company, name="آجل 90", days=90, is_default=True)

    def test_due_date_from_partner_term(self):
        term = PaymentTerm.objects.create(company=self.company, name="آجل 30", days=30)
        customer = create_customer_with_opening(company=self.company, name="عميل", payment_term=term)
        self.assertEqual(due_date_for(customer, self.today), self.today + datetime.timedelta(days=30))

    def test_due_date_without_term_uses_company_default(self):
        # مهلة الشركة الافتراضية 30 يومًا (قرار 11 ديسمبر: فاتورة آجلة
        # كانت تستحق في يومها لأن الافتراضي «نقدي»).
        customer = create_customer_with_opening(company=self.company, name="عميل")
        self.assertEqual(due_date_for(customer, self.today), self.today + datetime.timedelta(days=30))

    def test_due_date_no_partner_is_invoice_date(self):
        self.assertEqual(due_date_for(None, self.today), self.today)

    def test_customer_discount_percent_first(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل", discount_percent=Decimal("10"), discount_fixed=Decimal("50")
        )
        self.assertEqual(customer_discount_amount(customer, Decimal("1000")), Decimal("100"))

    def test_customer_discount_fixed_when_no_percent(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", discount_fixed=Decimal("50"))
        self.assertEqual(customer_discount_amount(customer, Decimal("1000")), Decimal("50"))

    def test_customer_discount_fixed_capped_at_subtotal(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", discount_fixed=Decimal("500"))
        self.assertEqual(customer_discount_amount(customer, Decimal("120")), Decimal("120"))

    def test_customer_discount_none_is_zero(self):
        customer = create_customer_with_opening(company=self.company, name="عميل")
        self.assertEqual(customer_discount_amount(customer, Decimal("1000")), Decimal("0"))

    def test_payment_terms_endpoint_creates_defaults_on_list(self):
        resp = self.client.get(f"/api/partners/payment-terms/{self.qs}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data), 5)

    def test_payment_terms_route_create_regression(self):
        """Regression: route registration must support creating a term."""
        resp = self.client.post(
            f"/api/partners/payment-terms/{self.qs}",
            {"name": "آجل 45", "days": 45, "is_default": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["name"], "آجل 45")
        self.assertEqual(resp.data["days"], 45)
        self.assertTrue(PaymentTerm.objects.filter(company=self.company, name="آجل 45", days=45).exists())

    def test_customer_create_with_discount_and_term(self):
        term = PaymentTerm.objects.create(company=self.company, name="آجل 15", days=15)
        resp = self.client.post(
            "/api/partners/customers/",
            {
                "name": "عميل جديد",
                "credit_limit": 1000,
                "discount_percent": 5,
                "payment_term": term.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["discount_percent"]), Decimal("5"))
        self.assertEqual(resp.data["payment_term"], term.pk)

    def test_supplier_create_with_term(self):
        term = PaymentTerm.objects.create(company=self.company, name="آجل 60", days=60)
        resp = self.client.post(
            "/api/partners/suppliers/",
            {
                "name": "مورّد جديد",
                "payment_term": term.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["payment_term"], term.pk)
