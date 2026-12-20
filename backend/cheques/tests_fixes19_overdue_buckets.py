"""fixes19: خانات «المتأخر» — الشيك المودع للتحصيل المتجاوز «منها» لا خانة رابعة.

القرار: `overdue` يشمل DUE وUNDER_COLLECTION المتأخرين، و`under_collection_overdue`
يبقى موجودًا كجزء **من** المتأخر (نفس الشيكات، لا زيادة)، فلا يُحتسب الشيك مرتين
داخل المتأخر، ومن يجمع الخانتين يضاعف هذا الجزء.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import create_cheque, deposit_cheque, due_cheques
from partners.services import create_customer_with_opening
from retail.tests import make_company
from treasury.models import TreasuryAccount


class OverdueBucketTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل متأخرات", opening_balance=0)
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك المتأخرات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()

    def _cheque(self, number, due_in_days):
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

    def test_under_collection_overdue_is_a_subset_of_overdue(self):
        due_overdue = self._cheque("OB-1", -1)
        deposited_overdue = self._cheque("OB-2", -1)
        deposit_cheque(deposited_overdue, user=self.user, deposit_date=self.today)
        deposited_current = self._cheque("OB-3", 30)
        deposit_cheque(deposited_current, user=self.user, deposit_date=self.today)
        deposited_overdue.refresh_from_db()
        self.assertEqual(deposited_overdue.status, Cheque.Status.UNDER_COLLECTION)

        buckets = due_cheques(self.company)
        overdue = set(buckets["overdue"].values_list("pk", flat=True))
        under_overdue = set(buckets["under_collection_overdue"].values_list("pk", flat=True))

        # المتأخر يضم الحالتين.
        self.assertIn(due_overdue.pk, overdue)
        self.assertIn(deposited_overdue.pk, overdue)
        # «منها»: نفس الشيك المودع المتأخر، مش شيك إضافي.
        self.assertEqual(under_overdue, {deposited_overdue.pk})
        self.assertTrue(under_overdue.issubset(overdue))
        # لا احتساب مرتين: عدد المتأخر = متأخر DUE + متأخر مودع، بلا تكرار.
        self.assertEqual(len(overdue), 2)
        self.assertEqual(len(overdue) - len(under_overdue), 1)
        # المودع غير المتأخر لا يدخل أيًّا من الخانتين.
        self.assertNotIn(deposited_current.pk, overdue)
        self.assertNotIn(deposited_current.pk, under_overdue)
