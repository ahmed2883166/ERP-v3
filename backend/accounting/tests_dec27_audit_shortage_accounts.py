"""أمر جرد حساب عجز العهدة: قراءة فقط، ويكشف الشركة بلا 1155 وبلا ربط."""

import io
import json
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from accounting.management.commands import audit_shortage_accounts as audit_command
from accounting.models import ChartOfAccount
from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    return company


class AuditShortageAccountsTests(TestCase):
    def _run(self, *args):
        out = io.StringIO()
        call_command("audit_shortage_accounts", *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def test_company_with_default_chart_is_ready_and_nothing_is_written(self):
        company = make_company()
        before = ChartOfAccount.objects.filter(company=company).count()

        payload = json.loads(self._run("--json"))
        rows = payload["companies"]
        row = next(r for r in rows if r["company_id"] == company.pk)

        self.assertTrue(row["has_1155"])
        self.assertEqual(row["verdict"], "جاهزة")
        self.assertEqual(ChartOfAccount.objects.filter(company=company).count(), before)

    def test_company_without_1155_is_flagged(self):
        company = make_company()
        get_account(company, "1155").delete()

        payload = json.loads(self._run("--json"))
        rows = payload["companies"]
        row = next(r for r in rows if r["company_id"] == company.pk)

        self.assertFalse(row["has_1155"])
        self.assertEqual(row["verdict"], "تحتاج 1155 أو ربط")
        self.assertFalse(ChartOfAccount.objects.filter(company=company, code="1155").exists())

    def test_unreadable_company_warns_on_stderr_and_exits_nonzero(self):
        company = make_company()
        original = audit_command.Command._audit_company

        def flaky(self_, company_row):
            if company_row.pk == company.pk:
                raise RuntimeError("داتا غريبة")
            return original(self_, company_row)

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(audit_command.Command, "_audit_company", flaky):
            with self.assertRaises(SystemExit) as raised:
                call_command("audit_shortage_accounts", stdout=out, stderr=err)

        self.assertEqual(raised.exception.code, 1)
        # تفصيل التحذير على stderr وحده، وسطر الإجمالى على stdout يعدّها.
        self.assertIn("تعذّر فحصها", err.getvalue())
        self.assertIn("داتا غريبة", err.getvalue())
        self.assertNotIn("داتا غريبة", out.getvalue())
        self.assertIn("1 تعذّر فحصها", out.getvalue())

    def test_json_mode_exits_nonzero_when_a_company_is_unreadable(self):
        company = make_company()
        original = audit_command.Command._audit_company

        def flaky(self_, company_row):
            if company_row.pk == company.pk:
                raise RuntimeError("داتا غريبة")
            return original(self_, company_row)

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(audit_command.Command, "_audit_company", flaky):
            with self.assertRaises(SystemExit) as raised:
                call_command("audit_shortage_accounts", "--json", stdout=out, stderr=err)

        self.assertEqual(raised.exception.code, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["companies"], [])
        self.assertIn("تعذّر فحصها", payload["warnings"][0])
