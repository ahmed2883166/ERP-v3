"""بند ٢٧ — إنشاء الدفعة المقدمة بلا مفتاح عدم تكرار (سباق/دبل-كليك).

ضغطتان على زر الحفظ، أو إعادة محاولة بعد انقطاع الشبكة، كانتا تنشئان
سلفتين وحركتي خزينة لنفس القبض، فيصعب تحديد الصف الصحيح بعدها.

الإصلاح: مفتاح ``idempotency_key`` على الدفعة، فريد داخل الشركة. الطلب
الثاني بنفس المفتاح يُعيد السجل القائم (200) بدل إنشاء جديد، وسباق الطلبين
المتزامنين يُحسم بالقيد الفريد لا بخطأ 500. ونفس المفتاح ببيانات مختلفة
يُرفض صراحةً بدل إسقاط الطلب الجديد بصمت.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError
from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance
from retail.services import create_customer_advance
from retail.tests import make_company
from treasury.models import TreasuryAccount

URL = "/api/retail/customer-advances/"


class AdvanceIdempotencyTests(TestCase):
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

    def setUp(self):
        self.client.force_login(self.user)

    def _payload(self, **overrides):
        payload = {
            "customer": self.customer.pk,
            "branch": self.branch.pk,
            "treasury_account": self.treasury.pk,
            "amount": "1000",
            "advance_date": str(self.today),
        }
        payload.update(overrides)
        return payload

    def test_same_key_returns_the_same_advance(self):
        first = self.client.post(URL, self._payload(idempotency_key="adv-1"), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(URL, self._payload(idempotency_key="adv-1"), format="json")
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.data["id"], first.data["id"])
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company, idempotency_key="adv-1").count(), 1)
        # حركة خزينة واحدة فقط: لا قبض مزدوج.
        self.assertEqual(CustomerAdvance.objects.get(pk=first.data["id"]).treasury_transaction.amount, Decimal("1000"))
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("51000"))

    def test_same_key_with_different_payload_is_refused(self):
        self.client.post(URL, self._payload(idempotency_key="adv-2"), format="json")
        second = self.client.post(URL, self._payload(idempotency_key="adv-2", amount="2000"), format="json")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("المبلغ", str(second.content, "utf-8"))
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company, idempotency_key="adv-2").count(), 1)

    def test_without_key_two_documents_are_created(self):
        first = self.client.post(URL, self._payload(), format="json")
        second = self.client.post(URL, self._payload(), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(first.data["id"], second.data["id"])

    def test_different_keys_create_two_documents(self):
        first = self.client.post(URL, self._payload(idempotency_key="adv-a"), format="json")
        second = self.client.post(URL, self._payload(idempotency_key="adv-b"), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertNotEqual(first.data["id"], second.data["id"])

    def test_race_loser_returns_the_winner_instead_of_500(self):
        """الطلب الثاني يمرّ من الفحص الأول قبل أن يلتزم الأول — القيد الفريد يفصل."""

        def lose_the_race(view, serializer):
            data = serializer.validated_data
            create_customer_advance(
                company=self.company,
                branch=data["branch"],
                customer=data["customer"],
                treasury_account=data["treasury_account"],
                amount=data["amount"],
                advance_date=data.get("advance_date"),
                created_by=self.user,
                idempotency_key=(data.get("idempotency_key") or ""),
            )
            raise IntegrityError("duplicate key value violates unique constraint")

        with patch("retail.views.CustomerAdvanceViewSet.perform_create", autospec=True, side_effect=lose_the_race):
            resp = self.client.post(URL, self._payload(idempotency_key="adv-race"), format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(CustomerAdvance.objects.filter(company=self.company, idempotency_key="adv-race").count(), 1)
