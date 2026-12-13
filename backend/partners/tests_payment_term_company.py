"""PAY-01: شرط سداد تابع لشركة أخرى لا يُستخدم لشريك.

إنشاء عميل/مورّد بشرط شركة أخرى يُرفض (خدمة وواجهة)، وتعديل
شريك قائم لشرط أجنبي يُرفض ويبقى شرطه الأصلي، وتاريخ الاستحقاق
يتجاهل شرطًا أجنبيًا محفوظًا من بيانات قديمة.
"""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import create_company_with_setup

from .models import Customer, PaymentTerm, Supplier
from .services import (
    create_customer_with_opening,
    create_supplier_with_opening,
    due_date_for,
)
from .tests_terms import make_company


class PaymentTermCompanyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        self.foreign_term = PaymentTerm.objects.create(company=self.other, name="آجل 90", days=90)
        self.own_term = PaymentTerm.objects.create(company=self.company, name="آجل 30", days=30)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.qs = f"?company={self.company.pk}"

    def test_service_create_customer_foreign_term_refused(self):
        with self.assertRaises(ValueError):
            create_customer_with_opening(company=self.company, name="عميل", payment_term=self.foreign_term)
        self.assertFalse(Customer.objects.filter(company=self.company).exists())

    def test_service_create_supplier_foreign_term_refused(self):
        with self.assertRaises(ValueError):
            create_supplier_with_opening(company=self.company, name="مورّد", payment_term=self.foreign_term)
        self.assertFalse(Supplier.objects.filter(company=self.company).exists())

    def test_api_create_customer_foreign_term_refused(self):
        resp = self.client.post(
            f"/api/partners/customers/{self.qs}",
            {"name": "عميل", "payment_term": self.foreign_term.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Customer.objects.filter(company=self.company).exists())

    def test_api_create_supplier_foreign_term_refused(self):
        resp = self.client.post(
            f"/api/partners/suppliers/{self.qs}",
            {"name": "مورّد", "payment_term": self.foreign_term.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Supplier.objects.filter(company=self.company).exists())

    def test_api_update_to_foreign_term_refused_keeps_original(self):
        customer = create_customer_with_opening(company=self.company, name="عميل", payment_term=self.own_term)
        resp = self.client.patch(
            f"/api/partners/customers/{customer.pk}/{self.qs}",
            {"payment_term": self.foreign_term.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        customer.refresh_from_db()
        self.assertEqual(customer.payment_term_id, self.own_term.pk)

    def test_due_date_ignores_foreign_term(self):
        # شرط أجنبي محفوظ مباشرة (بيانات قديمة): الاستحقاق لا يأخذ
        # أيامه التسعين، بل الافتراضي نقدي (0 يوم).
        customer = Customer.objects.create(company=self.company, name="عميل", payment_term=self.foreign_term)
        today = datetime.date.today()
        # الشرط الأجنبي يُهمَل، فيُطبَّق الافتراضي: مهلة الشركة 30 يومًا.
        self.assertEqual(due_date_for(customer, today), today + datetime.timedelta(days=30))
        own = Customer.objects.create(company=self.company, name="عميل آخر", payment_term=self.own_term)
        self.assertEqual(due_date_for(own, today), today + datetime.timedelta(days=30))
