"""سداد الزكاة يمرّ على post_treasury_transaction: ضوابط الخزينة تسري
عليه (حساب موقوف مرفوض، رصيد غير كافٍ يطلب تأكيدًا، الرصيد تحت قفل
الحساب)، وفرع حساب الخزينة يُفحص. مبلغ الزكاة ونسبتها لا يمسّهما هذا."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import NegativeTreasuryConfirmationRequired, get_account
from core.models import Branch, User
from integrations.models import ZakatReturn
from integrations.services import approve_zakat, compute_zakat, pay_zakat
from integrations.tests import make_company
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction

PAY_URL = "/api/integrations/zakat-returns/{pk}/pay/"


class ZakatTreasuryControlTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفرع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        self.zakat = ZakatReturn.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            # فترة **منتهية**: اعتماد إقرار عن فترة لم تنته بعد صار مرفوضًا
            # (مراجعة 16 ديسمبر، بند 7) — التاريخ وحده تغيّر، والتأكيدات كما هي.
            period_end=datetime.date(2026, 11, 30),
            equity=Decimal("1000000"),
            long_term_liabilities=Decimal("200000"),
            provisions=Decimal("50000"),
            fixed_assets=Decimal("300000"),
            long_term_investments=Decimal("100000"),
            created_by=self.user,
        )
        compute_zakat(self.zakat)
        self.zakat.save()
        approve_zakat(self.zakat, user=self.approver)
        self.zakat.refresh_from_db()
        # الوعاء 850,000 × 2.5 × 334 يومًا ÷ (354 × 100) = 20,049.44
        # (قبل 18 ديسمبر كان 2.5% ثابتة على أي فترة = 21,250.00)
        self.assertEqual(self.zakat.amount, Decimal("20049.44"))

    def _paid_api(self, account, **extra):
        return self.client.post(
            PAY_URL.format(pk=self.zakat.pk), {"treasury_account": account.pk}, format="json", **extra
        )

    # -- المسار السليم -------------------------------------------------------
    def test_payment_goes_through_treasury_transaction(self):
        balance_before = TreasuryAccount.objects.get(pk=self.bank.pk).current_balance
        pay_zakat(self.zakat, self.bank, user=self.user, confirm_negative_treasury=True)
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
        txn = TreasuryTransaction.objects.get(company=self.company, kind=TreasuryTransaction.Kind.PAYMENT)
        self.assertEqual(txn.amount, Decimal("20049.44"))
        self.assertEqual(txn.journal_entry_id, self.zakat.payment_entry_id)
        entry = JournalEntry.objects.get(pk=self.zakat.payment_entry_id)
        # الوسم محفوظ: اختبار التزامن يعتمد عليه، وهو نفس مصدر السداد القديم.
        self.assertEqual(entry.source_type, "zakat_payment")
        self.assertEqual(entry.source_id, str(self.zakat.pk))
        self.assertEqual(entry.branch_id, self.branch.pk)
        by_code = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(by_code["2220"], (Decimal("20049.44"), Decimal("0.00")))
        self.assertEqual(by_code[self.bank.account.code], (Decimal("0.00"), Decimal("20049.44")))
        balance_after = TreasuryAccount.objects.get(pk=self.bank.pk).current_balance
        self.assertEqual(balance_before - balance_after, Decimal("20049.44"))

    # -- ضوابط الخزينة -------------------------------------------------------
    def test_inactive_account_is_rejected_by_api(self):
        self.bank.is_active = False
        self.bank.save(update_fields=["is_active"])
        resp = self._paid_api(self.bank)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("غير نشط", str(resp.data))
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.APPROVED)
        self.assertIsNone(self.zakat.payment_entry_id)
        self.assertFalse(TreasuryTransaction.objects.filter(company=self.company).exists())

    def test_payment_over_balance_needs_confirmation(self):
        TreasuryAccount.objects.filter(pk=self.bank.pk).update(current_balance=Decimal("1000"))
        with self.assertRaises(NegativeTreasuryConfirmationRequired):
            pay_zakat(self.zakat, TreasuryAccount.objects.get(pk=self.bank.pk), user=self.user)
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.APPROVED)
        self.assertIsNone(self.zakat.payment_entry_id)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, Decimal("1000"))
        self.assertFalse(TreasuryTransaction.objects.filter(company=self.company).exists())

    def test_api_returns_409_then_pays_with_confirmation_header(self):
        TreasuryAccount.objects.filter(pk=self.bank.pk).update(current_balance=Decimal("1000"))
        resp = self._paid_api(self.bank)
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self.zakat.refresh_from_db()
        self.assertIsNone(self.zakat.payment_entry_id)
        resp = self._paid_api(self.bank, HTTP_X_CONFIRM_NEGATIVE_TREASURY="true")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank.pk).current_balance, Decimal("-19049.44"))

    # -- فرع حساب الخزينة ----------------------------------------------------
    def test_other_branch_account_is_rejected(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        other = TreasuryAccount.objects.create(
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
            username="acc26c",
            password="Acc26c123",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(accountant, roles["accountant"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=accountant)
        resp = client.post(
            PAY_URL.format(pk=self.zakat.pk),
            {"treasury_account": other.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))
        self.zakat.refresh_from_db()
        self.assertIsNone(self.zakat.payment_entry_id)
        self.assertFalse(TreasuryTransaction.objects.filter(company=self.company).exists())
        # حساب فرعه نفسه يمر.
        resp = client.post(
            PAY_URL.format(pk=self.zakat.pk),
            {"treasury_account": self.bank.pk},
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
