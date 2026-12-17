"""مراجعة 16 ديسمبر — البند ٨٨: تعطيل موديول قوائم الأسعار يجب أن يوقف
التسعير نفسه، وتفعيل موديول غير متاح يجب أن يُرفض، وموديول حُذف من السجل
يجب أن يخرج من المتاح.
"""

from decimal import Decimal

from django.test import TestCase

from modules.models import Module
from modules.services import activate_module, sync_registry
from price_lists.models import PriceList, PriceListLine
from price_lists.services import resolve_price
from retail.models import Product
from retail.tests import make_company


class PriceListModuleGateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="S1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
            tax_rate=Decimal("0"),
        )
        cls.plist = PriceList.objects.create(company=cls.company, name="بيع", kind=PriceList.Kind.SALE, is_default=True)
        PriceListLine.objects.create(price_list=cls.plist, product=cls.product, price=Decimal("33"))

    def _set_module(self, active):
        Module.objects.filter(code="price_lists").update(is_available=True)
        Module.objects.filter(code="price_lists").first()
        from modules.models import CompanyModule

        module = Module.objects.get(code="price_lists")
        CompanyModule.objects.update_or_create(company=self.company, module=module, defaults={"is_active": active})

    def test_active_module_prices_from_the_list(self):
        self._set_module(True)
        self.assertEqual(
            resolve_price(company=self.company, kind="SALE", product=self.product),
            Decimal("33"),
        )

    def test_inactive_module_stops_pricing(self):
        self._set_module(False)
        self.assertIsNone(
            resolve_price(company=self.company, kind="SALE", product=self.product),
            "موديول قوائم الأسعار معطّل وما زال التسعير يعمل",
        )


class ActivateModuleAvailabilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def test_unavailable_module_cannot_be_activated(self):
        sync_registry()
        Module.objects.filter(code="budgets").update(is_available=False)
        with self.assertRaises(ValueError):
            activate_module(self.company, "budgets")

    def test_module_removed_from_registry_leaves_the_available_set(self):
        Module.objects.create(code="ghost_module", name_ar="موديول محذوف", is_available=True)
        sync_registry()
        self.assertFalse(Module.objects.get(code="ghost_module").is_available)
