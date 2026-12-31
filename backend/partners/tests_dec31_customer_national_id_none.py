"""الرقم القومي: تمرير `None` صراحةً للخدمة يُطبَّع إلى فراغ لا ينفجر.

عمود `national_id` في القاعدة NOT NULL بلا default (`blank=True` يعني أن
الشاشة تقبل فراغًا، لا أن القاعدة تقبل NULL). مسار الشاشة يمرّر `""`
دائمًا — مُتحقَّق في `test_screen_path_accepts_missing_national_id` — لكن
مستوردًا أو سكربتًا يمرّر `None` كان يرمي
`null value in column "national_id"` من القاعدة بلا رسالة مفهومة.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.models import Customer
from partners.services import create_customer_with_opening
from retail.tests import make_company


class CustomerNationalIdNoneTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def test_service_accepts_explicit_none(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل مستورد", opening_balance=0, national_id=None
        )
        customer.refresh_from_db()
        self.assertEqual(customer.national_id, "")
        self.assertEqual(customer.name, "عميل مستورد")

    def test_service_keeps_a_given_national_id(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل برقم", opening_balance=0, national_id="29001011234567"
        )
        self.assertEqual(customer.national_id, "29001011234567")

    def test_opening_balance_with_explicit_none_still_posts(self):
        customer = create_customer_with_opening(
            company=self.company,
            name="عميل برصيد",
            opening_balance=Decimal("1500"),
            national_id=None,
        )
        customer.refresh_from_db()
        self.assertEqual(customer.national_id, "")
        self.assertEqual(customer.opening_balance, Decimal("1500"))

    def test_screen_path_accepts_missing_national_id(self):
        client = APIClient()
        client.force_authenticate(self.user)
        for payload in ({"name": "بلا حقل"}, {"name": "بلا حقل ٢", "national_id": None}):
            response = client.post(
                f"/api/partners/customers/?company={self.company.pk}",
                {**payload, "opening_balance": "0"},
                format="json",
            )
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data["national_id"], "")
        self.assertEqual(Customer.objects.filter(company=self.company).count(), 2)
