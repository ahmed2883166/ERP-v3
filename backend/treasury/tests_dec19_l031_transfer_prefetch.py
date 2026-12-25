"""L-031: «المتاح» في قائمة الخزائن لا يستعلم التحويلات لكل خزينة.

التحميل المسبق `_treasury_balance_prefetch` كان يجمع التحويلات
المستقبلية غير المعكوسة فقط، بينما `available_balance_as_of` يقرأ
مجموعة أوسع (المعكوسة، والمؤرخة قبل اليوم بعكس لاحق). فبقي المسار
المفرد يستعلم `TreasuryTransfer` لكل صف رغم التحميل — سبعة استعلامات
لعشر خزائن كانت تصير أكثر كلما زادت التحويلات.

الإصلاح: التحميل المسبق يحمل نفس مجموعة المسار المفرد بالحرف
(لكل حساب على حِدة)، والحساب يستخدمها بلا أي استعلام إضافي.
اختباران: الرقم واحد في المسارين، وعدد الاستعلامات لا ينمو بعدد
الخزائن.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from core.services import create_fiscal_year

from accounting.services import get_account
from retail.tests import make_company
from treasury import services as treasury_services
from treasury.models import TreasuryAccount
from treasury.services import (
    _treasury_balance_prefetch,
    available_balance_as_of,
    post_treasury_transaction,
    post_treasury_transfer,
    reverse_treasury_transfer,
)


class TransferPrefetchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        # حدود السنة: التحويل المستقبلي بعد اليوم بعشرة أيام قد يقع في السنة
        # المالية التالية — تُنشأ سنتها وإلا رُفض الترحيل بلا فترة مفتوحة.
        create_fiscal_year(self.company, self.today.year + 1)
        self.cash = self._account("الصندوق", "1000", TreasuryAccount.Kind.CASH)
        self.bank = self._account("البنك", "1010", TreasuryAccount.Kind.BANK)
        self.third = self._account("صندوق ثانٍ", "1000", TreasuryAccount.Kind.CASH, suffix="2")

    def _account(self, name, code, kind, suffix=""):
        # خزينتان قد تشتركان في حساب دليل واحد (1000 لكل فرع) — والرصيد
        # يُحسب لكل حساب خزينة لا لكل حساب دليل.
        account = get_account(self.company, code)
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name=f"{name}{suffix}",
            kind=kind,
            account=account,
            current_balance=Decimal("0"),
        )

    def _receipt(self, account, amount, day):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=account,
            kind="RECEIPT",
            amount=Decimal(amount),
            transaction_date=day,
            description="قبض",
            created_by=self.user,
        )

    def _future_transfer(self, source, target, amount, day):
        """تحويل بتاريخ مستقبلي — يُبنى بتجاوز صريح لحارس «لا مستند مستقبلي».

        جدولة تحويل بتاريخ لم يأت **ميزة مؤجلة** (الحارس يمنع ترحيلها اليوم
        لأنها تحرّك الرصيدين قبل تاريخها). هذا التست يختبر أن الرصيد المحسوب
        بالـprefetch يساوي مسار الحساب الواحد في وجود تحويل مستقبلي، فيُنشئه
        بنفس المسار ونفس الصفوف مع تجاوز الحارس وحده.
        """
        with patch.object(treasury_services, "assert_not_future", side_effect=lambda value, **kwargs: value):
            return self._transfer(source, target, amount, day)

    def _transfer(self, source, target, amount, day):
        return post_treasury_transfer(
            company=self.company,
            from_account=source,
            to_account=target,
            amount=Decimal(amount),
            transfer_date=day,
            description="تحويل",
            created_by=self.user,
        )

    def test_prefetched_balance_matches_single_account_path(self):
        """الرقم نفسه في المسارين مع تحويلات مستقبلية ومعكوسة وماضية."""
        # القبض قبل تاريخ التحويل الماضي، وإلا نزل رصيد ذلك التاريخ سالبًا.
        self._receipt(self.cash, "10000", self.today - datetime.timedelta(days=20))
        self._receipt(self.bank, "5000", self.today - datetime.timedelta(days=20))
        # تحويل مستقبلي: لا يخصم من متاح اليوم.
        self._future_transfer(self.cash, self.bank, "2000", self.today + datetime.timedelta(days=10))
        # تحويل ماضٍ ثم معكوس: فعّال في تاريخه، بلا أثر اليوم.
        reversed_transfer = self._transfer(self.cash, self.third, "1500", self.today - datetime.timedelta(days=5))
        reverse_treasury_transfer(reversed_transfer, created_by=self.user)

        prefetched = _treasury_balance_prefetch(self.company, self.today)
        for account in (self.cash, self.bank, self.third):
            single = available_balance_as_of(account, self.today)
            batch = available_balance_as_of(account, self.today, prefetched=prefetched)
            self.assertEqual(batch, single, f"اختلاف في {account.name}: {batch} ≠ {single}")

        # أرقام ملموسة: التحويل الماضي عُكس قبل اليوم فلا أثر له،
        # والتحويل المستقبلي لا يخصم من متاح اليوم.
        self.assertEqual(available_balance_as_of(self.cash, self.today), Decimal("10000.00"))
        self.assertEqual(available_balance_as_of(self.bank, self.today), Decimal("5000.00"))
        self.assertEqual(available_balance_as_of(self.third, self.today), Decimal("0.00"))
        # وقبل العكس: التحويل الماضي كان فعّالًا في تاريخه.
        before_reversal = self.today - datetime.timedelta(days=4)
        self.assertEqual(available_balance_as_of(self.cash, before_reversal, prefetched=prefetched), Decimal("8500.00"))
        self.assertEqual(available_balance_as_of(self.cash, before_reversal), Decimal("8500.00"))

    def test_prefetched_path_does_not_query_per_account(self):
        """بعد التحميل المسبق: صفر استعلام لكل خزينة — لا واحد لكل صف."""
        self._receipt(self.cash, "10000", self.today - datetime.timedelta(days=20))
        self._future_transfer(self.cash, self.bank, "1000", self.today + datetime.timedelta(days=3))
        prefetched = _treasury_balance_prefetch(self.company, self.today)
        with self.assertNumQueries(0):
            for account in (self.cash, self.bank, self.third):
                available_balance_as_of(account, self.today, prefetched=prefetched)
