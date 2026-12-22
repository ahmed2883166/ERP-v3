"""ارتداد ثانٍ لشيك قديم غير مربوط بإيصال/دفعة — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية متوسط #٨: مسار «قيد سبق عكسه ثم عُكس عكسُه» في
`reverse_journal` ينادي نفسه على قيد الإعادة، وكان يمرّر
`_asset_replacement_reversal` و`_document_reversal` وينسى
`_cheque_bounce_reversal`. في شيك قديم لا إيصال ولا دفعة تربطه لا يوجد
مستند خزينة يعيد الحالة، فيعتمد `_sync_documents_with_reversal` على العَلم
وحده — ويُسقَط فيبقى الشيك «محصَّلًا» بعد ارتداده الثاني رغم عكس قيده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import post_journal, reverse_journal
from cheques.models import Cheque
from retail.tests import make_company


class SecondBounceFlagTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()

    def test_second_bounce_marks_cheque_bounced(self):
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 6, 10),
            description="تحصيل شيك قديم",
            lines=[
                {"account": "1000", "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": "1100", "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            created_by=self.user,
        )
        cheque = Cheque.objects.create(
            company=self.company,
            branch=self.branch,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="OLD-1",
            bank_name="بنك اختبار",
            amount=Decimal("500"),
            issue_date=datetime.date(2026, 6, 1),
            due_date=datetime.date(2026, 6, 10),
            status=Cheque.Status.CLEARED,
            journal_entry=entry,
        )

        # ارتداد أول.
        first_reversal = reverse_journal(entry, created_by=self.user, _cheque_bounce_reversal=True)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        # عكس الارتداد: الشيك يعود محصَّلًا والقيد الأصلي فعّال.
        reverse_journal(first_reversal, created_by=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

        # ارتداد ثانٍ: يمرّ من مسار النداء التكراري على قيد الإعادة.
        reverse_journal(entry, created_by=self.user, _cheque_bounce_reversal=True)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
