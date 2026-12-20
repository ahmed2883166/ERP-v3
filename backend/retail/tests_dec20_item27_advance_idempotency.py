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

from django.db import IntegrityError, transaction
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

    def test_second_insert_with_same_key_is_refused_by_the_database(self):
        """السباق الحقيقي: القيد الفريد في القاعدة هو الحارس، لا فحص مسبق.

        الخدمة تُنادى مرتين بنفس المفتاح بلا أي فحص مسبق — الطلب الثاني
        يصل إلى ``INSERT`` ويُرفض بـ ``IntegrityError`` من القاعدة. لو
        القيد الفريد اتشال من الهجرة التست بيفشل، ولو المعاملة ما كانتش
        ذرّية كان القبض الثاني هيفضل في الخزينة. فالتست بيحرس القيد
        والذرّية معًا، مش محاكاة لخطأ.
        """
        create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=Decimal("1000"),
            advance_date=self.today,
            created_by=self.user,
            idempotency_key="adv-race",
        )
        self.treasury.refresh_from_db()
        balance_after_first = self.treasury.current_balance
        self.assertEqual(balance_after_first, Decimal("51000"))

        # نص الخطأ يسمّي القيد الفريد نفسه: الفشل من القاعدة لا من فحص
        # بايثون. لو القيد اتشال، الإدراج الثاني بينجح والتست بيفشل.
        with self.assertRaisesMessage(IntegrityError, "uq_customer_advance_idempotency_key"):
            # المعاملة الداخلية تُبقي معاملة التست صالحة بعد الخطأ.
            with transaction.atomic():
                create_customer_advance(
                    company=self.company,
                    branch=self.branch,
                    customer=self.customer,
                    treasury_account=self.treasury,
                    amount=Decimal("1000"),
                    advance_date=self.today,
                    created_by=self.user,
                    idempotency_key="adv-race",
                )

        self.assertEqual(CustomerAdvance.objects.filter(company=self.company, idempotency_key="adv-race").count(), 1)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, balance_after_first)
