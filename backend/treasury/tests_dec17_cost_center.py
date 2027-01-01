"""بند ٨٧ (الجزء المسموح): مركز التكلفة على حركة الخزينة.

المركز يُسند إلى سطر الحساب المقابل **فقط** إن كان حساب مصروفات تحليلية
(6xxx) — نفس نطاق التقرير التحليلي. حركة على مورد أو عميل أو أصل تُحفظ
بمركزها على المستند ولا ترميه على سطر غير مصروف، والقيد يترحّل سليمًا.
فاتورة البيع خارج هذه الجولة: قيدها لا يحمل أي سطر 6xxx، فإسقاط المركز
عليه كان سيُرفض أو يخترع سطرًا.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import get_or_create_account, seed_default_chart
from cost_centers.models import CostCenter
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class TreasuryCostCenterTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(self.company, "1000"),
            current_balance=Decimal("5000"),
        )
        self.center = CostCenter.objects.create(company=self.company, code="CC1", name="مشروع أ", is_active=True)

    def test_expense_payment_carries_cost_center_on_its_line(self):
        expense = get_or_create_account(self.company, "6100")
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("300"),
            transaction_date=datetime.date.today(),
            counterpart_account=expense,
            description="مصروف تشغيلي",
            created_by=self.user,
            cost_center=self.center,
            confirm_negative_treasury=True,
        )
        line = txn.journal_entry.lines.filter(account=expense).get()
        self.assertEqual(line.cost_center_id, self.center.pk)
        self.assertEqual(txn.cost_center_id, self.center.pk)

    def test_supplier_payment_keeps_center_on_document_only(self):
        payable = get_or_create_account(self.company, "2000")
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("200"),
            transaction_date=datetime.date.today(),
            counterpart_account=payable,
            description="سداد مورد",
            created_by=self.user,
            cost_center=self.center,
            confirm_negative_treasury=True,
        )
        # المركز محفوظ على الحركة، ولا سطر عليه (2000 ليست مصروفًا تحليليًا)
        # والقيد ترحّل بلا رفض.
        self.assertEqual(txn.cost_center_id, self.center.pk)
        self.assertFalse(txn.journal_entry.lines.filter(cost_center=self.center).exists())
        self.assertIsNotNone(txn.journal_entry_id)

    def test_payment_without_center_posts_balanced_entry(self):
        """انحدار: سطر دائن الخزينة كان يسقط فيسقط القيد بلا مركز."""
        expense = get_or_create_account(self.company, "6100")
        txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="PAYMENT",
            amount=Decimal("100"),
            transaction_date=datetime.date.today(),
            counterpart_account=expense,
            description="مصروف بلا مركز",
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        totals = txn.journal_entry.lines.aggregate(d=Sum("debit"), c=Sum("credit"))
        self.assertEqual(totals["d"], totals["c"])
