"""L-027 — النص "false" ليس تأكيدًا لفتح بوابة الخزينة السالبة.

البوابة تقرأ التأكيد من الطلب في مسارات تمرّر القيمة الخام
(`request.data.get("confirm_negative_treasury")`). و`bool("false")` تساوي
True، فكان نص "false" يفتح البوابة ويُنزل الخزينة تحت الصفر بلا تأكيد
حقيقي. الآن يُوحَّد التحويل في `coerce_confirm_flag`: "false"/"0"/"no" = لا
تأكيد، والقيمة غير المعروفة = لا تأكيد أيضًا، وNone وحدها تعني «لم يُرسل»
فيُقرأ تأكيد الطلب (ترويسة أو حقل) من الوسيط.
"""

import datetime

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import (
    NegativeTreasuryConfirmationRequired,
    get_account,
    post_journal,
)
from accounting.tests import make_company
from core.confirmations import coerce_confirm_flag


class CoerceConfirmFlagTests(TestCase):
    def test_missing_or_empty_value_means_not_sent(self):
        self.assertIsNone(coerce_confirm_flag(None))
        self.assertIsNone(coerce_confirm_flag(""))
        self.assertIsNone(coerce_confirm_flag("   "))

    def test_real_booleans_pass_through(self):
        self.assertIs(coerce_confirm_flag(True), True)
        self.assertIs(coerce_confirm_flag(False), False)

    def test_false_text_is_not_a_confirmation(self):
        for value in ("false", "False", " FALSE ", "0", "no"):
            self.assertIs(coerce_confirm_flag(value), False, value)

    def test_true_text_is_a_confirmation(self):
        for value in ("true", "TRUE", "1", "yes"):
            self.assertIs(coerce_confirm_flag(value), True, value)

    def test_unknown_text_never_confirms(self):
        self.assertIs(coerce_confirm_flag("ربما"), False)


class NegativeTreasuryFlagFromRequestTests(TestCase):
    """تمرير القيمة الخام من الطلب: النص "false" لا يفتح البوابة."""

    def setUp(self):
        self.company, self.user = make_company()
        self.today = datetime.date.today()
        self.cash = get_account(self.company, "1000")
        self.revenue = get_account(self.company, "4000")
        self.expense = get_account(self.company, "6000")

    def _spend(self, amount=500, **kwargs):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="صرف من الصندوق",
            lines=[
                {"account": self.expense, "debit": amount, "credit": 0},
                {"account": self.cash, "debit": 0, "credit": amount},
            ],
            created_by=self.user,
            **kwargs,
        )

    def test_false_text_does_not_open_the_gate(self):
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            self._spend(confirm_negative_treasury="false")
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 0)

    def test_true_text_opens_the_gate(self):
        entry = self._spend(confirm_negative_treasury="true")
        self.assertIsNotNone(entry.pk)
