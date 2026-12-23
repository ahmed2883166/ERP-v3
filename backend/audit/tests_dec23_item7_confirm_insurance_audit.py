"""بند ٧ — إقفال سنة مالية مع تأكيد «مسودة تأمين لوجستيات» كان ينهار.

السبب: `close_fiscal_year` يكتب حدث تدقيق بالإجراء
`confirm_logistics_insurance_draft` (٣٣ حرفًا) بينما عمود `AuditLog.action`
كان `varchar(32)`، فترفض قاعدة البيانات الإدراج ويسقط الإقفال كله بخطأ
قاعدة بيانات بدل أن يُقفل.

التثبيت هنا على مستويين: كل قيمة إجراء في النموذج لازم تدخل في طول العمود
(حتى لا يتكرر الصنف مع إجراء طويل جديد)، والحدث نفسه يُكتب ويُقرأ.
"""

from django.test import TestCase

from audit.models import AuditLog
from audit.services import log_action
from retail.tests import make_company


class AuditActionLengthTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def test_every_action_value_fits_the_column(self):
        limit = AuditLog._meta.get_field("action").max_length
        too_long = [value for value, _label in AuditLog.Action.choices if len(value) > limit]
        self.assertEqual(too_long, [], f"قيم إجراء أطول من العمود ({limit})")

    def test_confirm_logistics_insurance_draft_is_loggable(self):
        action = AuditLog.Action.CONFIRM_LOGISTICS_INSURANCE_DRAFT
        self.assertEqual(action.value, "confirm_logistics_insurance_draft")
        log_action(
            user=self.admin,
            company=self.company,
            action=action,
            resource_type="fiscal_year",
            object_id=1,
            label="سنة اختبار",
            details={"fiscal_year": "سنة اختبار"},
        )
        row = AuditLog.objects.filter(
            company=self.company,
            action="confirm_logistics_insurance_draft",
        ).first()
        self.assertIsNotNone(row, "حدث تأكيد مسودة التأمين لم يُكتب")
        self.assertEqual(row.resource_type, "fiscal_year")
