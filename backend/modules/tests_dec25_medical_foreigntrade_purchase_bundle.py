"""بند ٢٠ — شراء الطبي والخارجي يفتح بترخيص النشاط نفسه لا بترخيص زيادة.

المشتريات كانت موديول نشاط مستقل، فعميل بترخيص «طبي» فقط لا يقدر يشتري
مستلزماته، و«استيراد وتصدير» لا يقدر يشتري بضاعته. القرار: المشتريات حزمة
مع النشاط (نفس مبدأ المطعم — بند ٢٩).
"""

from django.test import TestCase

from core.services import create_company_with_setup
from modules.models import CompanyModule
from modules.services import activate_activity, get_company_menus


class PurchaseBundledWithActivityTests(TestCase):
    def _active_codes(self, company):
        return set(CompanyModule.objects.filter(company=company, is_active=True).values_list("module__code", flat=True))

    def test_medical_activity_opens_purchasing(self):
        company = create_company_with_setup(name="عيادة")
        activate_activity(company, "medical")
        self.assertIn("purchasing", self._active_codes(company))

    def test_medical_company_gets_no_retail_menus(self):
        """حزمة المشتريات لا تجرّ شاشات التجزئة لعميل طبي.

        المطلوب إخفاء الشاشات لا إيقاف موديول التجزئة: المطعم يعتمد على
        موديول التجزئة للأصناف (بند ٢٩) وشاشاته مخفية بنفس القاعدة.
        """
        company = create_company_with_setup(name="عيادة بلا تجزئة")
        activate_activity(company, "medical")
        codes = self._active_codes(company)
        self.assertIn("purchasing", codes)
        paths = {menu["path"] for menu in get_company_menus(company)}
        self.assertIn("/purchasing/invoices", paths)
        for hidden in ("/retail/pos", "/retail/products", "/reports/sales-by-product", "/warehouses/warehouses"):
            self.assertNotIn(hidden, paths)

    def test_foreigntrade_activity_opens_purchasing(self):
        company = create_company_with_setup(name="مستورد")
        activate_activity(company, "foreigntrade")
        self.assertIn("purchasing", self._active_codes(company))
