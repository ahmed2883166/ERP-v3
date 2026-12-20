"""fixes19: عكس إلغاء/إيداع/ارتداد قبل التحصيل (L-008).

هذه الإجراءات لا ترحّل قيودًا، لكنها كانت نهائية: شيك أُلغي بالخطأ أو أُودع
في البنك الخطأ أو سُجّل مرتدًا بلا سبب يبقى كذلك للأبد. `revert_cheque_action`
يرجّعه لحالته السابقة بسبب مكتوب، ولا يمسّ الشيك المحصَّل (له عكس تحصيل)
ولا المرتد بعد تحصيل (له عكس ارتداد).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import (
    bounce_cheque,
    cancel_cheque,
    clear_cheque,
    create_cheque,
    deposit_cheque,
    revert_cheque_action,
)
from partners.services import create_customer_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class RevertChequeActionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل عكس إجراء", opening_balance=Decimal("1000")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك عكس الإجراء",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def _cheque(self, number="RV-1", due_in_days=30):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("300"),
            issue_date=self.today - datetime.timedelta(days=30),
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_revert_deposit_returns_cheque_to_pending(self):
        cheque = self._cheque(number="RV-DEP")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)

        revert_cheque_action(cheque, user=self.user, reason="أُودع في البنك الخطأ", active_branch=self.branch)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.deposit_date)

    def test_revert_cancel_returns_cheque_and_clears_reason(self):
        cheque = self._cheque(number="RV-CAN")
        cancel_cheque(cheque, user=self.user, reason="أُلغي بالخطأ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)

        revert_cheque_action(cheque, user=self.user, reason="إلغاء بالخطأ — يُرجَع", active_branch=self.branch)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertEqual(cheque.cancel_reason, "")

    def test_revert_bounce_before_clearance_clears_bounce_trace(self):
        cheque = self._cheque(number="RV-BNC")
        bounce_cheque(cheque, user=self.user, reason="سُجّل مرتدًا خطأً")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertIsNone(cheque.reversal_entry_id)

        revert_cheque_action(cheque, user=self.user, reason="ارتداد مسجّل بالخطأ", active_branch=self.branch)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.bounced_at)
        self.assertEqual(cheque.bounce_reason, "")

    def test_overdue_cheque_returns_to_due_not_pending(self):
        cheque = self._cheque(number="RV-OD", due_in_days=-5)
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        revert_cheque_action(cheque, user=self.user, reason="إيداع خاطئ", active_branch=self.branch)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.DUE)

    def test_reason_is_mandatory(self):
        cheque = self._cheque(number="RV-RSN")
        cancel_cheque(cheque, user=self.user, reason="إلغاء")
        with self.assertRaisesMessage(ValueError, "سبب عكس الإجراء مطلوب"):
            revert_cheque_action(cheque, user=self.user, reason="  ", active_branch=self.branch)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)

    def test_cleared_cheque_is_refused(self):
        cheque = self._cheque(number="RV-CLR")
        clear_cheque(
            cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, active_branch=self.branch
        )
        with self.assertRaisesMessage(ValueError, "اعكس التحصيل أولًا"):
            revert_cheque_action(cheque, user=self.user, reason="محاولة", active_branch=self.branch)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

    def test_bounced_after_clearance_is_refused(self):
        cheque = self._cheque(number="RV-BC")
        clear_cheque(
            cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, active_branch=self.branch
        )
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        self.assertIsNotNone(cheque.reversal_entry_id)
        with self.assertRaisesMessage(ValueError, "اعكس الارتداد"):
            revert_cheque_action(cheque, user=self.user, reason="محاولة", active_branch=self.branch)

    def test_endpoint_requires_reason_and_reverts(self):
        cheque = self._cheque(number="RV-API")
        cancel_cheque(cheque, user=self.user, reason="إلغاء")
        client = APIClient()
        client.force_authenticate(user=self.user)
        url = f"/api/cheques/cheques/{cheque.pk}/revert_action/"
        missing = client.post(url, {}, format="json")
        self.assertEqual(missing.status_code, 400, missing.content)
        ok = client.post(url, {"reason": "إلغاء بالخطأ"}, format="json")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.data["status"], Cheque.Status.PENDING)
