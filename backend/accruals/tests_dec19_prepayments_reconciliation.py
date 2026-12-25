"""تقرير مطابقة المصروفات المقدمة (M-008/ب).

الغرض: إثبات أن رصيد دفتر الأصل (شجرة 1300 أو حساب الدليل المختار) يساوي
مجموع «المتبقي» على المقدمات المفتوحة، مع فصل المعكوس في عمود وحده — لأن
قيد العكس أعاد المبلغ للخزينة وألغى الأصل، فلا يصح أن يظهر متبقيًا.
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import get_account, post_journal
from core.models import User
from permissions.services import assign_role, seed_default_roles

from .services import prepayments_reconciliation
from .tests import AccrualsTestBase


class PrepaymentsReconciliationTests(AccrualsTestBase):
    def _two_prepayments(self):
        first = self._record_prepayment(total="12000", months=12)
        second = self._record_prepayment(total="12000", months=12, date="2025-02-01", start="2025-02-01")
        return first, second

    def test_reconciliation_ties_ledger_to_open_remaining(self):
        first, second = self._two_prepayments()
        self.assertEqual(self._amortize(first["id"], 2025, 1).status_code, 201)
        rev = self.client.post(f"/api/accruals/prepayments/{second['id']}/reverse/", {}, format="json")
        self.assertEqual(rev.status_code, 200, rev.content)

        data = prepayments_reconciliation(self.company)
        totals = data["totals"]
        self.assertEqual(Decimal(totals["total_amount"]), Decimal("24000"))
        self.assertEqual(Decimal(totals["amortized_amount"]), Decimal("1000"))
        # المعكوس خارج المتبقي: 11,000 فقط.
        self.assertEqual(Decimal(totals["remaining_balance"]), Decimal("11000"))
        self.assertEqual(Decimal(totals["reversed_amount"]), Decimal("12000"))
        self.assertEqual(totals["open_count"], 1)
        self.assertEqual(totals["reversed_count"], 1)
        # دفتر الأصل = المتبقي على المفتوح، والفرق صفر.
        self.assertEqual(Decimal(data["ledger_balance"]), Decimal("11000"))
        self.assertEqual(Decimal(data["difference"]), Decimal("0.00"))
        self.assertTrue(data["balanced"])
        # كل صف مطابق: الإجمالي = المستهلك + المتبقي.
        self.assertTrue(all(row["tied_out"] for row in data["rows"]))

    def test_reconciliation_rows_carry_status_and_zero_for_reversed(self):
        _first, second = self._two_prepayments()
        self.client.post(f"/api/accruals/prepayments/{second['id']}/reverse/", {}, format="json")
        data = prepayments_reconciliation(self.company)
        reversed_row = next(row for row in data["rows"] if row["id"] == second["id"])
        self.assertEqual(reversed_row["status"], "REVERSED")
        self.assertEqual(Decimal(reversed_row["remaining_balance"]), Decimal("0.00"))

    def test_endpoint_returns_report(self):
        first, _second = self._two_prepayments()
        self.assertEqual(self._amortize(first["id"], 2025, 1).status_code, 201)
        resp = self.client.get("/api/accruals/prepayments/reconciliation/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["totals"]["remaining_balance"]), Decimal("23000"))
        self.assertTrue(resp.data["balanced"])

    def test_difference_is_reported_when_ledger_has_a_manual_entry(self):
        """قيد يدوي 500 على 1300 ⇒ الدفتر 12,500 والمتبقي 12,000 وفرق 500."""
        self._record_prepayment(total="12000", months=12)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2025, 3, 1),
            description="قيد يدوي على حساب المقدم",
            lines=[
                {"account": "1300", "debit": Decimal("500")},
                {"account": "1000", "credit": Decimal("500")},
            ],
            confirm_negative_treasury=True,
        )
        data = prepayments_reconciliation(self.company)
        self.assertEqual(Decimal(data["totals"]["remaining_balance"]), Decimal("12000"))
        self.assertEqual(Decimal(data["ledger_balance"]), Decimal("12500"))
        self.assertEqual(Decimal(data["difference"]), Decimal("500"))
        self.assertFalse(data["balanced"])
        self.assertIn("فرق", data["note_ar"])

    def test_endpoint_is_for_all_branches_viewers_only(self):
        """تقرير شركة: صاحب branch:all فقط — مستخدم فرع ياخد 403."""
        self._record_prepayment(total="12000", months=12)
        roles = seed_default_roles(self.company)
        branch = self.company.branches.filter(is_main=True).first()
        scoped = User.objects.create_user(
            username="acc_viewer", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=branch
        )
        assign_role(scoped, roles["accountant"], self.company, branch)
        client = APIClient()
        client.force_authenticate(user=scoped)
        # الصلاحية نفسها موجودة: القائمة تُقرأ عادي — المنع من بوابة الفروع.
        self.assertEqual(client.get("/api/accruals/prepayments/").status_code, 200)
        denied = client.get("/api/accruals/prepayments/reconciliation/")
        self.assertEqual(denied.status_code, 403, denied.content)
        allowed = self.client.get("/api/accruals/prepayments/reconciliation/")
        self.assertEqual(allowed.status_code, 200, allowed.content)

    def test_subtree_account_with_unrelated_code_is_in_the_tie(self):
        """حساب فرعي تحت 1300 بكود لا يبدأ بـ"1300" يدخل المطابقة."""
        self._record_prepayment(total="12000", months=12)
        root = get_account(self.company, "1300")
        sub = ChartOfAccount.objects.create(
            company=self.company,
            code="1390",
            name_ar="مقدمات أخرى (فرعي)",
            kind=ChartOfAccount.Kind.ASSET,
            parent=root,
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2025, 3, 1),
            description="قيد يدوي على الحساب الفرعي",
            lines=[
                {"account": sub.code, "debit": Decimal("700")},
                {"account": "1000", "credit": Decimal("700")},
            ],
            confirm_negative_treasury=True,
        )
        data = prepayments_reconciliation(self.company)
        self.assertEqual(Decimal(data["ledger_balance"]), Decimal("12700"))
        self.assertEqual(Decimal(data["difference"]), Decimal("700"))
        self.assertFalse(data["balanced"])
