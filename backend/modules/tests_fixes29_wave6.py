"""fixes29 wave6 — modules: لا يُوقف موديول تعتمد عليه موديولات نشطة."""

from django.test import TestCase

from core.services import create_company_with_setup
from modules.models import CompanyModule, Module
from modules.services import activate_module, deactivate_module, sync_registry


class DeactivateDependencyTests(TestCase):
    def setUp(self):
        sync_registry()
        self.company = create_company_with_setup(name="شركة الموديولات", currency_code="EGP", country="EG")
        # موديول أب وموديول يعتمد عليه، كلاهما نشط.
        self.base, _ = Module.objects.get_or_create(
            code="test_base", defaults={"name_ar": "أساس تجريبي", "name_en": "Test base", "is_available": True}
        )
        self.dependent, _ = Module.objects.get_or_create(
            code="test_dependent",
            defaults={
                "name_ar": "تابع تجريبي",
                "name_en": "Test dependent",
                "is_available": True,
                "dependencies": ["test_base"],
            },
        )
        self.dependent.dependencies = ["test_base"]
        self.dependent.save(update_fields=["dependencies"])
        activate_module(self.company, "test_base")
        activate_module(self.company, "test_dependent")

    def test_cannot_deactivate_a_module_an_active_module_depends_on(self):
        with self.assertRaises(ValueError) as ctx:
            deactivate_module(self.company, "test_base")
        self.assertIn("test_dependent", str(ctx.exception))
        self.assertTrue(CompanyModule.objects.filter(company=self.company, module=self.base, is_active=True).exists())

    def test_can_deactivate_after_the_dependent_is_off(self):
        deactivate_module(self.company, "test_dependent")
        deactivate_module(self.company, "test_base")
        self.assertFalse(CompanyModule.objects.filter(company=self.company, module=self.base, is_active=True).exists())
