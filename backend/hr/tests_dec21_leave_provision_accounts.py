"""مخصص الإجازات على حسابات **مربوطة** لا مُنشأة: الالتزام والمصروف التقديري.

قاعدة المالك (٩ ديسمبر): البرنامج لا ينشئ حسابات في شجرة الشركة. الحسابان
يأتيان من ربط صريح في إعدادات المحاسبة، وغياب الربط يوقف الترحيل برسالة
تسمّي الحساب الناقص. والاختبارات هنا تثبت كذلك الأثرين اللذين اتأكدا من
الكود قبل الإصلاح:
  1. تقرير يقرأ «مصروفات مستحقة» كسطر واحد كان يُظهر المخصص جوّه المستحقات
     بلا تمييز ⇒ الربط بحساب فرعي مستقل يفصل السطر.
  2. أي قيد مكتوب بإيد حد فيه الوسم كان يلوّث رصيد المخصص (القراءة بالوسم).
وأن مصروف المرتبات 6200 يبقى نقديًا بحتًا عندما يُربط المصروف التقديري على
حساب آخر.
"""

import datetime
from decimal import Decimal
from importlib import import_module
from unittest.mock import patch

from django.apps import apps as django_apps
from django.db.models import Sum

from accounting.models import AccountingSettings, JournalEntry, JournalLine
from accounting.services import get_account, post_journal
from hr.services import (
    employee_leave_provision,
    leave_provision_target,
    post_leave_provision,
)
from hr.tests import HrTestBase

AS_OF = datetime.date(2027, 3, 1)
MIGRATION = "accounting.migrations.0034_leave_provision_links"
SUBSIDIARY = "2120.01"
PROVISION_EXPENSE = "6200.01"


def _balance(company, account):
    rows = JournalLine.objects.filter(entry__company=company, account=account).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))


class DefaultLeaveProvisionAccountsTests(HrTestBase):
    @classmethod
    def setUpTestData(cls):
        # The base normally rewires the defaults to the legacy 2120/6200 pair.
        with patch("hr.tests.link_leave_provision_accounts"):
            super().setUpTestData()

    def test_new_chart_posts_126000_without_manual_account_links(self):
        self._employee()
        # Fixture supplies the audit amount; the real posting service resolves
        # accounts, writes the entry and reads back the posted provision.
        amount = Decimal("126000.00")
        with patch("hr.services.leave_provision_target", return_value=amount):
            result = post_leave_provision(self.company, as_of=AS_OF, actor=self.user)
        entry = JournalEntry.objects.get(pk=result["entry_id"])
        self.assertEqual(
            set(entry.lines.values_list("account__code", "debit", "credit")),
            {("6215", amount, Decimal("0.00")), ("2125", Decimal("0.00"), amount)},
        )


class LeaveProvisionLinkedAccountTests(HrTestBase):
    def _employee(self, code="E710", basic="30000", hire="2020-01-01"):
        return super()._employee(code=code, basic=basic, hire=hire)

    def _sub_account(self, code, name, kind, parent_code="2120"):
        parent = get_account(self.company, parent_code) if parent_code else None
        from accounting.models import ChartOfAccount

        account, _ = ChartOfAccount.objects.get_or_create(
            company=self.company, code=code, defaults={"name_ar": name, "kind": kind, "parent": parent}
        )
        return account

    def _link_dedicated_accounts(self):
        """حسابان فرعيان يعملهما المشغّل في شجرته ثم يربطهما."""
        liability = self._sub_account(SUBSIDIARY, "مخصص إجازات مستحقة", "liability")
        expense = self._sub_account(PROVISION_EXPENSE, "مصروف مخصص الإجازات", "expense", parent_code="6200")
        settings_row = AccountingSettings.objects.get(company=self.company)
        settings_row.leave_provision_account = liability
        settings_row.leave_provision_expense_account = expense
        settings_row.save(update_fields=["leave_provision_account", "leave_provision_expense_account"])
        return liability, expense

    def test_posting_is_refused_when_the_liability_account_is_not_linked(self):
        self._employee()
        settings_row = AccountingSettings.objects.get(company=self.company)
        settings_row.leave_provision_account = None
        settings_row.save(update_fields=["leave_provision_account"])
        with self.assertRaisesMessage(ValueError, "مخصص الإجازات"):
            post_leave_provision(self.company, as_of=AS_OF, actor=self.user)

    def test_posting_is_refused_when_the_expense_account_is_not_linked(self):
        self._employee()
        settings_row = AccountingSettings.objects.get(company=self.company)
        settings_row.leave_provision_expense_account = None
        settings_row.save(update_fields=["leave_provision_expense_account"])
        with self.assertRaisesMessage(ValueError, "مخصص الإجازات"):
            post_leave_provision(self.company, as_of=AS_OF, actor=self.user)

    def test_posting_the_provision_lands_on_the_linked_accounts(self):
        employee = self._employee()
        liability, expense = self._link_dedicated_accounts()
        target = leave_provision_target(employee, AS_OF)
        self.assertGreater(target, Decimal("0"))
        result = post_leave_provision(self.company, as_of=AS_OF, actor=self.user)
        self.assertIsNotNone(result["entry_id"])
        entry = JournalEntry.objects.get(pk=result["entry_id"])
        codes = set(entry.lines.values_list("account__code", flat=True))
        self.assertEqual(codes, {SUBSIDIARY, PROVISION_EXPENSE})
        self.assertEqual(employee_leave_provision(employee), target)
        # «مصروفات مستحقة» و«مصروف المرتبات» لم يتحركا.
        self.assertEqual(_balance(self.company, get_account(self.company, "2120")), Decimal("0.00"))
        self.assertEqual(_balance(self.company, get_account(self.company, "6200")), Decimal("0.00"))
        self.assertEqual(_balance(self.company, liability), -target)
        self.assertEqual(_balance(self.company, expense), target)

    def test_a_hand_written_entry_with_the_old_tag_does_not_change_the_provision(self):
        """القراءة بالوسم كانت تسمح لأي قيد يدوي فيه الوسم أن يغيّر رصيد الموظف."""
        employee = self._employee(code="E711")
        post_leave_provision(self.company, as_of=AS_OF, actor=self.user)
        posted = employee_leave_provision(employee)
        self.assertGreater(posted, Decimal("0"))
        post_journal(
            company=self.company,
            entry_date=AS_OF,
            description=f"قيد يدوي فيه الوسم [LEAVE-EMP-{employee.pk}]",
            lines=[
                {"account": get_account(self.company, "6000"), "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2120"), "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        self.assertEqual(employee_leave_provision(employee), posted)

    def test_migration_moves_legacy_lines_to_the_linked_account_only(self):
        """السطور القديمة (2120 + الوسم) تنتقل للحساب المربوط، ولا يُنشأ حساب."""
        employee = self._employee(code="E712")
        liability, _expense = self._link_dedicated_accounts()
        legacy = get_account(self.company, "2120")
        tag = f"مخصص إجازات قديم [LEAVE-EMP-{employee.pk}]"
        entry = post_journal(
            company=self.company,
            entry_date=AS_OF,
            description=tag,
            lines=[
                {
                    "account": get_account(self.company, "6200"),
                    "debit": Decimal("700"),
                    "credit": Decimal("0"),
                    "description": tag,
                },
                {"account": legacy, "debit": Decimal("0"), "credit": Decimal("700"), "description": tag},
            ],
            created_by=self.user,
            branch=self.branch,
            # 6200 صار له أبناء في هذا الـfixture (حساب المصروف المخصص)، والقيد
            # هنا يحاكي سطرًا قديمًا مرحّلًا قبل منع الترحيل على الحسابات الأب.
            allow_parent_account=True,
        )
        migration = import_module(MIGRATION)
        migration.move_legacy_lines(django_apps, None)
        moved = JournalLine.objects.filter(entry=entry, account=liability)
        self.assertEqual(moved.count(), 1)
        self.assertEqual(moved.first().credit, Decimal("700.00"))
        self.assertFalse(JournalLine.objects.filter(entry=entry, account=legacy).exists())
        # سطر المصروف القديم (6200) لا يُعاد تصنيفه بأثر رجعي.
        self.assertTrue(JournalLine.objects.filter(entry=entry, account__code="6200").exists())
        self.assertEqual(employee_leave_provision(employee), Decimal("700.00"))

    def test_migration_does_not_create_accounts_for_unlinked_companies(self):
        """بلا ربط: لا حساب جديد ولا نقل — السطور تبقى على 2120."""
        employee = self._employee(code="E713")
        settings_row = AccountingSettings.objects.get(company=self.company)
        settings_row.leave_provision_account = None
        settings_row.save(update_fields=["leave_provision_account"])
        legacy = get_account(self.company, "2120")
        tag = f"مخصص إجازات قديم [LEAVE-EMP-{employee.pk}]"
        entry = post_journal(
            company=self.company,
            entry_date=AS_OF,
            description=tag,
            lines=[
                {"account": get_account(self.company, "6200"), "debit": Decimal("700"), "credit": Decimal("0")},
                {"account": legacy, "debit": Decimal("0"), "credit": Decimal("700"), "description": tag},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        before = set(JournalLine.objects.filter(entry__company=self.company).values_list("account__code", flat=True))
        migration = import_module(MIGRATION)
        migration.move_legacy_lines(django_apps, None)
        after = set(JournalLine.objects.filter(entry__company=self.company).values_list("account__code", flat=True))
        self.assertEqual(before, after)
        self.assertTrue(JournalLine.objects.filter(entry=entry, account=legacy).exists())
