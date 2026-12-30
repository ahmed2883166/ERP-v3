"""بند ١٧ (مسح الموديولات): إلغاء اعتماد كشف منفصل يحفظ قيد العكس على الكشف.

الخدمة كانت تعكس قيد الاستحقاق وتترك `accrual_journal` مشيرًا إلى القيد
المعكوس، فقيد العكس لا يُرى من الكشف. صار يُحفظ في `accrual_reversal_journal`.
"""

from hr.models import ComponentApplication
from hr.services import approve_component_application, cancel_component_application_approval

from .tests_dec27_component_application_accrual import ComponentApplicationAccrualTests


class AccrualReversalLinkTests(ComponentApplicationAccrualTests):
    def test_cancelling_approval_links_the_reversal_entry(self):
        application = self._application()
        approve_component_application(application.pk, actor=self.hr)
        application.refresh_from_db()
        original = application.accrual_journal

        cancel_component_application_approval(application.pk, actor=self.hr)

        application = ComponentApplication.objects.get(pk=application.pk)
        self.assertEqual(application.status, "applied")
        self.assertIsNotNone(application.accrual_reversal_journal_id)
        reversal = application.accrual_reversal_journal
        self.assertEqual(reversal.reversal_of_id, original.pk, "العكس مربوط بالأصل")
        self.assertEqual(reversal.status, "POSTED")
