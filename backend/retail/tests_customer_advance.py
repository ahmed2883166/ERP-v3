"""دفعات مقدمة من العملاء: التزام إيراد مقدم 2140 ثم اعتراف بالإيراد."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalLine
from accounting.models import JournalEntry
from accounting.services import get_account, reverse_journal, trial_balance
from audit.models import AuditLog
from partners.services import create_customer_with_opening
from retail.models import CustomerAdvance
from retail.services import (
    create_customer_advance,
    recognize_customer_advance,
    reverse_customer_advance,
    reverse_customer_advance_recognition,
)
from reports.services import partner_statement
from retail.tests import make_company
from treasury.models import TreasuryAccount


def gl_balance(company, code):
    """رصيد الحساب مدينًا موجبًا من سطور القيود الفعالة (الأصل+العكس)."""
    agg = JournalLine.objects.filter(entry__company=company, account__code=code).aggregate(
        d=Sum("debit"), c=Sum("credit")
    )
    return (agg["d"] or Decimal("0")) - (agg["c"] or Decimal("0"))


class CustomerAdvanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مقدم", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.cash.refresh_from_db()
        self.customer.refresh_from_db()

    def _advance(self, amount="5000"):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            advance_date=self.today,
            created_by=self.user,
        )

    def test_advance_posts_liability_not_revenue_or_receivable(self):
        advance = self._advance()
        self.assertEqual(advance.number, "ADV-00001")
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        # نقدية +5000، التزام إيراد مقدم دائن 5000، لا ذمم ولا إيراد.
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("5000"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-5000"))
        self.assertEqual(gl_balance(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("15000"))

    def test_partial_then_full_recognition(self):
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("2000"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.PARTIALLY_RECOGNIZED)
        self.assertEqual(advance.remaining_amount, Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-3000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-2000"))

        recognize_customer_advance(advance, amount=Decimal("3000"), created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.RECOGNIZED)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-5000"))

    def test_over_recognition_refused(self):
        advance = self._advance("1000")
        with self.assertRaises(ValueError):
            recognize_customer_advance(advance, amount=Decimal("1001"), created_by=self.user)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-1000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))

    def test_reverse_recognition_restores_liability(self):
        advance = self._advance()
        recognition = recognize_customer_advance(advance, amount=Decimal("2000"), created_by=self.user)
        reverse_customer_advance_recognition(recognition, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(advance.recognized_amount, Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-5000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))
        with self.assertRaises(ValueError):
            reverse_customer_advance_recognition(recognition, created_by=self.user)

    def test_reverse_advance_restores_cash_and_liability(self):
        advance = self._advance()
        reverse_customer_advance(advance, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.REVERSED)
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000"))
        with self.assertRaises(ValueError):
            reverse_customer_advance(advance, created_by=self.user)
        with self.assertRaises(ValueError):
            recognize_customer_advance(advance, amount=Decimal("100"), created_by=self.user)

    def test_reverse_advance_blocked_with_open_recognition(self):
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("1000"), created_by=self.user)
        with self.assertRaises(ValueError):
            reverse_customer_advance(advance, created_by=self.user)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-4000"))

    def test_direct_journal_reversal_syncs_recognition_and_advance(self):
        # سيناريو المراجعة: دفعة 100,000 واعتراف 40,000 ثم عكس قيد
        # الاعتراف من دفتر اليومية مباشرة لا من مساره المخصص.
        advance = self._advance("100000")
        recognition = recognize_customer_advance(advance, amount=Decimal("40000"), created_by=self.user)
        reversal = reverse_journal(recognition.journal_entry, created_by=self.user)
        advance.refresh_from_db()
        recognition.refresh_from_db()
        self.assertTrue(recognition.reversed)
        self.assertEqual(advance.recognized_amount, Decimal("0"))
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-100000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("0"))
        # المسار المخصص يرى الاعتراف معكوسًا، والدفعة نفسها قابلة للعكس.
        with self.assertRaises(ValueError):
            reverse_customer_advance_recognition(recognition, created_by=self.user)
        # عكس قيد العكس يعيد تطبيق الاعتراف متزامنًا.
        reverse_journal(reversal, created_by=self.user)
        advance.refresh_from_db()
        recognition.refresh_from_db()
        self.assertFalse(recognition.reversed)
        self.assertEqual(advance.recognized_amount, Decimal("40000"))
        self.assertEqual(advance.status, CustomerAdvance.Status.PARTIALLY_RECOGNIZED)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-60000"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-40000"))

    def test_dedicated_reverse_heals_legacy_unsynced_recognition(self):
        # حالة قديمة قبل المزامنة: القيد معكوس في الأستاذ والسجل ما
        # زال يحسب الاعتراف — المسار المخصص يصلح السجل بلا قيد جديد.
        advance = self._advance("100000")
        recognition = recognize_customer_advance(advance, amount=Decimal("40000"), created_by=self.user)
        reverse_journal(recognition.journal_entry, created_by=self.user)
        # محاكاة السجل غير المتزامن كما كان قبل الإصلاح.
        recognition.refresh_from_db()
        recognition.reversed = False
        recognition.save(update_fields=["reversed"])
        advance.refresh_from_db()
        advance.recognized_amount = Decimal("40000")
        advance.status = CustomerAdvance.Status.PARTIALLY_RECOGNIZED
        advance.save(update_fields=["recognized_amount", "status"])
        entries_before = JournalEntry.objects.filter(company=self.company).count()
        reverse_customer_advance_recognition(recognition, created_by=self.user)
        advance.refresh_from_db()
        recognition.refresh_from_db()
        self.assertTrue(recognition.reversed)
        self.assertEqual(advance.recognized_amount, Decimal("0"))
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)
        reverse_customer_advance(advance, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.REVERSED)

    def test_customer_statement_shows_advance_recognition_remaining_reconciles_2140(self):
        advance = self._advance("100000")
        recognition = recognize_customer_advance(advance, amount=Decimal("40000"), created_by=self.user)
        stmt = partner_statement(
            self.company, "customer", self.customer, self.today - datetime.timedelta(days=1), self.today
        )
        self.assertEqual(
            [(line["doc_type"], line["amount"], line["balance"]) for line in stmt["advance_lines"]],
            [
                ("دفعة مقدمة من العميل", "100000.00", "100000.00"),
                ("اعتراف بإيراد دفعة مقدمة", "-40000.00", "60000.00"),
            ],
        )
        self.assertEqual(stmt["advance_closing_balance"], "60000.00")
        # المتبقي في الكشف = نصيب العميل من التزام 2140 (دائن).
        self.assertEqual(Decimal(stmt["advance_closing_balance"]), -gl_balance(self.company, "2140"))
        # الذمة 1100 لا تتأثر بالمقدم.
        self.assertEqual(stmt["closing_balance"], "0.00")
        # عكس قيد الاعتراف من اليومية يعيد المتبقي كاملًا في الكشف.
        reverse_journal(recognition.journal_entry, created_by=self.user)
        stmt = partner_statement(
            self.company, "customer", self.customer, self.today - datetime.timedelta(days=1), self.today
        )
        self.assertEqual(stmt["advance_closing_balance"], "100000.00")
        self.assertEqual(Decimal(stmt["advance_closing_balance"]), -gl_balance(self.company, "2140"))

    def test_historical_statement_and_branch_2140(self):
        # أكتوبر دفعة 5,000، نوفمبر اعتراف 2,000، ديسمبر عكس الاعتراف:
        # كشف 30 نوفمبر يبقى 3,000 وكشف ديسمبر يفتح 3,000 ويغلق 5,000.
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal("5000"),
            advance_date=datetime.date(2026, 10, 15),
            created_by=self.user,
        )
        recognition = recognize_customer_advance(
            advance,
            amount=Decimal("2000"),
            recognition_date=datetime.date(2026, 11, 15),
            created_by=self.user,
        )
        reverse_journal(recognition.journal_entry, created_by=self.user, entry_date=datetime.date(2026, 12, 15))
        dec = partner_statement(
            self.company,
            "customer",
            self.customer,
            datetime.date(2026, 11, 1),
            datetime.date(2026, 11, 30),
            branch=self.branch,
        )
        self.assertEqual(dec["advance_opening_balance"], "5000.00")
        self.assertEqual(dec["advance_closing_balance"], "3000.00")
        jan = partner_statement(
            self.company,
            "customer",
            self.customer,
            datetime.date(2026, 12, 1),
            datetime.date(2026, 12, 31),
            branch=self.branch,
        )
        self.assertEqual(jan["advance_opening_balance"], "3000.00")
        self.assertEqual(
            [(line["doc_type"], line["amount"]) for line in jan["advance_lines"]],
            [("عكس اعتراف بإيراد دفعة مقدمة", "2000.00")],
        )
        self.assertEqual(jan["advance_closing_balance"], "5000.00")
        # توزيع الفرع: ميزان فرع الدفعة 2140 دائن بالمتبقي لا مدين.
        rows = {
            r["code"]: r
            for r in trial_balance(
                self.company, datetime.date(2026, 11, 1), datetime.date(2026, 11, 30), branch=self.branch
            )["rows"]
        }
        self.assertEqual(rows["2140"]["closing_credit"], Decimal("3000"))
        self.assertEqual(rows["2140"]["closing_debit"], Decimal("0"))

    def test_general_treasury_receipt_attributed_to_advance_branch(self):
        # خزينة عامة بلا فرع + دفعة فرع A: قيد القبض والاعتراف كلاهما
        # لفرع A، فميزان الفرع 2140 دائن 6,000 لا مدين 4,000.
        general = TreasuryAccount.objects.create(
            company=self.company,
            branch=None,
            name="خزينة عامة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=general,
            amount=Decimal("10000"),
            advance_date=self.today,
            created_by=self.user,
        )
        self.assertEqual(advance.treasury_transaction.journal_entry.branch_id, self.branch.pk)
        recognition = recognize_customer_advance(advance, amount=Decimal("4000"), created_by=self.user)
        self.assertEqual(recognition.journal_entry.branch_id, self.branch.pk)
        rows = {r["code"]: r for r in trial_balance(self.company, branch=self.branch)["rows"]}
        self.assertEqual(rows["2140"]["closing_credit"], Decimal("6000"))
        self.assertEqual(rows["2140"]["closing_debit"], Decimal("0"))
        stmt = partner_statement(
            self.company,
            "customer",
            self.customer,
            self.today - datetime.timedelta(days=1),
            self.today,
            branch=self.branch,
        )
        self.assertEqual(stmt["advance_closing_balance"], "6000.00")
        # تدقيق حركات الدفعة: إنشاء واعتراف.
        actions = list(
            AuditLog.objects.filter(company=self.company, resource_type="customer_advance", object_id=advance.pk)
            .order_by("id")
            .values_list("action", flat=True)
        )
        self.assertEqual(actions, ["create", "recognize"])
        reverse_customer_advance_recognition(recognition, created_by=self.user)
        actions = list(
            AuditLog.objects.filter(company=self.company, resource_type="customer_advance", object_id=advance.pk)
            .order_by("id")
            .values_list("action", flat=True)
        )
        self.assertEqual(actions, ["create", "recognize", "reverse_recognition"])

    def test_direct_receipt_journal_reversal_syncs_advance_status(self):
        advance = self._advance()
        recognize_customer_advance(advance, amount=Decimal("1000"), created_by=self.user)
        # اعتراف قائم: عكس قيد القبض من اليومية ممنوع.
        with self.assertRaises(ValueError):
            reverse_journal(advance.treasury_transaction.journal_entry, created_by=self.user)
        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.PARTIALLY_RECOGNIZED)
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-4000"))

        advance2 = self._advance("3000")
        reversal = reverse_journal(advance2.treasury_transaction.journal_entry, created_by=self.user)
        advance2.refresh_from_db()
        self.assertEqual(advance2.status, CustomerAdvance.Status.REVERSED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("15000"))
        # عكس العكس يعيد الدفعة مفتوحة ونقديتها.
        reverse_journal(reversal, created_by=self.user)
        advance2.refresh_from_db()
        self.assertEqual(advance2.status, CustomerAdvance.Status.OPEN)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("18000"))

    def test_api_create_recognize_reverse(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/retail/customer-advances/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "treasury_account": self.cash.pk,
                "amount": "3000",
                "advance_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        advance_id = resp.data["id"]
        self.assertEqual(resp.data["remaining_amount"], "3000.00")

        resp = client.post(
            f"/api/retail/customer-advances/{advance_id}/recognize/",
            {"amount": "1200"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "PARTIALLY_RECOGNIZED")
        self.assertEqual(gl_balance(self.company, "2140"), Decimal("-1800"))
        self.assertEqual(gl_balance(self.company, "4000"), Decimal("-1200"))

        resp = client.post(f"/api/retail/customer-advances/{advance_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
