"""مراجعة 0042 (باتش 0043): عملة أجنبية، تحليل confirm_gap، تدقيق التجاوز، الشاشة.

كل الأرقام محسوبة يدويًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from audit.models import AuditLog
from accounting.services import get_account
from core.models import Currency
from reconciliation.models import BankReconciliation, StatementLine
from reconciliation.services import complete_reconciliation, create_entry_from_statement_line
from rest_framework.test import APIClient
from retail.tests import make_company
from treasury.models import TreasuryAccount


class _Base(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        self.fees = get_account(self.company, "5790")

    def _recon(self, year, month, balance, opening=None, account=None):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=account or self.bank,
            year=year,
            month=month,
            statement_balance=Decimal(balance),
            opening_statement_balance=None if opening is None else Decimal(opening),
        )


class ForeignCurrencyEntryTests(_Base):
    """عيب حاكم في 0042: NameError في مسار العملة الأجنبية."""

    def setUp(self):
        super().setUp()
        self.usd = Currency.objects.create(code="USD", name_ar="دولار", name_en="US Dollar", symbol="$")
        self.usd_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولاري",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
        )
        from treasury.services import post_treasury_transaction

        # تمويل الحساب أولًا: قيد الرسوم يُنزل الرصيد، والرصيد السالب
        # يتوقف لتأكيد صريح لا يخص هذا الاختبار.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.usd_bank,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=datetime.date(2026, 3, 1),
            description="تمويل",
            created_by=self.admin,
        )
        self.recon = self._recon(2026, 3, "-50", opening="0", account=self.usd_bank)

    def _line(self):
        return StatementLine.objects.create(
            reconciliation=self.recon,
            line_date=datetime.date(2026, 3, 10),
            amount=Decimal("-50"),
            description="رسوم بنكية",
        )

    def test_missing_rate_is_refused_with_message_not_500(self):
        line = self._line()
        with self.assertRaisesMessage(ValueError, "سعر الصرف"):
            create_entry_from_statement_line(
                recon=self.recon, line=line, counterpart_account=self.fees, user=self.admin
            )
        line.refresh_from_db()
        self.assertIsNone(line.matched_entry_id)

    def test_rate_is_used_and_entry_posted_in_bank_currency(self):
        line = self._line()
        entry = create_entry_from_statement_line(
            recon=self.recon,
            line=line,
            counterpart_account=self.fees,
            user=self.admin,
            exchange_rate="50",
        )
        line.refresh_from_db()
        self.assertEqual(line.matched_entry_id, entry.pk)
        self.assertEqual(entry.currency_id, self.usd.pk)
        self.assertEqual(entry.exchange_rate, Decimal("50"))
        # 50 دولار × 50 = 2,500 جنيه على حساب المصروفات.
        self.assertEqual(entry.lines.get(account=self.fees).debit, Decimal("2500"))

    def test_bad_rate_refused(self):
        line = self._line()
        with self.assertRaisesMessage(ValueError, "سعر الصرف غير صحيح"):
            create_entry_from_statement_line(
                recon=self.recon, line=line, counterpart_account=self.fees, user=self.admin, exchange_rate="abc"
            )


class ConfirmGapApiTests(_Base):
    def setUp(self):
        super().setUp()
        from treasury.services import post_treasury_transaction

        # قبض 1,000 في يناير: رصيد الدفاتر في نهاية مارس 1,000، فالمطابقتان
        # بفرق صفر ويصل الفحص إلى استمرارية الكشف وحدها.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal("1000"),
            transaction_date=datetime.date(2026, 1, 5),
            description="تمويل",
            created_by=self.admin,
        )
        self._recon(2026, 1, "1000")
        BankReconciliation.objects.filter(year=2026, month=1).update(status=BankReconciliation.Status.COMPLETED)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_false_string_does_not_confirm(self):
        """bool("false") كان True — الآن نص "false" لا يعتمد التجاوز."""
        march = self._recon(2026, 3, "1000")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            f"/api/reconciliation/reconciliations/{march.pk}/complete/",
            {"confirm_gap": "false"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("2026-02", str(resp.json()))

    def test_true_string_confirms_and_audit_keeps_balances(self):
        march = self._recon(2026, 3, "1000")
        resp = self.client.post(
            f"/api/reconciliation/reconciliations/{march.pk}/complete/",
            {"confirm_gap": "true"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        log = (
            AuditLog.objects.filter(resource_type="bank_reconciliation")
            .filter(details__event="statement_gap_confirmed")
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(log)
        # الأرصدة التي قُبلت مسجّلة في نفس القيد.
        self.assertEqual(log.details.get("previous_balance"), "1000.00")
        self.assertEqual(log.details.get("statement_balance"), "1000.00")
        self.assertIn("expected_balance", log.details)


class AcceptedOpeningStillChecksBalanceTests(_Base):
    def test_accepted_opening_arithmetic_enforced(self):
        """رصيد بداية معتمد لا يُلغي فحص (بداية + بنود = رصيد الكشف)."""
        # بلا قيود ولا بنود: الفرق صفر، فيصل الفحص إلى الاستمرارية وحدها.
        recon = self._recon(2026, 3, "0", opening="1000")
        with self.assertRaisesMessage(ValueError, "رصيد الكشف"):
            complete_reconciliation(recon, user=self.admin)
        # الرصيد المعتمد الصحيح (0 = رصيد الكشف بلا بنود) يُكمل.
        recon.opening_statement_balance = Decimal("0")
        recon.save(update_fields=["opening_statement_balance"])
        recon = complete_reconciliation(recon, user=self.admin)
        self.assertEqual(recon.status, BankReconciliation.Status.COMPLETED)

    def test_detail_exposes_continuity_for_screen(self):
        self._recon(2026, 1, "1000")
        BankReconciliation.objects.filter(year=2026, month=1).update(status=BankReconciliation.Status.COMPLETED)
        march = self._recon(2026, 3, "1000")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get(f"/api/reconciliation/reconciliations/{march.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        self.assertTrue(data["continuity"]["gap"])
        self.assertEqual(data["continuity"]["expected_month"], "2026-02")


class OpeningBalanceApiTests(_Base):
    def setUp(self):
        super().setUp()
        self._recon(2026, 1, "1000")
        BankReconciliation.objects.filter(year=2026, month=1).update(status=BankReconciliation.Status.COMPLETED)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_create_accepts_opening_balance_from_screen(self):
        resp = self.client.post(
            "/api/reconciliation/reconciliations/",
            {
                "treasury_account": self.bank.pk,
                "year": 2026,
                "month": 3,
                "statement_balance": "1000",
                "opening_statement_balance": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.json()["opening_statement_balance"]), Decimal("1000"))

    def test_create_without_opening_still_refused(self):
        resp = self.client.post(
            "/api/reconciliation/reconciliations/",
            {
                "treasury_account": self.bank.pk,
                "year": 2026,
                "month": 3,
                "statement_balance": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("2026-02", resp.json()["detail"])

    def test_patch_records_accepted_opening_on_draft(self):
        march = self._recon(2026, 3, "1000")
        resp = self.client.patch(
            f"/api/reconciliation/reconciliations/{march.pk}/",
            {"opening_statement_balance": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        march.refresh_from_db()
        self.assertEqual(march.opening_statement_balance, Decimal("1000"))
        self.assertEqual(march.statement_balance, Decimal("1000"))
