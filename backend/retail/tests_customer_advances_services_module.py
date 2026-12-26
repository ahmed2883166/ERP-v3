"""شاشة الدفعات المقدمة وموديول الخدمات.

بلاغ المالك (٢٦/١٢): شاشة «الدفعات المقدمة من العملاء» كانت تعرض تحذير
«وحدة الخدمات غير مفعّلة لهذه الشركة». السبب أن الشاشة تطلب
``/services/contracts/`` دائمًا لتعبئة قائمة «عقد الخدمة» الاختيارية،
وذلك المسار يخص موديول الخدمات فيرد 403 لشركة خدماتها متوقفة.

الاختبار يثبت الطرفين: بيانات الشاشة نفسها (موديول التجزئة/العملاء) تعمل
وموديول الخدمات متوقف، والمسار الذي كان يسبب التحذير هو وحده المرفوض —
فالواجهة لا يجوز أن تطلبه بلا شرط.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from modules.models import CompanyModule
from permissions.services import invalidate_module_cache
from retail.tests import make_company

ADVANCES_URL = "/api/retail/customer-advances/"
SERVICE_CONTRACTS_URL = "/api/services/contracts/"


class CustomerAdvancesWithoutServicesModuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def setUp(self):
        # شركة نشاطها تجارة وحدها: موديول الخدمات غير مفعّل عندها.
        CompanyModule.objects.filter(company=self.company, module__code="services").update(is_active=False)
        invalidate_module_cache()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_services_module_is_inactive_for_this_company(self):
        self.assertFalse(
            CompanyModule.objects.filter(company=self.company, module__code="services", is_active=True).exists()
        )

    def test_customer_advances_list_works_without_services_module(self):
        resp = self.client.get(ADVANCES_URL, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_service_contracts_endpoint_is_the_blocked_one(self):
        """المصدر الوحيد للتحذير: مسار الخدمات — والواجهة صارت لا تطلبه."""
        resp = self.client.get(SERVICE_CONTRACTS_URL, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("غير مفعّلة", str(resp.data.get("detail", "")))
