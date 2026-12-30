"""تاريخ قيد العكس في وساطة النقل: يوم العكس لا تاريخ المستند (سياسة L-003).

قبل الإصلاح كانت عكوس المطالبة/سدادها/عهدة السائق/الدفعة المقدمة/التسوية/
صرف التأمين/مصروف الرحلة/إثبات التكلفة تُؤرَّخ بتاريخ المستند الأصلي:

- فتصير الفترة الأصلية صافية صفرًا كأن الحركة لم تقع، بينما تقارير
  المستندات تعرضها قائمة؛
- وترفض بعد إقفال شهر المستند نهائيًا (reverse_journal يرفض الترحيل في
  فترة مقفلة)، ولا بارامتر تاريخ في المسار يحرّك العكس.

الآن تاريخ العكس = يوم العكس (أو تاريخ صريح لا يسبق المستند)، وإن كانت
فترة اليوم مقفلة فأول يوم مفتوح بعده.
"""

import datetime

from core.clock import today as clock_today

from .models import OwnerAdvance
from .services import reverse_owner_advance
from .tests import LogisticsBase


class ReversalEntryDateTests(LogisticsBase):
    def _advance(self, advance_date):
        resp = self.client.post(
            "/api/logistics/owner-advances/",
            {
                "owner": self.owner.pk,
                "amount": "3000",
                "advance_date": str(advance_date),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _reversal_entry(self, advance_id):
        advance = OwnerAdvance.objects.get(pk=advance_id)
        return advance.treasury_transaction.journal_entry.reversals.get()

    def test_reversal_lands_on_reversal_day_not_document_day(self):
        """سلفة مؤرخة قبل شهر: العكس بتاريخ النهاردة لا بتاريخ السلفة."""
        advance_id = self._advance(clock_today() - datetime.timedelta(days=30))
        reverse_owner_advance(advance_id, company=self.company, actor=self.admin)
        self.assertEqual(self._reversal_entry(advance_id).entry_date, clock_today())

    def test_explicit_reversal_date_is_honoured(self):
        """تاريخ عكس صريح داخل فترة مفتوحة يُستخدم كما هو."""
        advance_id = self._advance(clock_today() - datetime.timedelta(days=30))
        chosen = clock_today() - datetime.timedelta(days=2)
        reverse_owner_advance(advance_id, company=self.company, actor=self.admin, entry_date=chosen)
        self.assertEqual(self._reversal_entry(advance_id).entry_date, chosen)

    def test_reversal_date_cannot_precede_the_document(self):
        """تاريخ عكس يسبق المستند مرفوض — لا يُعكس مستند قبل وقوعه."""
        document_date = clock_today() - datetime.timedelta(days=10)
        advance_id = self._advance(document_date)
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ القيد الأصلي"):
            reverse_owner_advance(
                advance_id,
                company=self.company,
                actor=self.admin,
                entry_date=document_date - datetime.timedelta(days=1),
            )
        advance = OwnerAdvance.objects.get(pk=advance_id)
        # السلفة لم تُعكس: حالتها تبقى مفتوحة (لا توجد حالة POSTED في الموديل).
        self.assertEqual(advance.status, OwnerAdvance.Status.OPEN)
