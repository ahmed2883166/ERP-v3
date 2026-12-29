"""كائن شركة أخرى يرد 404 لا 403 (بند ١١ — ٢٨ كانون الأول ٢٠٢٦).

القراءة كانت 404 بينما الحذف/التعديل يردان 403، فيُستدل بوجود الرقم. الحارس
هنا يثبت أن الأفعال كلها 404 (أو 405 لطريقة غير مسموحة في الـviewset)،
فلا يكشف أي فعل وجود كائن شركة أخرى.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import create_company_with_setup
from partners.models import Customer
from retail.models import Product
from retail.tests import make_company, unique_company_name


class CrossCompanyObjectTests(TestCase):
    def setUp(self):
        self.company_a, self.branch_a, self.user_a = make_company()
        self.company_b = create_company_with_setup(name=unique_company_name())
        self.client = APIClient()
        self.client.force_authenticate(user=self.user_a)

    def test_customer_of_another_company_is_not_found_on_any_action(self):
        customer = Customer.objects.create(company=self.company_b, name="عميل شركة ب")
        url = f"/api/partners/customers/{customer.pk}/?company={self.company_a.pk}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {"name": "تعديل"}, format="json").status_code, 404)
        # الـviewset لا يسمح بالحذف أصلًا: 405 لا تكشف وجود الرقم.
        self.assertEqual(self.client.delete(url).status_code, 405)

    def test_product_of_another_company_is_not_found_on_any_action(self):
        product = Product.objects.create(company=self.company_b, name="صنف شركة ب", sku="XB-1")
        url = f"/api/retail/products/{product.pk}/?company={self.company_a.pk}"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.patch(url, {"name": "تعديل"}, format="json").status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
