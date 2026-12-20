"""`is_core` لا يُعدَّل من لوحة الإدارة ولا من الـAPI — مصدره سجل الكود.

`is_core=True` يعني «موديول نواة»: يعدّي حارس تعطيل الموديولات دائمًا،
ويُفعَّل لكل الشركات القائمة في أول `migrate`. أي تعديل له من واجهة يفتح
وحدة كاملة لكل الشركات فورًا، ويبقى شغّالًا حتى أول ترحيل — ثمن كبير جدًا
مقابل نقر بالغلط. القيمة الصحيحة تأتي من `modules/registry.py` وحده.
"""

from django.contrib import admin
from django.test import SimpleTestCase, TestCase

from modules.admin import ModuleAdmin
from modules.models import Module
from modules.serializers import ModuleSerializer
from modules.services import deactivate_module, sync_registry


class ModuleAdminReadOnlyTests(SimpleTestCase):
    def test_admin_does_not_allow_editing_code_or_core(self):
        model_admin = ModuleAdmin(Module, admin.site)
        readonly = set(model_admin.get_readonly_fields(None))
        self.assertIn("is_core", readonly, "is_core لازم يكون للقراءة فقط في لوحة الإدارة")
        self.assertIn("code", readonly, "code لازم يكون للقراءة فقط")

    def test_serializer_reads_is_core_but_never_writes_it(self):
        field = ModuleSerializer().fields["is_core"]
        self.assertTrue(field.read_only, "is_core في الـAPI للقراءة فقط")


class ModuleCoreSourceTests(TestCase):
    def setUp(self):
        sync_registry()

    def test_sync_registry_still_writes_is_core_from_code(self):
        """المصدر الصحيح لازم يفضل شغال: الكود هو اللي يحدد is_core."""
        module = Module.objects.filter(code="retail").first()
        self.assertIsNotNone(module)
        expected = module.is_core
        Module.objects.filter(pk=module.pk).update(is_core=not expected)
        sync_registry()
        module.refresh_from_db()
        self.assertEqual(module.is_core, expected, "sync_registry لازم يرجّع is_core لقيمة السجل")

    def test_deactivate_still_refuses_core_modules(self):
        core = Module.objects.filter(is_core=True).first()
        self.assertIsNotNone(core)
        with self.assertRaisesMessage(ValueError, "موديولات النواة"):
            deactivate_module(self._company(), core.code)

    def _company(self):
        from retail.tests import make_company

        return make_company()[0]
