"""تسوية إقرار القيمة المضافة تمرّ على post_treasury_transaction:
ضوابط الخزينة تسري عليها (حساب غير نشط، رصيد سالب يحتاج تأكيدًا،
بوابة الاعتماد، الرصيد تحت قفل الحساب)، وفرع حساب الخزينة يُفحص."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import NegativeTreasuryConfirmationRequired, get_account
from audit.models import AuditLog
from core.models import Branch, User
from permissions.services import assign_role, seed_default_roles
from tax.models import VatReturn
from tax.services import create_vat_return, settle_vat_return, submit_vat_return
from tax import tests as tax_tests
from treasury.models import TreasuryAccount, TreasuryTransaction


class VatSettleTreasuryControlTests(TestCase):
    def setUp(self):
        tax_tests.VatReturnTests.setUp(self)
        self.start = self.month_start
        self.end = self.month_end
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )

    _post_purchase = tax_tests.VatReturnTests._post_purchase

    def _submitted(self, adjustment="0"):
        """إقرار مقدَّم: ضريبة مدخلات 140 من فاتورة مرحّلة، وصافي
        = التسوية − 140."""
        self._post_purchase()
        vat = create_vat_return(self.company, self.start, self.end, user=self.user)
        if Decimal(adjustment) != 0:
            VatReturn.objects.filter(pk=vat.pk).update(
                adjustment=Decimal(adjustment),
                adjustment_reason="تسوية اختبار",
            )
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        return vat

    # -- المسار الأساسي ------------------------------------------------------
    def test_refund_goes_through_treasury_transaction(self):
        vat = self._submitted()
        self.assertEqual(vat.net_payable, Decimal("-140.00"))
        balance_before = TreasuryAccount.objects.get(pk=self.bank.pk).current_balance
        settle_vat_return(vat, treasury_account=self.bank, settlement_date=self.end, user=self.user)
        vat.refresh_from_db()
        txn = TreasuryTransaction.objects.get(company=self.company)
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.RECEIPT)
        self.assertEqual(txn.amount, Decimal("140.00"))
        self.assertEqual(txn.journal_entry_id, vat.settlement_entry_id)
        entry = JournalEntry.objects.get(pk=vat.settlement_entry_id)
        # الوسم النظامي محفوظ: تسوية الإقرار معفاة من حظر الترحيل داخل
        # فترة إقرار مقدَّم، ولا بد أن يبقى كذلك بعد تمريرها على الخزينة.
        self.assertEqual(entry.source_type, "vat_settlement")
        self.assertEqual(entry.source_id, str(vat.pk))
        self.assertEqual(entry.branch_id, self.branch.pk)
        balance_after = TreasuryAccount.objects.get(pk=self.bank.pk).current_balance
        self.assertEqual(balance_after - balance_before, Decimal("140.00"))

    def test_payment_posts_debit_2100_credit_bank(self):
        vat = self._submitted(adjustment="5000")
        self.assertEqual(vat.net_payable, Decimal("4860.00"))
        # أرصدة افتتاح الخزينة في هذا التهيئة لا تُرحَّل إلى الدليل، فرصيد
        # حساب 1000 الدفتري صفر — تأكيد الرصيد السالب مطلوب هنا، وهو
        # نفسه الضابط الجديد المطلوب (لا مرور صامت).
        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=self.end,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        txn = TreasuryTransaction.objects.get(company=self.company)
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.PAYMENT)
        entry = JournalEntry.objects.get(pk=vat.settlement_entry_id)
        by_code = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(by_code["2100"], (Decimal("4860.00"), Decimal("0.00")))
        self.assertEqual(by_code[self.cash.account.code], (Decimal("0.00"), Decimal("4860.00")))

    # -- ضوابط الخزينة -------------------------------------------------------
    def test_inactive_treasury_account_is_rejected(self):
        vat = self._submitted(adjustment="5000")
        self.bank.is_active = False
        self.bank.save(update_fields=["is_active"])
        with self.assertRaises(ValueError) as ctx:
            settle_vat_return(vat, treasury_account=self.bank, settlement_date=self.end, user=self.user)
        self.assertIn("غير نشط", str(ctx.exception))
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        self.assertFalse(TreasuryTransaction.objects.filter(company=self.company).exists())
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, Decimal("1000"))

    def test_payment_over_balance_needs_confirmation(self):
        vat = self._submitted(adjustment="5000")  # مستحق 4860 على رصيد 1000
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            settle_vat_return(vat, treasury_account=self.bank, settlement_date=self.end, user=self.user)
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        self.assertFalse(TreasuryTransaction.objects.filter(company=self.company).exists())
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, Decimal("1000"))

    def test_confirmed_negative_payment_settles(self):
        vat = self._submitted(adjustment="5000")
        settle_vat_return(
            vat,
            treasury_account=self.bank,
            settlement_date=self.end,
            user=self.user,
            confirm_negative_treasury=True,
        )
        vat.refresh_from_db()
        self.assertIsNotNone(vat.settlement_entry_id)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, Decimal("-3860.00"))
        self.assertTrue(
            AuditLog.objects.filter(
                company=self.company,
                action="confirm_negative_treasury",
                resource_type="treasury_transaction",
            ).exists()
        )

    def test_api_returns_409_then_settles_with_confirmation_header(self):
        vat = self._submitted(adjustment="5000")
        url = f"/api/tax/vat-returns/{vat.pk}/settle/"
        body = {"treasury_account": self.bank.pk, "settlement_date": str(self.end)}
        resp = self.client.post(url, body, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        resp = self.client.post(url, body, format="json", HTTP_X_CONFIRM_NEGATIVE_TREASURY="true")
        self.assertEqual(resp.status_code, 200, resp.content)
        vat.refresh_from_db()
        self.assertIsNotNone(vat.settlement_entry_id)

    # -- فرع حساب الخزينة ----------------------------------------------------
    def test_settle_rejects_treasury_account_of_another_branch(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other_bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=branch2,
            name="بنك الفرع الثاني",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        roles = seed_default_roles(self.company)
        accountant = User.objects.create_user(
            username="acc26b",
            password="Acc26b123",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(accountant, roles["accountant"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=accountant)
        vat = self._submitted()
        url = f"/api/tax/vat-returns/{vat.pk}/settle/"
        resp = client.post(
            url,
            {"treasury_account": other_bank.pk, "settlement_date": str(self.end)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))
        vat.refresh_from_db()
        self.assertIsNone(vat.settlement_entry_id)
        self.assertFalse(TreasuryTransaction.objects.filter(company=self.company).exists())
        # حساب فرعه نفسه يمر.
        resp = client.post(
            url,
            {"treasury_account": self.bank.pk, "settlement_date": str(self.end)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        vat.refresh_from_db()
        self.assertIsNotNone(vat.settlement_entry_id)
