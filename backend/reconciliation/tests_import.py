"""اختبارات استيراد كشف CSV + اقتراحات المطابقة + التوزيعات."""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from modules.tests import make_company
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

from .models import StatementLine
from .services import (
    complete_reconciliation,
    compute_summary,
    confirm_match_allocations,
    create_reconciliation,
    import_statement_csv,
    match_proposals,
    preview_statement_import,
)

MAPPING = {"date": "التاريخ", "description": "البيان", "amount": "المبلغ", "reference": "المرجع"}


# «النهاردة» مثبتة على آخر يوم في الشهر الحالي: إيصالات التست مؤرَّخة بأيام
# ٥/٢٨ من الشهر الجاري، وفي أول الشهر تكون مستقبلية فيرفضها حارس «لا مستند
# بتاريخ لم يأت بعد». التثبيت لا يغيّر أي رقم متوقع.
_TODAY = datetime.date.today()
_MONTH_END = datetime.date(_TODAY.year, _TODAY.month, calendar.monthrange(_TODAY.year, _TODAY.month)[1])


@override_settings(TEST_TODAY=_MONTH_END)
class StatementImportTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        today = datetime.date.today()
        self.year, self.month = today.year, today.month
        self.start = datetime.date(self.year, self.month, 1)
        self.end = datetime.date(self.year, self.month, calendar.monthrange(self.year, self.month)[1])
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _txn(self, kind, amount, day):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind=kind,
            amount=Decimal(str(amount)),
            transaction_date=datetime.date(self.year, self.month, day),
            description=f"{kind} {amount}",
            created_by=self.user,
        )

    def _recon(self, balance):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.year,
            month=self.month,
            statement_balance=Decimal(str(balance)),
            created_by=self.user,
        )

    def _csv(self, rows):
        lines = ["التاريخ,البيان,المبلغ,المرجع"]
        for day, desc, amount, ref in rows:
            lines.append(f"{self.year}-{self.month:02d}-{day:02d},{desc},{amount},{ref}")
        return "\n".join(lines)

    def test_preview_no_persistence_and_duplicate_detection(self):
        recon = self._recon("1500")
        csv_text = self._csv([(5, "إيداع", "500", "REF1"), (5, "إيداع", "500", "REF1")])
        preview = preview_statement_import(recon, csv_text, mapping=MAPPING)
        self.assertFalse(preview["persisted"])
        self.assertEqual(preview["total_rows"], 2)
        self.assertEqual(preview["duplicate_rows"], 1)  # الثاني مكرر داخل الملف
        self.assertEqual(StatementLine.objects.count(), 0)
        result = import_statement_csv(recon, csv_text, mapping=MAPPING, user=self.user)
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["skipped_duplicates"], 1)
        line = StatementLine.objects.get()
        self.assertEqual(line.reference, "REF1")
        self.assertEqual(line.source, "CSV")
        # إعادة الاستيراد: كلها مكررة مقابل المحفوظ.
        preview2 = preview_statement_import(recon, csv_text, mapping=MAPPING)
        self.assertEqual(preview2["duplicate_rows"], 2)
        result2 = import_statement_csv(recon, csv_text, mapping=MAPPING, user=self.user)
        self.assertEqual(result2["imported"], 0)

    def test_debit_credit_mapping_and_errors_block_import(self):
        recon = self._recon("1300")
        csv_text = (
            "date,desc,debit,credit,ref\n"
            f"{self.year}-{self.month:02d}-05,deposit,,500,R1\n"
            f"{self.year}-{self.month:02d}-06,fee,200,,R2\n"
        )
        mapping = {"date": "date", "description": "desc", "debit": "debit", "credit": "credit", "reference": "ref"}
        preview = preview_statement_import(recon, csv_text, mapping=mapping)
        self.assertEqual([r["amount"] for r in preview["rows"]], ["500.00", "-200.00"])
        bad = csv_text + "not-a-date,x,,10,R3\n"
        with self.assertRaisesMessage(ValueError, "صف خاطئ"):
            import_statement_csv(recon, bad, mapping=mapping, user=self.user)
        self.assertEqual(StatementLine.objects.count(), 0)

    def test_proposals_and_group_confirm_across_book_items(self):
        r1 = self._txn("RECEIPT", 300, 5)
        r2 = self._txn("RECEIPT", 200, 6)
        self._txn("PAYMENT", 100, 7)
        journals_before = JournalEntry.objects.count()
        # دفتري 1400؛ الكشف 1500 (إيداع مجمّع 500 ظهر، السحب معلّق).
        recon = self._recon("1500")
        import_statement_csv(
            recon,
            self._csv([(6, "إيداع مجمّع", "500", "BATCH1")]),
            mapping=MAPPING,
            user=self.user,
        )
        proposals = match_proposals(recon, window_days=10)
        self.assertFalse(proposals["persisted"])
        prop = proposals["proposals"][0]
        self.assertIsNotNone(prop["group_proposal"])
        self.assertEqual(
            {g["journal_entry"] for g in prop["group_proposal"]},
            {r1.journal_entry_id, r2.journal_entry_id},
        )
        line = StatementLine.objects.get()
        # تجاوز متبقي قيد مرفوض.
        with self.assertRaisesMessage(ValueError, "يتجاوز المتبقي"):
            confirm_match_allocations(
                recon=recon,
                line=line,
                allocations=[{"journal_entry": r1.journal_entry_id, "amount": "400"}],
                user=self.user,
            )
        confirm_match_allocations(
            recon=recon,
            line=line,
            allocations=[{"journal_entry": g["journal_entry"], "amount": g["amount"]} for g in prop["group_proposal"]],
            user=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["deposits_in_transit"], Decimal("0"))
        self.assertEqual(summary["outstanding_cheques"], Decimal("100"))
        self.assertEqual(summary["difference"], Decimal("0"))
        self.assertTrue(summary["can_complete"])
        complete_reconciliation(recon, user=self.user)
        # المطابقة والاستيراد لا يرحّلان قيودًا.
        self.assertEqual(JournalEntry.objects.count(), journals_before)

    def test_partial_allocation_carries_only_unmatched_portion(self):
        r1 = self._txn("RECEIPT", 500, 5)
        # دفتري 1500؛ الكشف 1300: ظهر 300 من الإيداع فقط.
        recon = self._recon("1300")
        import_statement_csv(recon, self._csv([(5, "إيداع جزئي", "300", "P1")]), mapping=MAPPING, user=self.user)
        line = StatementLine.objects.get()
        confirm_match_allocations(
            recon=recon,
            line=line,
            allocations=[{"journal_entry": r1.journal_entry_id, "amount": "300"}],
            user=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["deposits_in_transit"], Decimal("200"))
        self.assertEqual(summary["difference"], Decimal("0"))
        complete_reconciliation(recon, user=self.user)
        carried = recon.carried_items.get()
        self.assertEqual(carried.amount, Decimal("200"))

    def test_api_preview_import_proposals_confirm_and_mapping_profile(self):
        self._txn("RECEIPT", 500, 5)
        recon = self._recon("1500")
        base = f"/api/reconciliation/reconciliations/{recon.pk}"
        resp = self.client.post(
            "/api/reconciliation/reconciliations/import-mappings/",
            {"name": "بنك س", "treasury_account": self.bank.pk, "mapping": MAPPING},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        mapping_id = resp.data["id"]
        csv_text = self._csv([(5, "إيداع", "500", "REF9")])
        resp = self.client.post(
            f"{base}/import-preview/",
            {"csv_text": csv_text, "mapping_id": mapping_id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(StatementLine.objects.count(), 0)
        resp = self.client.post(
            f"{base}/import-csv/",
            {"csv_text": csv_text, "mapping_id": mapping_id},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["imported"], 1)
        resp = self.client.get(f"{base}/match-proposals/")
        self.assertEqual(resp.status_code, 200, resp.content)
        cand = resp.data["proposals"][0]["candidates"][0]
        self.assertTrue(cand["exact_amount"])
        line = StatementLine.objects.get()
        resp = self.client.post(
            f"{base}/confirm-match/",
            {
                "statement_line": line.pk,
                "allocations": [{"journal_entry": cand["journal_entry"], "amount": cand["proposed_amount"]}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["summary"]["difference"], "0.00")
