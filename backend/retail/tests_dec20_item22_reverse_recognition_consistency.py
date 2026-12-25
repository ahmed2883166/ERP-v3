"""عكس اعتراف بتاريخ مستقبلي لا يجعل المعترف به سالبًا (تكملة بند ٢٢).

بعد منع الاعتراف بتاريخ مستقبلية وحساب ``recognized_amount`` من الاعترافات
بتاريخها، بقي مسار العكس يخصم ``recognition.amount`` من الرصيد. اعتراف
قديم بتاريخ مستقبلي (بيانات سبقت الحارس) لم يكن محسوبًا في الرصيد أصلًا،
فخصمه عند عكسه كان يجعله سالبًا بمقدار لم يُعترف به قط — ويُفسد متبقي
الدفعة وحالتها وتخصيصها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from core.clock import today as clock_today
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance, CustomerAdvanceRecognition
from retail.services import create_customer_advance, reverse_customer_advance_recognition
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ReverseFutureRecognitionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل اعتراف مستقبلي", opening_balance=0)
        cls.today = clock_today()
        cls.treasury = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )
        post_journal(
            company=cls.company,
            entry_date=cls.today - datetime.timedelta(days=5),
            description="رصيد نقدي افتتاحي",
            lines=[
                {"account": get_account(cls.company, "1000"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "3000"), "debit": Decimal("0"), "credit": Decimal("50000")},
            ],
            branch=cls.branch,
        )

    def _advance(self, amount="8000"):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.treasury,
            amount=Decimal(amount),
            advance_date=self.today - datetime.timedelta(days=3),
            created_by=self.user,
        )

    def test_reversing_a_future_recognition_does_not_go_negative(self):
        """اعتراف بتاريخ مستقبلي غير محسوب في الرصيد: عكسه لا يخصم منه شيئًا."""
        advance = self._advance()
        future = self.today + datetime.timedelta(days=60)
        recognition = CustomerAdvanceRecognition.objects.create(
            advance=advance, amount=Decimal("8000"), recognition_date=future
        )
        # الرصيد كما يقرأه إصلاح بند ٢٢: الاعتراف المستقبلي خارج الحساب.
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("0"))

        reverse_customer_advance_recognition(recognition, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("0.00"))
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(advance.remaining_amount, Decimal("8000.00"))

    def test_reversing_a_past_recognition_removes_exactly_its_amount(self):
        advance = self._advance()
        advance.recognized_amount = Decimal("8000")
        advance.status = CustomerAdvance.Status.RECOGNIZED
        advance.save(update_fields=["recognized_amount", "status"])
        recognition = CustomerAdvanceRecognition.objects.create(
            advance=advance, amount=Decimal("8000"), recognition_date=self.today
        )

        reverse_customer_advance_recognition(recognition, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.recognized_amount, Decimal("0.00"))
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
