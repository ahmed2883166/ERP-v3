"""بند ٢٢ — اعتراف بإيراد بتاريخ مستقبلي يُحتسب النهاردة.

`recognize_customer_advance` كان يرفض التاريخ الأقدم من تاريخ الدفعة فقط،
ويقبل تاريخًا في المستقبل، ويزيد `recognized_amount` فورًا عند الإنشاء.
النتيجة: اعتراف بإيراد لم يُكتسب بعد يُنقص متبقي الدفعة ويغيّر حالتها
ويقلّل ما يمكن تخصيصه على الفواتير — كله قبل تاريخ الاستحقاق.

الإصلاح: المستقبل مرفوض، والمعترف به يُعاد حسابه من الاعترافات بتاريخها
حتى اليوم (فبيانات قديمة بتاريخ مستقبلي لا تُحتسب قبل موعدها).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance
from retail.services import create_customer_advance, recognize_customer_advance
from retail.tests import make_company
from treasury.models import TreasuryAccount


class FutureRecognitionDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مقدم", opening_balance=0)
        cls.today = datetime.date.today()
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )

    def _advance(self, amount="1000"):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=Decimal(amount),
            advance_date=self.today - datetime.timedelta(days=10),
            created_by=self.user,
        )

    def test_future_recognition_date_is_refused(self):
        advance = self._advance()
        with self.assertRaises(ValueError):
            recognize_customer_advance(
                advance,
                amount=Decimal("300"),
                recognition_date=self.today + datetime.timedelta(days=1),
                created_by=self.user,
                allow_unlinked=True,
            )
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("0"))
        self.assertEqual(advance.remaining_amount, Decimal("1000"))

    def test_recognition_today_is_counted(self):
        advance = self._advance()
        recognize_customer_advance(
            advance,
            amount=Decimal("300"),
            recognition_date=self.today,
            created_by=self.user,
            allow_unlinked=True,
        )
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("300"))
        self.assertEqual(advance.remaining_amount, Decimal("700"))

    def test_legacy_future_recognition_does_not_reduce_the_balance_today(self):
        """بيانات سابقة للحارس: اعتراف بتاريخ مستقبلي لا يُحتسب قبل موعده."""
        advance = self._advance()
        advance.recognitions.create(
            amount=Decimal("400"),
            recognition_date=self.today + datetime.timedelta(days=30),
            revenue_account_code="4000",
        )
        # إعادة الحساب بالتاريخ: المتبقي كامل حتى يحين تاريخ الاعتراف.
        from retail.services import _recognized_amount_as_of

        self.assertEqual(_recognized_amount_as_of(advance), Decimal("0"))
        self.assertEqual(CustomerAdvance.objects.get(pk=advance.pk).remaining_amount, Decimal("1000"))
