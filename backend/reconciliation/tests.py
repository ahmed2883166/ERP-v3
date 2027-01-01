"""اختبارات مطابقة البنك: المعادلة، بوابة الفرق صفر، الموانع،
الترحيل للفترة التالية، القفل وإعادة الفتح، والصلاحيات."""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from core.models import User
from modules.tests import make_company
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import BankReconciliation
from .services import (
    book_balance,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    reopen_reconciliation,
)


def _month_bounds():
    today = datetime.date.today()
    last = calendar.monthrange(today.year, today.month)[1]
    return (
        datetime.date(today.year, today.month, 1),
        datetime.date(today.year, today.month, last),
        today.year,
        today.month,
    )


# «النهاردة» مثبتة على آخر يوم في الشهر الحالي: إيصالات التست مؤرَّخة بأيام
# ٥/٢٨ من الشهر الجاري، وفي أول الشهر تكون مستقبلية فيرفضها حارس «لا مستند
# بتاريخ لم يأت بعد». التثبيت لا يغيّر أي رقم متوقع.
_TODAY = datetime.date.today()
_MONTH_END = datetime.date(_TODAY.year, _TODAY.month, calendar.monthrange(_TODAY.year, _TODAY.month)[1])


@override_settings(TEST_TODAY=_MONTH_END)
class ReconciliationTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank_account = get_account(self.company, "1010")
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=self.bank_account,
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        roles = seed_default_roles(self.company)
        self.viewer = User.objects.create_user(
            username="viewer",
            password="Viewer123",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.viewer, roles["viewer"], self.company, self.branch)
        self.start, self.end, self.year, self.month = _month_bounds()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _receipt(self, amount, day=5):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal(str(amount)),
            transaction_date=datetime.date(self.year, self.month, day),
            description="قبض اختبار",
            created_by=self.user,
        )

    def _payment(self, amount, day=10):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="PAYMENT",
            amount=Decimal(str(amount)),
            transaction_date=datetime.date(self.year, self.month, day),
            description="صرف اختبار",
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def _recon(self, statement_balance):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.year,
            month=self.month,
            statement_balance=Decimal(str(statement_balance)),
            created_by=self.user,
        )

    # -- المعادلة والرصيد الدفتري ----------------------------------------
    def test_book_balance_includes_opening_and_effective_lines(self):
        self._receipt(500)
        self._payment(200)
        # افتتاحي 1000 + 500 − 200 = 1300.
        self.assertEqual(book_balance(self.company, self.bank, self.end), Decimal("1300"))

    def test_matching_math_and_zero_difference_completion(self):
        receipt = self._receipt(500)  # قيد دفتري إيداع.
        self._payment(200)  # قيد دفتري سحب.
        # الرصيد الدفتري 1300؛ الكشف يظهر الإيداع فقط (السحب معلّق).
        recon = self._recon("1500")
        summary = compute_summary(recon)
        self.assertEqual(summary["book_balance"], Decimal("1300"))
        # قبل المطابقة: الإيداع غير مطابَق بعد فيُحسب إيداعًا بالطريق،
        # والسحب غير المطابَق شيكًا معلّقًا — معدّل = 1300 − 500 + 200.
        self.assertEqual(summary["deposits_in_transit"], Decimal("500"))
        self.assertEqual(summary["outstanding_cheques"], Decimal("200"))
        self.assertEqual(summary["adjusted_balance"], Decimal("1000"))
        self.assertEqual(summary["difference"], Decimal("500"))
        self.assertFalse(summary["can_complete"])
        # مطابقة بند الكشف بالإيداع.
        from .services import add_statement_line, match_statement_line

        line = add_statement_line(
            recon=recon,
            line_date=self.start,
            description="إيداع بالكشف",
            amount=Decimal("500"),
            user=self.user,
        )
        match_statement_line(
            recon=recon,
            line=line,
            journal_entry=receipt.journal_entry,
            user=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["deposits_in_transit"], Decimal("0"))
        self.assertEqual(summary["outstanding_cheques"], Decimal("200"))
        self.assertEqual(summary["adjusted_balance"], Decimal("1500"))
        self.assertEqual(summary["difference"], Decimal("0"))
        self.assertTrue(summary["can_complete"])
        recon = complete_reconciliation(recon, user=self.user)
        self.assertEqual(recon.status, BankReconciliation.Status.COMPLETED)
        self.assertEqual(recon.difference, Decimal("0"))
        # السحب غير المطابَق رُحّل كشيك معلّق.
        self.assertEqual(recon.carried_items.count(), 1)
        carried = recon.carried_items.first()
        self.assertEqual(carried.amount, Decimal("-200"))
        self.assertEqual(carried.kind, "OUTSTANDING_CHEQUE")

    def test_second_complete_on_stale_object_no_double_carry_forward(self):
        # طلبا إكمال متزامنان: الثاني بكائن قديم (مسودة في الذاكرة)
        # يجب أن يُرفض بعد قفل الصف، والمعلّقة لا تتكرر.
        self._payment(200)
        recon = self._recon("1000")
        stale = BankReconciliation.objects.get(pk=recon.pk)
        complete_reconciliation(recon, user=self.user)
        self.assertEqual(recon.carried_items.count(), 1)
        with self.assertRaisesMessage(ValueError, "مقفلة"):
            complete_reconciliation(stale, user=self.user)
        self.assertEqual(recon.carried_items.count(), 1)

    def test_single_match_amount_mismatch_refused(self):
        receipt = self._receipt(500)
        recon = self._recon("1500")
        from .services import add_statement_line, match_statement_line

        line = add_statement_line(
            recon=recon,
            line_date=self.start,
            description="إيداع بمبلغ مختلف",
            amount=Decimal("450"),
            user=self.user,
        )
        # المطابقة الافتراضية بكامل متبقي القيد (500) تتجاوز البند (450)
        # فتُرفض؛ والمطابقة الجزئية بمبلغ صريح 450 تُقبل ويبقى من القيد 50.
        with self.assertRaisesMessage(ValueError, "يتجاوز المتبقي من بند الكشف"):
            match_statement_line(recon=recon, line=line, journal_entry=receipt.journal_entry, user=self.user)
        line.refresh_from_db()
        self.assertIsNone(line.matched_entry_id)
        match_statement_line(
            recon=recon,
            line=line,
            journal_entry=receipt.journal_entry,
            user=self.user,
            amount=Decimal("450"),
        )
        line.refresh_from_db()
        self.assertEqual(line.matched_total, Decimal("450.00"))
        self.assertEqual(line.match_status, "MATCHED")
        book = {i["entry_id"]: i for i in compute_summary(recon)["book_items"]}
        self.assertEqual(book[receipt.journal_entry_id]["unmatched_amount"], Decimal("50.00"))

    def test_complete_refused_with_nonzero_difference(self):
        self._receipt(500)
        recon = self._recon("9999")
        with self.assertRaisesMessage(ValueError, "الفرق ليس صفرًا"):
            complete_reconciliation(recon, user=self.user)
        recon.refresh_from_db()
        self.assertEqual(recon.status, BankReconciliation.Status.DRAFT)

    def test_unmatched_statement_line_blocks_completion(self):
        receipt = self._receipt(500)
        recon = self._recon("1500")
        from .services import add_statement_line, match_statement_line

        # أولًا نطابِق الإيداع الظاهر في الكشف بقيد القبض.
        line = add_statement_line(
            recon=recon,
            line_date=self.start,
            description="إيداع بالكشف",
            amount=Decimal("500"),
            user=self.user,
        )
        match_statement_line(
            recon=recon,
            line=line,
            journal_entry=receipt.journal_entry,
            user=self.user,
        )
        # ثم بند في الكشف بلا أثر في الدفاتر (مصاريف بنكية غير مسجلة):
        # رصيد الكشف الحقيقي يصبح 1450 (1500 − 50) فيُظهر الفرق −50.
        recon.statement_balance = Decimal("1450")
        recon.save(update_fields=["statement_balance"])
        add_statement_line(
            recon=recon,
            line_date=self.start,
            description="مصاريف بنكية",
            amount=Decimal("-50"),
            user=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["difference"], Decimal("-50"))
        self.assertFalse(summary["can_complete"])

    # -- موانع المسودات ---------------------------------------------------
    def test_draft_journal_blocks_completion(self):
        entry = JournalEntry.objects.create(
            company=self.company,
            number="JE-DRAFT",
            entry_date=self.start,
            status=JournalEntry.Status.DRAFT,
            description="مسودة على البنك",
        )
        JournalLine.objects.create(
            entry=entry,
            account=self.bank_account,
            debit=Decimal("100"),
            credit=Decimal("0"),
        )
        JournalLine.objects.create(
            entry=entry,
            account=get_account(self.company, "4200"),
            debit=Decimal("0"),
            credit=Decimal("100"),
        )
        recon = self._recon("1000")
        summary = compute_summary(recon)
        self.assertEqual(len(summary["blockers"]), 1)
        self.assertEqual(summary["blockers"][0]["kind"], "draft_journals")
        self.assertFalse(summary["can_complete"])
        with self.assertRaisesMessage(ValueError, "موانع"):
            complete_reconciliation(recon, user=self.user)

    # -- الترحيل للفترة التالية -------------------------------------------
    def test_outstanding_carries_forward_to_next_month(self):
        self._payment(200)
        recon = self._recon("800")  # دفتري 800 (1000−200)، الكشف 800؟ لا:
        # دفتري = 1000 − 200 = 800؛ سحب معلّق 200 → معدّل 1000؛
        # الكشف يجب أن يكون 1000 حتى يكون الفرق صفرًا.
        recon.statement_balance = Decimal("1000")
        recon.save(update_fields=["statement_balance"])
        complete_reconciliation(recon, user=self.user)
        # الشهر التالي: السحب المعلّق يظهر كبند افتتاحي.
        if self.month == 12:
            ny, nm = self.year + 1, 1
        else:
            ny, nm = self.year, self.month + 1
        recon2 = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=ny,
            month=nm,
            statement_balance=Decimal("1000"),
            created_by=self.user,
        )
        summary = compute_summary(recon2)
        carried = [i for i in summary["book_items"] if i["carried"]]
        self.assertEqual(len(carried), 1)
        self.assertEqual(carried[0]["amount"], Decimal("-200"))

    # -- القفل وإعادة الفتح ------------------------------------------------
    def test_completed_reconciliation_is_locked(self):
        recon = self._recon("1000")
        complete_reconciliation(recon, user=self.user)
        from .services import add_statement_line

        with self.assertRaisesMessage(ValueError, "مقفلة"):
            add_statement_line(
                recon=recon,
                line_date=self.start,
                description="x",
                amount=Decimal("10"),
                user=self.user,
            )

    def test_reopen_clears_carried_items(self):
        self._payment(200)
        recon = self._recon("1000")
        complete_reconciliation(recon, user=self.user)
        self.assertEqual(recon.carried_items.count(), 1)
        reopen_reconciliation(recon, user=self.user)
        recon.refresh_from_db()
        self.assertEqual(recon.status, BankReconciliation.Status.DRAFT)
        self.assertEqual(recon.carried_items.count(), 0)

    def test_reopen_refused_when_newer_reconciliation_exists(self):
        recon = self._recon("1000")
        complete_reconciliation(recon, user=self.user)
        if self.month == 12:
            ny, nm = self.year + 1, 1
        else:
            ny, nm = self.year, self.month + 1
        create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=ny,
            month=nm,
            statement_balance=Decimal("1000"),
            created_by=self.user,
        )
        with self.assertRaisesMessage(ValueError, "أحدث"):
            reopen_reconciliation(recon, user=self.user)

    # -- قواعد الإنشاء -----------------------------------------------------
    def test_cash_account_refused_and_duplicate_refused(self):
        with self.assertRaisesMessage(ValueError, "للبنك فقط"):
            create_reconciliation(
                company=self.company,
                treasury_account=self.cash,
                year=self.year,
                month=self.month,
                statement_balance=Decimal("0"),
                created_by=self.user,
            )
        self._recon("1000")
        with self.assertRaisesMessage(ValueError, "بالفعل"):
            self._recon("1000")

    def test_reconciliation_posts_no_journals(self):
        before = JournalEntry.objects.filter(company=self.company).count()
        self._receipt(100)
        # كشف 1000: دفتري 1100 − إيداع بالطريق 100 = معدّل 1000، فرق صفر.
        recon = self._recon("1000")
        complete_reconciliation(recon, user=self.user)
        # القيد الوحيد هو قيد القبض نفسه — المطابقة لم ترحّل شيئًا.
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company).count(),
            before + 1,
        )

    # -- الواجهة والصلاحيات -------------------------------------------------
    def test_api_create_complete_and_viewer_forbidden(self):
        url = "/api/reconciliation/reconciliations/"
        res = self.client.post(
            url,
            {
                "treasury_account": self.bank.pk,
                "year": self.year,
                "month": self.month,
                "statement_balance": "1000",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        recon_id = res.data["id"]
        res = self.client.post(f"{url}{recon_id}/complete/", {}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.client.force_authenticate(user=self.viewer)
        res = self.client.post(
            url,
            {
                "treasury_account": self.bank.pk,
                "year": self.year,
                "month": self.month,
                "statement_balance": "1000",
            },
            format="json",
        )
        self.assertEqual(res.status_code, 403)

    # -- بند كشف غير مطابَق يمنع الإكمال حتى بصافي فرق صفر -----------------
    def test_zero_net_unmatched_lines_block_completion(self):
        from .services import add_statement_line

        # الرصيد الدفتري 1000 = رصيد الكشف → الفرق صفر قبل أي بنود.
        recon = self._recon("1000")
        add_statement_line(
            recon=recon, line_date=self.start, description="إيداع", amount=Decimal("1000"), user=self.user
        )
        add_statement_line(
            recon=recon, line_date=self.start, description="سحب", amount=Decimal("-1000"), user=self.user
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["difference"], Decimal("0"))
        self.assertEqual(summary["statement_lines_total"], Decimal("0"))
        self.assertEqual(len(summary["unmatched_statement_lines"]), 2)
        self.assertFalse(summary["can_complete"])
        self.assertEqual([b["kind"] for b in summary["blockers"]], ["unmatched_statement_lines"])
        with self.assertRaisesMessage(ValueError, "موانع"):
            complete_reconciliation(recon, user=self.user)
        recon.refresh_from_db()
        self.assertEqual(recon.status, BankReconciliation.Status.DRAFT)
        self.assertEqual(recon.carried_items.count(), 0)

    def test_all_lines_matched_allows_completion(self):
        from .services import add_statement_line, match_statement_line

        receipt = self._receipt(500)
        recon = self._recon("1500")
        line = add_statement_line(
            recon=recon, line_date=self.start, description="إيداع", amount=Decimal("500"), user=self.user
        )
        match_statement_line(recon=recon, line=line, journal_entry=receipt.journal_entry, user=self.user)
        summary = compute_summary(recon)
        self.assertEqual(summary["unmatched_statement_lines"], [])
        self.assertEqual(summary["blockers"], [])
        self.assertTrue(summary["can_complete"])
        recon = complete_reconciliation(recon, user=self.user)
        self.assertEqual(recon.status, BankReconciliation.Status.COMPLETED)
