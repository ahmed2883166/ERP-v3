"""ارتداد وإلغاء الشيك: سبب مكتوب وتاريخ عمل، وإعادة استخدام رقم الملغى.

قبل الإصلاح: الارتداد والإلغاء زرّان بلا سبب ولا تاريخ يختاره المستخدم،
والشيك المرتد لا يُلغى أبدًا، ورقم الشيك الملغى يبقى محجوزًا للأبد.
وأيضًا: شيك مودع للتحصيل فات تاريخ استحقاقه كان يختفي من تقرير المتأخر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import cancel_cheque, create_cheque, deposit_cheque, due_cheques
from partners.services import create_customer_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeActionsBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل شيكات", opening_balance=0)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cheque(self, number="CH-1", due_in_days=30):
        # تاريخ الإصدار قبل الاستحقاق دائمًا: شيك فات استحقاقه يُسجَّل
        # بإصدار أقدم ثم استحقاق ماضٍ.
        issue = self.today - datetime.timedelta(days=max(0, -due_in_days) + 30)
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=issue,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )


class ChequeBounceCancelTests(ChequeActionsBase):
    def test_bounce_without_reason_refused(self):
        cheque = self._cheque()
        resp = self.client.post(f"/api/cheques/cheques/{cheque.pk}/bounce/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)

    def test_bounce_records_reason_and_action_date(self):
        # TRE-3: تاريخ الإجراء لا يكون في المستقبل — يُختبر بتاريخ ماضٍ.
        action_date = self.today - datetime.timedelta(days=1)
        cheque = self._cheque()
        resp = self.client.post(
            f"/api/cheques/cheques/{cheque.pk}/bounce/",
            {"reason": "رصيد غير كافٍ", "bounce_date": action_date.isoformat()},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertEqual(cheque.bounce_reason, "رصيد غير كافٍ")
        self.assertEqual(cheque.action_date, action_date)
        self.assertEqual(resp.data["action_date"], action_date.isoformat())

    def test_bounce_defaults_action_date_to_today(self):
        cheque = self._cheque()
        resp = self.client.post(
            f"/api/cheques/cheques/{cheque.pk}/bounce/",
            {"reason": "توقيع مختلف"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.action_date, self.today)

    def test_cancel_without_reason_refused(self):
        cheque = self._cheque()
        resp = self.client.post(f"/api/cheques/cheques/{cheque.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Cheque.objects.get(pk=cheque.pk).status, Cheque.Status.PENDING)

    def test_bounced_cheque_can_be_cancelled(self):
        """كان المرتد يبقى مرتدًا للأبد بلا مسار إقفال."""
        cheque = self._cheque()
        self.client.post(f"/api/cheques/cheques/{cheque.pk}/bounce/", {"reason": "مرتجع من البنك"}, format="json")
        cancel_date = self.today - datetime.timedelta(days=1)
        resp = self.client.post(
            f"/api/cheques/cheques/{cheque.pk}/cancel/",
            {"reason": "استُبدل بشيك جديد", "cancel_date": cancel_date.isoformat()},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
        self.assertEqual(cheque.cancel_reason, "استُبدل بشيك جديد")
        self.assertEqual(cheque.action_date, cancel_date)

    def test_cancelled_number_can_be_reused(self):
        cheque = self._cheque(number="CH-REUSE")
        cancel_cheque(cheque, user=self.user, reason="أُلغي قبل التسليم")
        # نفس الرقم من نفس البنك والنوع: مسموح بعد الإلغاء.
        again = self._cheque(number="CH-REUSE")
        self.assertNotEqual(again.pk, cheque.pk)
        self.assertEqual(again.status, Cheque.Status.PENDING)

    def test_active_duplicate_number_still_refused(self):
        self._cheque(number="CH-DUP")
        with self.assertRaises(ValueError):
            self._cheque(number="CH-DUP")

    def test_cancel_collected_cheque_refused(self):
        """المصفّى لا يُلغى — قيده قائم ويُعكس أولًا."""
        cheque = self._cheque()
        Cheque.objects.filter(pk=cheque.pk).update(status=Cheque.Status.CLEARED)
        with self.assertRaises(ValueError):
            cancel_cheque(cheque, user=self.user, reason="محاولة")


class ChequeDueReportTests(ChequeActionsBase):
    def test_deposited_overdue_cheque_visible_in_report(self):
        """مودع للتحصيل وفات تاريخه: لا يختفي من تقرير المتأخر."""
        cheque = self._cheque(number="CH-LATE", due_in_days=-5)
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        buckets = due_cheques(self.company)
        self.assertIn(cheque.pk, list(buckets["under_collection_overdue"].values_list("pk", flat=True)))
        # يبقى في خانة «المودع للتحصيل» كما كان، وبلا احتساب مزدوج في «متأخر».
        self.assertIn(cheque.pk, list(buckets["under_collection"].values_list("pk", flat=True)))
        # القرار (M-016): «المتأخر» يضم المودع المتأخر، والخانة الجزئية
        # «منها» لا زيادة عليها — فلا احتساب مزدوج داخل المتأخر. التست لسه
        # بيقيس نفس المقصود: الشيك لا يختفي من التقرير، ولا يُحتسب مرتين.
        self.assertIn(cheque.pk, list(buckets["overdue"].values_list("pk", flat=True)))
        self.assertEqual(
            len(set(buckets["overdue"].values_list("pk", flat=True))),
            len(list(buckets["overdue"].values_list("pk", flat=True))),
        )

    def test_deposited_not_yet_due_absent_from_overdue_bucket(self):
        cheque = self._cheque(number="CH-FUTURE", due_in_days=10)
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        buckets = due_cheques(self.company)
        self.assertNotIn(cheque.pk, list(buckets["under_collection_overdue"].values_list("pk", flat=True)))
