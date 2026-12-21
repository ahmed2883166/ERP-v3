"""CB-02: حفظ شيك قديم بعد تحصيله لا يعيده «بانتظار» ولا يسمح بتحصيل ثانٍ.

الإصلاح (fixes36) يقفل صف الشيك ويعيد قراءة حالته تحت القفل، ويرفض أي
حالة غير PENDING/DUE، ويحفظ الحقول المعدّلة وحدها — فلا يكتب
status=PENDING من كائن قديم فوق CLEARED. هذه الاختبارات تثبّت الحالتين:
الرفض بعد التحصيل، ومرور التعديل المشروع على شيك لم يُحصَّل بعد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from accounting.models import ChartOfAccount
from accounting.services import get_account
from modules.tests import make_company
from partners.models import Customer
from retail.models import CustomerReceipt
from treasury.models import TreasuryAccount

from .models import Cheque
from .serializers import ChequeSerializer
from .services import clear_cheque, create_cheque


class StaleSaveTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.today = datetime.date.today()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        cls.other_bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك ثانٍ",
            kind=TreasuryAccount.Kind.BANK,
            account=ChartOfAccount.objects.create(
                company=cls.company, code="1025", name_ar="بنك ثانٍ", kind=ChartOfAccount.Kind.ASSET
            ),
            branch=cls.branch,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        cls.customer = Customer.objects.create(
            company=cls.company,
            name="عميل أ",
            opening_balance=Decimal("5000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cheque(self, number="CH-CB2", due_in_days=0):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("100"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            treasury_account=self.bank,
            notes="ملاحظة أصلية",
            created_by=self.user,
        )

    def _url(self, cheque):
        return f"/api/cheques/cheques/{cheque.pk}/"

    def test_stale_full_save_after_clear_keeps_cleared(self):
        cheque = self._cheque()
        # لقطة كاملة من الشيك قبل التحصيل — هي ما يرسله عميل قديم بعد
        # تحصيل متزامن.
        stale = dict(ChequeSerializer(cheque).data)
        self.assertEqual(stale["status"], Cheque.Status.PENDING)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        before = TreasuryAccount.objects.get(pk=self.bank.pk).current_balance

        res = self.client.patch(self._url(cheque), stale, format="json")

        self.assertEqual(res.status_code, 400)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertIsNotNone(cheque.clearance_receipt_id)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, before)
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company, customer=self.customer).count(), 1)

    def test_second_collection_after_stale_save_is_rejected(self):
        cheque = self._cheque()
        stale = dict(ChequeSerializer(cheque).data)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        self.client.patch(self._url(cheque), stale, format="json")

        res = self.client.post(f"{self._url(cheque)}clear/", {}, format="json")

        self.assertEqual(res.status_code, 400)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(CustomerReceipt.objects.filter(company=self.company, customer=self.customer).count(), 1)

    def test_pending_cheque_edits_still_pass(self):
        cheque = self._cheque(number="CH-CB2-PENDING", due_in_days=30)
        res = self.client.patch(
            self._url(cheque),
            {
                "bank_name": "بنك القاهرة",
                "notes": "ملاحظة معدّلة",
                "related_invoice_number": "INV-9",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        cheque.refresh_from_db()
        self.assertEqual(cheque.bank_name, "بنك القاهرة")
        self.assertEqual(cheque.notes, "ملاحظة معدّلة")
        self.assertEqual(cheque.related_invoice_number, "INV-9")
        # حساب الخزينة شرط من شروط الشيك المؤجل المرحَّل: تغييره بعد
        # الترحيل مرفوض ولا يمسّ الحساب الأصلي.
        res = self.client.patch(
            self._url(cheque),
            {"treasury_account": self.other_bank.pk},
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.treasury_account_id, self.bank.pk)
        # الحالة ليست حقلًا قابلًا للتعديل من الطلب: كانت تُسقَط بصمت،
        # والآن المسلسل يرفضها صراحةً (لا قبول صامت لمدخل لا يُحفظ).
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        res = self.client.patch(
            self._url(cheque),
            {"status": Cheque.Status.CANCELLED},
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn("status", res.data)

    def test_due_cheque_edits_still_pass(self):
        cheque = self._cheque(number="CH-CB2-DUE")
        Cheque.objects.filter(pk=cheque.pk).update(status=Cheque.Status.DUE)
        res = self.client.patch(self._url(cheque), {"notes": "تعديل مستحق"}, format="json")
        self.assertEqual(res.status_code, 200)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.DUE)
        self.assertEqual(cheque.notes, "تعديل مستحق")

    def test_stale_object_save_does_not_revive_pending(self):
        """سباق حقيقي بلا خيوط: الطلب يحمل الكائن القديم (PENDING) بينما
        الصف في القاعدة أصبح CLEARED. الكود المكسور كان يحكم على الحالة
        من الكائن القديم ثم يحفظ الكائن كله فيكتب PENDING فوق CLEARED؛
        الصحيح أن يُعاد قراءة الصف تحت القفل فيُرفض الطلب.
        """
        from cheques.views import ChequeViewSet

        cheque = self._cheque(number="CH-CB2-RACE")
        stale = Cheque.objects.get(pk=cheque.pk)  # لقطة ما قبل التحصيل.
        self.assertEqual(stale.status, Cheque.Status.PENDING)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)

        request = APIRequestFactory().patch(self._url(cheque), {"notes": "تعديل قديم"}, format="json")
        force_authenticate(request, user=self.user)
        view = ChequeViewSet()
        view.action_map = {"patch": "partial_update"}
        view.request = view.initialize_request(request)
        view.kwargs = {"pk": cheque.pk}
        view.format_kwarg = None
        view.action = "partial_update"
        view.get_object = lambda: stale  # الطلب بدأ قبل التحصيل.

        res = view.partial_update(view.request, pk=cheque.pk)

        self.assertEqual(res.status_code, 400)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.notes, "ملاحظة أصلية")
