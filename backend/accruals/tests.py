"""اختبارات المصروفات المستحقة والمقدمة — القيود حسابًا بحساب،
والرفضات: دفع فوق المتبقي، دفع بعد الإغلاق، استهلاك مكرر،
عكس مع دفعات/أقساط مسجلة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import (
    effective_journal_lines,
    get_account,
    get_or_create_account,
    seed_default_chart,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Accrual, Amortization, Prepayment


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((l.debit for l in lines), Decimal("0"))
    credit = sum((l.credit for l in lines), Decimal("0"))
    return debit - credit


class AccrualsTestBase(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=branch
        )
        assign_role(self.user, roles["admin"], self.company, branch)
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2025)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2025, 1, 1),
            description="تمويل الصندوق",
        )
        self.exp6000 = get_account(self.company, "6000")

    def _record_accrual(self, amount="12000", date="2025-01-10", due="2025-01-31"):
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.exp6000.pk,
                "amount": amount,
                "description": "إيجار يناير",
                "due_date": due,
                "record_date": date,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _pay(self, accrual_id, amount, date="2025-01-20"):
        return self.client.post(
            f"/api/accruals/accruals/{accrual_id}/pay/",
            {
                "treasury_account": self.cash.pk,
                "amount": amount,
                "payment_date": date,
            },
            format="json",
        )

    def _record_prepayment(self, total="12000", months=12, start="2025-01-01", date="2025-01-01"):
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": total,
                "months": months,
                "start_month": start,
                "description": "إيجار سنة",
                "treasury_account": self.cash.pk,
                "record_date": date,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _amortize(self, prep_id, year, month):
        return self.client.post(
            f"/api/accruals/prepayments/{prep_id}/amortize/", {"year": year, "month": month}, format="json"
        )


class AccrualTests(AccrualsTestBase):
    def test_record_accrual_posts_journal(self):
        data = self._record_accrual()
        self.assertEqual(data["status"], "OPEN")
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("12000"))
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("-12000"))
        self.assertEqual(data["remaining_balance"], "12000.00")

    def test_pay_partial_then_full_closes(self):
        data = self._record_accrual()
        resp = self._pay(data["id"], "5000")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("-7000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("95000"))
        resp = self.client.get(f"/api/accruals/accruals/{data['id']}/")
        self.assertEqual(resp.data["status"], "PARTIALLY_PAID")
        resp = self._pay(data["id"], "7000")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get(f"/api/accruals/accruals/{data['id']}/")
        self.assertEqual(resp.data["status"], "PAID")
        self.assertEqual(resp.data["remaining_balance"], "0.00")

    def test_pay_over_remaining_refused(self):
        data = self._record_accrual()
        resp = self._pay(data["id"], "13000")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_pay_closed_refused(self):
        data = self._record_accrual()
        self._pay(data["id"], "12000")
        resp = self._pay(data["id"], "100")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_payment_restores(self):
        data = self._record_accrual()
        payment = self._pay(data["id"], "5000")
        self.assertEqual(payment.status_code, 201, payment.content)
        resp = self.client.post(f"/api/accruals/accrual-payments/{payment.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("-12000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))
        resp2 = self.client.post(f"/api/accruals/accrual-payments/{payment.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp2.status_code, 400, resp2.content)

    def test_reverse_accrual_without_payments(self):
        data = self._record_accrual()
        resp = self.client.post(f"/api/accruals/accruals/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        # اتفاق الأرصدة بعد إصلاح العكس: قيد التسجيل الأصلي يبقى داخلًا
        # في الأرصدة وقيد العكس يلغيه — المصروف 0 والالتزام 0.
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0"))

    def test_reverse_accrual_with_payments_refused(self):
        data = self._record_accrual()
        self._pay(data["id"], "5000")
        resp = self.client.post(f"/api/accruals/accruals/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_chart_has_2120_and_backfill(self):
        self.assertEqual(get_account(self.company, "2120").name_ar, "مصروفات مستحقة")
        from accounting.models import ChartOfAccount

        ChartOfAccount.objects.filter(company=self.company, code="2120").delete()
        account = get_or_create_account(self.company, "2120")
        self.assertEqual(account.kind, "liability")


class AccrualDueDateTests(AccrualsTestBase):
    """AC-04: تاريخ استحقاق الاستحقاق لا يسبق تاريخ تسجيله."""

    def test_due_date_before_record_date_refused(self):
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.exp6000.pk,
                "amount": "12000",
                "description": "إيجار يناير",
                "due_date": "2025-01-05",
                "record_date": "2025-01-10",
            },
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا يمكن أن يسبق", str(resp.data))
        self.assertFalse(Accrual.objects.filter(company=self.company).exists())
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="accrual").exists())

    def test_due_date_equal_to_record_date_accepted(self):
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.exp6000.pk,
                "amount": "12000",
                "description": "إيجار يناير",
                "due_date": "2025-01-10",
                "record_date": "2025-01-10",
            },
            format="json",
        )

        self.assertEqual(resp.status_code, 201, resp.content)


class PrepaymentTests(AccrualsTestBase):
    def test_record_prepayment_posts_journal(self):
        data = self._record_prepayment()
        self.assertEqual(data["status"], "ACTIVE")
        self.assertEqual(data["monthly_amount"], "1000.00")
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("12000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("88000"))

    def test_amortize_month(self):
        data = self._record_prepayment()
        resp = self._amortize(data["id"], 2025, 1)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["amount"], "1000.00")
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("1000"))
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("11000"))
        resp = self.client.get(f"/api/accruals/prepayments/{data['id']}/")
        self.assertEqual(resp.data["months_amortized"], 1)
        self.assertEqual(resp.data["remaining_balance"], "11000.00")

    def test_double_amortize_refused(self):
        data = self._record_prepayment()
        self.assertEqual(self._amortize(data["id"], 2025, 1).status_code, 201)
        resp = self._amortize(data["id"], 2025, 1)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_amortize_out_of_range_refused(self):
        data = self._record_prepayment()
        self.assertEqual(self._amortize(data["id"], 2026, 12).status_code, 400)
        self.assertEqual(self._amortize(data["id"], 2028, 1).status_code, 400)

    def test_last_month_takes_remainder(self):
        data = self._record_prepayment(total="10000", months=3)
        amounts = []
        for m in (1, 2, 3):
            resp = self._amortize(data["id"], 2025, m)
            self.assertEqual(resp.status_code, 201, resp.content)
            amounts.append(resp.data["amount"])
        self.assertEqual(amounts, ["3333.33", "3333.33", "3333.34"])
        resp = self.client.get(f"/api/accruals/prepayments/{data['id']}/")
        self.assertEqual(resp.data["status"], "COMPLETED")
        self.assertEqual(resp.data["remaining_balance"], "0.00")
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("10000"))
        # بعد الاكتمال لا استهلاك إضافي.
        self.assertEqual(self._amortize(data["id"], 2025, 4).status_code, 400)

    def test_run_amortization_month(self):
        self._record_prepayment(total="12000", months=12)
        self._record_prepayment(total="6000", months=6, start="2025-02-01", date="2025-02-01")
        resp = self.client.post("/api/accruals/amortization-runs/", {"year": 2025, "month": 2}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["posted"]), 2)
        self.assertEqual(resp.data["skipped"], [])
        # تشغيل ثانٍ لنفس الشهر: الكل skipped.
        resp = self.client.post("/api/accruals/amortization-runs/", {"year": 2025, "month": 2}, format="json")
        self.assertEqual(resp.data["posted"], [])
        self.assertEqual(len(resp.data["skipped"]), 2)
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("2000"))

    def test_schedule_endpoint(self):
        data = self._record_prepayment(total="12000", months=12)
        self._amortize(data["id"], 2025, 1)
        resp = self.client.get(f"/api/accruals/prepayments/{data['id']}/schedule/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["schedule"]), 12)
        self.assertEqual(resp.data["schedule"][0]["amortized"], True)
        self.assertEqual(resp.data["schedule"][1]["amortized"], False)
        self.assertEqual(resp.data["schedule"][0]["amount"], "1000.00")

    def test_reverse_amortization_then_reamortize(self):
        data = self._record_prepayment()
        row = self._amortize(data["id"], 2025, 1)
        resp = self.client.post(f"/api/accruals/amortizations/{row.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        # اتفاق الأرصدة بعد إصلاح العكس: قيد القسط الأصلي يبقى داخلًا
        # في الأرصدة وقيد العكس يلغيه — المقدم يعود 12000 والمصروف 0.
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("12000"))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        resp = self._amortize(data["id"], 2025, 1)
        self.assertEqual(resp.status_code, 201, resp.content)
        # بعد إعادة الاستهلاك: المقدم 11000 والمصروف 1000.
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("11000"))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("1000"))

    def test_reverse_prepayment_with_amortization_refused(self):
        data = self._record_prepayment()
        self._amortize(data["id"], 2025, 1)
        resp = self.client.post(f"/api/accruals/prepayments/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_prepayment_restores(self):
        data = self._record_prepayment()
        resp = self.client.post(f"/api/accruals/prepayments/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))


class PrepaymentStartDateTests(AccrualsTestBase):
    """تاريخ بداية المصروف المقدم: مفقود أو غير صحيح → 400 برسالة واضحة،
    بلا قيد وبلا حركة خزينة (كان يفشل بخطأ خادم 500)."""

    def _post_prepayment(self, start_month):
        payload = {
            "expense_account": self.exp6000.pk,
            "total_amount": "12000",
            "months": 12,
            "description": "إيجار سنة",
            "treasury_account": self.cash.pk,
            "record_date": "2025-01-01",
        }
        if start_month is not None:
            payload["start_month"] = start_month
        return self.client.post("/api/accruals/prepayments/", payload, format="json")

    def _assert_nothing_posted(self, journals_before, txns_before):
        from accounting.models import JournalEntry

        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), journals_before)
        self.assertEqual(TreasuryTransaction.objects.filter(treasury_account=self.cash).count(), txns_before)
        self.assertEqual(Prepayment.objects.filter(company=self.company).count(), 0)
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))

    def test_missing_start_month_returns_400(self):
        from accounting.models import JournalEntry

        journals_before = JournalEntry.objects.filter(company=self.company).count()
        txns_before = TreasuryTransaction.objects.filter(treasury_account=self.cash).count()
        resp = self._post_prepayment(None)
        self.assertEqual(resp.status_code, 400, resp.content)
        # التحقق صار في مسلسل الإدخال: رسالة الحقل بدل رسالة خدمة عامة.
        self.assertTrue(
            "start_month" in resp.data or "تاريخ بداية المصروف المقدم" in str(resp.data),
            resp.data,
        )
        self._assert_nothing_posted(journals_before, txns_before)

    def test_empty_start_month_returns_400(self):
        from accounting.models import JournalEntry

        journals_before = JournalEntry.objects.filter(company=self.company).count()
        txns_before = TreasuryTransaction.objects.filter(treasury_account=self.cash).count()
        resp = self._post_prepayment("")
        self.assertEqual(resp.status_code, 400, resp.content)
        # التحقق صار في مسلسل الإدخال: رسالة الحقل بدل رسالة خدمة عامة.
        self.assertTrue(
            "start_month" in resp.data or "تاريخ بداية المصروف المقدم" in str(resp.data),
            resp.data,
        )
        self._assert_nothing_posted(journals_before, txns_before)

    def test_invalid_start_month_returns_400(self):
        from accounting.models import JournalEntry

        for bad in ("not-a-date", "2025-13-01", "2025-02-30"):
            with self.subTest(bad=bad):
                journals_before = JournalEntry.objects.filter(company=self.company).count()
                txns_before = TreasuryTransaction.objects.filter(treasury_account=self.cash).count()
                resp = self._post_prepayment(bad)
                self.assertEqual(resp.status_code, 400, resp.content)
                # التحقق صار في مسلسل الإدخال: رسالة الحقل بدل رسالة خدمة عامة.
                self.assertTrue(
                    "start_month" in resp.data or "تاريخ بداية المصروف المقدم" in str(resp.data),
                    resp.data,
                )
                self._assert_nothing_posted(journals_before, txns_before)

    def test_service_rejects_none_start_month(self):
        from django.core.exceptions import ValidationError

        from accruals.services import record_prepayment

        with self.assertRaises(ValidationError) as ctx:
            record_prepayment(
                company=self.company,
                expense_account=self.exp6000,
                total_amount="12000",
                months=12,
                start_month=None,
                description="إيجار سنة",
                treasury_account=self.cash,
                record_date=datetime.date(2025, 1, 1),
            )
        self.assertIn("تاريخ بداية المصروف المقدم", str(ctx.exception))
        self.assertEqual(Prepayment.objects.filter(company=self.company).count(), 0)


class PrepaymentBeforeRecordDateTests(AccrualsTestBase):
    """لا استهلاك قبل شهر التسجيل: بداية الجدول لا تسبق شهر record_date،
    ولو وُجد سجل قديم ببداية سابقة يُرفض قسط الشهر السابق للتسجيل."""

    def _post(self, start, record):
        return self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": "12000",
                "months": 12,
                "start_month": start,
                "description": "إيجار سنة",
                "treasury_account": self.cash.pk,
                "record_date": record,
            },
            format="json",
        )

    def test_start_month_before_record_month_refused_nothing_posted(self):
        resp = self._post("2025-01-01", "2025-06-15")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قبل شهر تاريخ التسجيل", str(resp.data))
        self.assertEqual(Prepayment.objects.filter(company=self.company).count(), 0)
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))

    def test_start_same_month_as_record_allowed_and_amortizes(self):
        # نفس الشهر مسموح ولو كان يوم البداية قبل يوم الدفع.
        resp = self._post("2025-01-01", "2025-01-15")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._amortize(resp.data["id"], 2025, 1).status_code, 201)

    def test_amortize_month_before_record_month_refused_legacy_row(self):
        data = self._record_prepayment(start="2025-01-01", date="2025-01-01")
        # سجل قديم: تاريخ التسجيل بعد شهر البداية.
        Prepayment.objects.filter(pk=data["id"]).update(record_date=datetime.date(2025, 2, 15))
        resp = self._amortize(data["id"], 2025, 1)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قبل شهر تسجيل المصروف المقدم", str(resp.data))
        self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
        # شهر التسجيل نفسه يُستهلك عاديًا، وتشغيل الشهر السابق يُتخطّى.
        run = self.client.post("/api/accruals/amortization-runs/", {"year": 2025, "month": 1}, format="json")
        self.assertEqual(run.status_code, 200, run.content)
        self.assertEqual(run.data["posted"], [])
        self.assertEqual(run.data["skipped"][0]["reason"], "الشهر قبل شهر تسجيل المقدم")
        self.assertEqual(self._amortize(data["id"], 2025, 2).status_code, 201)

    def test_service_rejects_start_before_record_with_string_dates(self):
        from django.core.exceptions import ValidationError

        from accruals.services import record_prepayment

        with self.assertRaises(ValidationError) as ctx:
            record_prepayment(
                company=self.company,
                expense_account=self.exp6000,
                total_amount="12000",
                months=12,
                start_month="2025-01-01",
                description="إيجار سنة",
                treasury_account=self.cash,
                record_date="2025-06-15",
            )
        self.assertIn("قبل شهر تاريخ التسجيل", str(ctx.exception))
        self.assertEqual(Prepayment.objects.filter(company=self.company).count(), 0)


class AmortizationRunValidationTests(AccrualsTestBase):
    """ACC-01: سنة أو شهر مفقود/غير صحيح في تشغيل الاستهلاك → 400
    قبل أي ترحيل، لا 500 من int(None)."""

    def test_missing_or_invalid_year_month_returns_400_and_posts_nothing(self):
        self._record_prepayment(total="12000", months=12)
        payloads = [
            {},
            {"year": 2025},
            {"month": 1},
            {"year": None, "month": 1},
            {"year": 2025, "month": None},
            {"year": "", "month": 1},
            {"year": 2025, "month": ""},
            {"year": "abc", "month": 1},
            {"year": 2025, "month": "abc"},
            {"year": 0, "month": 1},
            {"year": 10000, "month": 1},
            {"year": 2025, "month": 0},
            {"year": 2025, "month": 13},
            {"year": True, "month": 1},
            {"year": 2025, "month": True},
            {"year": 2025.5, "month": 1},
            {"year": 2025, "month": 1.5},
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                resp = self.client.post("/api/accruals/amortization-runs/", payload, format="json")
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertEqual(Amortization.objects.filter(company=self.company).count(), 0)
                self.assertEqual(gl_balance(self.company, "1300"), Decimal("12000"))
                self.assertEqual(gl_balance(self.company, "6000"), Decimal("0"))
