"""بند ١٣ (متوسط) — حساب عابر الجمارك مربوط افتراضيًا وظاهر في إعدادات الشركة.

السيناريو من تقرير التجارة الخارجية (2026-12-22): أول ترحيل بيان جمركي
لشركة جديدة يُرفض «اربطه من إعدادات الشركة» ولا طريق في البرنامج لربطه،
والكود المستخدم في الاختبارات 1230 اسمه في الدليل «ذمم غير مفوترة».
"""

from django.test import TestCase

from accounting.services import seed_default_chart
from core.serializers import CompanySerializer
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from modules.services import activate_activity, activate_core_modules


class CustomsTransitDefaultBindingTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة استيراد جديدة")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)

    def test_activating_foreigntrade_binds_a_dedicated_asset_account(self):
        self.assertIsNone(self.company.customs_transit_account_id)
        activate_activity(self.company, "foreigntrade")
        self.company.refresh_from_db()
        account = self.company.customs_transit_account
        self.assertIsNotNone(account)
        self.assertEqual(account.code, "1235")
        self.assertEqual(account.kind, account.Kind.ASSET)

    def test_binding_is_not_overwritten_when_already_set(self):
        from accounting.services import get_or_create_account

        custom = get_or_create_account(self.company, "1240")
        self.company.customs_transit_account = custom
        self.company.save(update_fields=["customs_transit_account"])
        activate_activity(self.company, "foreigntrade")
        self.company.refresh_from_db()
        self.assertEqual(self.company.customs_transit_account_id, custom.pk)

    def test_company_settings_expose_the_customs_account(self):
        activate_activity(self.company, "foreigntrade")
        self.company.refresh_from_db()
        data = CompanySerializer(instance=self.company).data
        self.assertIn("customs_transit_account", data)
        self.assertEqual(data["customs_transit_account"], self.company.customs_transit_account_id)
        self.assertNotIn("customs_transit_account", CompanySerializer.Meta.read_only_fields)
