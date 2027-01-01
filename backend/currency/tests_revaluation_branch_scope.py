"""نطاق الفرع وحارس «كل الفروع» في إعادة تقييم العملات.

بندان في مراجعة ERP-v3:
- إعادة التقييم كانت تعمل على الشركة كلها بصلاحية currency:manage وحدها
  بلا نطاق فرع: محاسب فرع يرى فروق فروع أخرى ويُرحّلها في قيد واحد.
- إعادة التقييم إجراء على مستوى الشركة كلها، فتحتاج صلاحية كل الفروع
  (كأكواد الضرائب والإعدادات المحاسبية)، ويوجّه صاحبها التشغيل لفرع
  واحد بالفرع النشط.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, post_journal, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, get_or_create_currency
from core.test_support import open_rollover_periods
from currency.models import ExchangeRate
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, get_user_permissions, seed_default_roles

REVALUATION_URL = "/api/currency/revaluation/"


class RevaluationBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة إعادة التقييم", currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = self._user("admin", self.branch, self.roles["admin"], User.Role.ADMIN)
        # محاسب الفرع الثاني: عنده currency:manage بلا صلاحية كل الفروع.
        self.accountant = self._user("acc2", self.other_branch, self.roles["accountant"], User.Role.ACCOUNTANT)
        # إدارة العملات وحدها (بلا كل الفروع) — وهي الثغرة نفسها.
        self._grant(self.roles["accountant"], [("currency", "view"), ("currency", "manage")])
        self.client = APIClient()

        self.usd = get_or_create_currency("USD")
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        self.day_1 = datetime.date(2026, 5, 4)
        self.day_2 = datetime.date(2026, 5, 5)
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.day_1, rate=Decimal("48.50")
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day_2, rate=Decimal("50"))
        for branch in (self.branch, self.other_branch):
            post_journal(
                company=self.company,
                entry_date=self.day_1,
                description=f"إيداع دولاري — {branch.name}",
                currency=self.usd,
                branch=branch,
                lines=[
                    {"account": self.bank, "debit_fc": Decimal("100"), "credit_fc": Decimal("0")},
                    {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("100")},
                ],
            )

    def _grant(self, role, pairs):
        """منح صلاحيات إضافية للدور داخل الاختبار.

        أدوار الشركة الافتراضية تتغيّر (حُذف currency:manage وbudgets:manage
        من دور المحاسب في تشديد لاحق)، فالاختبار يمنح ما يحتاجه صراحةً
        بدل الاعتماد على محتوى الدور المزروع.
        """
        for module_code, action in pairs:
            permission = Permission.objects.get(module__code=module_code, action=action)
            RolePermission.objects.get_or_create(role=role, permission=permission)

    def _user(self, username, branch, role, role_field):
        user = User.objects.create_user(
            username=username, password="x", role=role_field, company=self.company, branch=branch
        )
        assign_role(user, role, self.company, branch)
        return user

    def _preview(self, user, branch_header=None):
        self.client.force_authenticate(user=user)
        extra = {"HTTP_X_BRANCH": str(branch_header)} if branch_header is not None else {}
        return self.client.get(REVALUATION_URL, {"currency": "USD", "date": str(self.day_2)}, format="json", **extra)

    def _post(self, user, branch_header=None):
        self.client.force_authenticate(user=user)
        extra = {"HTTP_X_BRANCH": str(branch_header)} if branch_header is not None else {}
        return self.client.post(REVALUATION_URL, {"currency": "USD", "date": str(self.day_2)}, format="json", **extra)

    # ------------------------------------------------------------ المعاينة
    def test_branch_accountant_preview_covers_own_branch_only(self):
        resp = self._preview(self.accountant)
        self.assertEqual(resp.status_code, 200, resp.content)
        # 100$ × (50 − 48.50) لفرعه وحده — لا 300 للفرعين.
        self.assertEqual(resp.data["total_difference"], "150.00")
        self.assertEqual(len(resp.data["details"]), 1)

    def test_admin_preview_with_all_branches_covers_every_branch(self):
        resp = self._preview(self.admin, "all")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["total_difference"], "300.00")
        self.assertEqual(len(resp.data["details"]), 1)

    def test_admin_preview_narrowed_to_one_branch(self):
        resp = self._preview(self.admin, self.other_branch.pk)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["total_difference"], "150.00")

    # ------------------------------------------------------------ الترحيل
    def test_branch_accountant_cannot_post_revaluation(self):
        """currency:manage وحدها لم تكن تكفي — الثغرة كانت هنا."""
        perms = get_user_permissions(self.accountant, self.company, self.other_branch)
        self.assertIn("currency:manage", perms)
        self.assertNotIn("branch:all", perms)
        resp = self._post(self.accountant)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("كل الفروع", str(resp.data["detail"]))
        self.assertFalse(JournalEntry.objects.filter(source_type="fx_revaluation").exists())

    def test_admin_posts_one_branch_only(self):
        resp = self._post(self.admin, self.other_branch.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["preview"]["total_difference"], "150.00")
        entry = JournalEntry.objects.get(pk=resp.data["journal_id"])
        self.assertEqual(entry.branch_id, self.other_branch.pk)
        self.assertEqual(entry.source_type, "fx_revaluation")
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["1010"], (Decimal("150.00"), Decimal("0")))
        # غير محقق: 4720 (فصل فروق العملة غير المحققة عن المحققة).
        self.assertEqual(lines["4720"], (Decimal("0"), Decimal("150.00")))

    def test_admin_posts_company_wide(self):
        resp = self._post(self.admin, "all")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["preview"]["total_difference"], "300.00")
        entry = JournalEntry.objects.get(pk=resp.data["journal_id"])
        self.assertIsNone(entry.branch_id)
        # سطور القيد موزَّعة على الفروع (فرع لكل نصيب) لا سطر واحد بلا فرع:
        # بلا التوزيع كانت معاينة الفرع لا ترى نصيبها فترحّل الفرق مرتين.
        # فالمجموع على الحساب هو 300، والنصيبان موسومان بفرعيهما.
        lines = {}
        for line in entry.lines.all():
            debit, credit = lines.get(line.account.code, (Decimal("0"), Decimal("0")))
            lines[line.account.code] = (debit + line.debit, credit + line.credit)
        self.assertEqual(lines["1010"], (Decimal("300.00"), Decimal("0")))
        shares = JournalLine.objects.filter(entry=entry, account__code="1010").order_by("branch_id")
        self.assertEqual(
            [(line.branch_id, line.debit) for line in shares],
            [(self.branch.pk, Decimal("150.00")), (self.other_branch.pk, Decimal("150.00"))],
        )

    def test_branch_run_leaves_other_branch_untouched(self):
        resp = self._post(self.admin, self.other_branch.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        # فرع آخر لم يُرحَّل فرقه بعد: إعادة التقييم له وحده ترحّل 150.
        resp = self._post(self.admin, self.branch.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["preview"]["total_difference"], "150.00")
        entries = JournalEntry.objects.filter(source_type="fx_revaluation")
        self.assertEqual(sorted(e.branch_id for e in entries), sorted([self.branch.pk, self.other_branch.pk]))

    def test_revaluation_modes_take_same_transaction_lock(self):
        from django.db import connection

        from .services import revalue_currency, revalue_open_invoices

        def capture(execute, sql, params, many, context):
            if "pg_advisory_xact_lock" in sql and params[0].startswith("fx_revaluation:"):
                keys.append(params[0])
            return execute(sql, params, many, context)

        keys = []
        with (
            connection.execute_wrapper(capture),
            patch("currency.services._revalue_currency_locked", return_value=(None, {})),
            patch("currency.services.invoice_revaluation_preview", return_value={"details": []}),
        ):
            for branch in (self.branch, None):
                revalue_currency(self.company, self.usd, self.day_2, branch=branch)
                revalue_open_invoices(self.company, self.usd, self.day_2, branch=branch)
        self.assertEqual(keys, [f"fx_revaluation:{self.company.pk}:{self.usd.pk}"] * 4)
