"""مستند سداد تأمينات الموظفين للجهة (٢٢١٠) — ٢٢ ديسمبر ٢٠٢٦.

قبل المستند: الالتزام يتكوّن على ٢٢١٠ من سطور المرتبات ولا مستند يقفله،
فيُقفل بقيد يدوي. المستند يجمع حصتي الشهر من دورات المرتبات المرحّلة
ويسدّد من خزينة/بنك: مدين ٢٢١٠ / دائن الخزينة، ويعكس عند الإلغاء.

ويُثبت هنا أن المستند **مستهلك** للرصيد لا حارس عليه: المسارات الأخرى
التي ترحّل على ٢٢١٠ تبقى تعمل كما هي.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum

from accounting.models import JournalLine
from accounting.services import get_account
from hr.insurance_settlement import (
    cancel_insurance_settlement,
    cancel_insurance_settlement_payment,
    create_insurance_settlement,
    ensure_default_authority,
    insurance_settlement_dues,
    month_insurance_totals,
    pay_insurance_settlement,
    preview_insurance_settlement,
)
from hr.models import InsuranceAuthority, InsuranceSettlement
from hr.services import payroll_entity_dues, reverse_liability_settlement, settle_entity_liability
from hr.tests import JAN_2027, HrTestBase, make_company
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

PERIOD = "2027-01"


class InsuranceSettlementTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund("200000")
        self.employee = self._employee(basic="10000", insurance_wage="10000")
        self.cycle = self._run_cycle_to(self._cycle(), "posted")
        self.authority = ensure_default_authority(self.company)

    # ------------------------------------------------------------------ أدوات
    def _totals(self):
        return month_insurance_totals(self.company, *JAN_2027)

    def _create(self, **kwargs):
        return create_insurance_settlement(
            self.company, period_key=PERIOD, authority=self.authority, user=self.user, **kwargs
        )

    def _insurance_due(self):
        return Decimal(payroll_entity_dues(self.company)["insurance"]["due"])

    def _entry_sums(self, entry):
        totals = JournalLine.objects.filter(entry=entry).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return totals["debit"] or Decimal("0"), totals["credit"] or Decimal("0")

    # ------------------------------------------------------- لقطة الشهر
    def test_month_totals_come_from_posted_cycle(self):
        totals = self._totals()
        self.assertGreater(totals["total_amount"], Decimal("0"))
        self.assertGreater(totals["total_employee"], Decimal("0"))
        self.assertGreater(totals["total_employer"], Decimal("0"))
        # الحصتان = الإجمالي بالضبط، والإجمالي = رصيد ٢٢١٠ القائم من الدورة.
        self.assertEqual(totals["total_employee"] + totals["total_employer"], totals["total_amount"])
        self.assertEqual(totals["total_amount"], self._insurance_due())
        self.assertEqual(totals["cycles"], [self.cycle.pk])

    def test_document_snapshots_totals_and_starts_draft(self):
        document = self._create()
        self.assertEqual(document.status, InsuranceSettlement.Status.DRAFT)
        self.assertEqual(document.total_amount, self._totals()["total_amount"])
        self.assertEqual(document.amount_paid, Decimal("0"))
        self.assertEqual(document.remaining_amount, document.total_amount)
        # المستند لا يحرّك ٢٢١٠ بنفسه — الحركة عند السداد وحده.
        self.assertEqual(self._insurance_due(), document.total_amount)

    def test_month_without_posted_payroll_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "لا مستحق تأمينات"):
            create_insurance_settlement(self.company, period_key="2027-02", authority=self.authority, user=self.user)

    def test_duplicate_document_for_same_authority_and_month_refused(self):
        self._create()
        with self.assertRaisesMessage(ValidationError, "بالفعل"):
            self._create()
        self.assertEqual(InsuranceSettlement.objects.filter(company=self.company).count(), 1)

    def test_preview_shows_month_and_existing_document(self):
        document = self._create()
        preview = preview_insurance_settlement(self.company, PERIOD)
        self.assertTrue(preview["has_document"])
        self.assertEqual(preview["document_status"], InsuranceSettlement.Status.DRAFT)
        self.assertEqual(Decimal(preview["document_remaining"]), document.remaining_amount)
        self.assertEqual(preview["authority_name"], self.authority.name)

    # ------------------------------------------------------- السداد
    def test_full_payment_closes_2210_and_moves_treasury(self):
        document = self._create()
        total = document.total_amount
        pay_insurance_settlement(
            document,
            amount=total,
            treasury_account=self.cash,
            payment_date=datetime.date(2027, 2, 5),
            user=self.user,
        )
        document.refresh_from_db()
        self.assertEqual(document.status, InsuranceSettlement.Status.PAID)
        self.assertEqual(document.amount_paid, total)
        self.assertEqual(document.remaining_amount, Decimal("0"))
        self.assertEqual(self._insurance_due(), Decimal("0"))

        payment = document.payments.get()
        txn = payment.treasury_transaction
        self.assertEqual(txn.kind, TreasuryTransaction.Kind.PAYMENT)
        self.assertEqual(txn.amount, total)
        self.assertEqual(txn.treasury_account, self.cash)
        # مدين ٢٢١٠ / دائن الخزينة، والقيود متوازنة.
        debit, credit = self._entry_sums(txn.journal_entry)
        self.assertEqual(debit, credit)
        self.assertEqual(
            JournalLine.objects.get(entry=txn.journal_entry, account=get_account(self.company, "2210")).debit,
            total,
        )
        self.assertEqual(
            JournalLine.objects.get(entry=txn.journal_entry, account=self.cash.account).credit,
            total,
        )
        # المستند يشير إلى القيد والحركة، فيُقرأ من السجل بلا بحث.
        self.assertEqual(document.journal_entry_id, txn.journal_entry_id)
        self.assertEqual(document.treasury_transaction_id, txn.pk)

    def test_partial_payment_leaves_remaining_and_status_partial(self):
        document = self._create()
        half = (document.total_amount / 2).quantize(Decimal("0.01"))
        pay_insurance_settlement(
            document,
            amount=half,
            treasury_account=self.cash,
            payment_date=datetime.date(2027, 2, 5),
            user=self.user,
        )
        document.refresh_from_db()
        self.assertEqual(document.status, InsuranceSettlement.Status.PARTIAL)
        self.assertEqual(document.amount_paid, half)
        self.assertEqual(document.remaining_amount, document.total_amount - half)
        self.assertEqual(self._insurance_due(), document.total_amount - half)

        # الباقي يُسدَّد على المستند نفسه.
        pay_insurance_settlement(
            document,
            amount=document.remaining_amount,
            treasury_account=self.cash,
            payment_date=datetime.date(2027, 2, 6),
            user=self.user,
        )
        document.refresh_from_db()
        self.assertEqual(document.status, InsuranceSettlement.Status.PAID)
        self.assertEqual(self._insurance_due(), Decimal("0"))
        self.assertEqual(document.payments.count(), 2)

    def test_payment_over_remaining_refused(self):
        document = self._create()
        with self.assertRaisesMessage(ValidationError, "يتجاوز المتبقي"):
            pay_insurance_settlement(
                document,
                amount=document.total_amount + Decimal("1"),
                treasury_account=self.cash,
                payment_date=datetime.date(2027, 2, 5),
                user=self.user,
            )
        self.assertEqual(document.payments.count(), 0)

    def test_payment_requires_treasury_account_of_same_company(self):
        document = self._create()
        other_company, _, _, _ = make_company(username="other-admin")
        foreign = TreasuryAccount.objects.create(
            company=other_company,
            name="صندوق شركة أخرى",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(other_company, "1000"),
        )
        with self.assertRaisesMessage(ValidationError, "لا ينتمي إلى الشركة"):
            pay_insurance_settlement(
                document,
                amount=Decimal("100"),
                treasury_account=foreign,
                payment_date=datetime.date(2027, 2, 5),
                user=self.user,
            )

    def test_future_payment_date_refused(self):
        document = self._create()
        from core.clock import today as clock_today

        with self.assertRaisesMessage(ValidationError, "مستقبلي"):
            pay_insurance_settlement(
                document,
                amount=Decimal("100"),
                treasury_account=self.cash,
                payment_date=clock_today() + datetime.timedelta(days=5),
                user=self.user,
            )

    # ------------------------------------------------------- الإلغاء
    def test_cancel_document_reverses_and_marks_not_deletes(self):
        document = self._create()
        pay_insurance_settlement(
            document,
            amount=document.total_amount,
            treasury_account=self.cash,
            payment_date=datetime.date(2027, 2, 5),
            user=self.user,
        )
        self.assertEqual(self._insurance_due(), Decimal("0"))
        document = cancel_insurance_settlement(document, reason="سداد بالخطأ", user=self.user)
        self.assertEqual(document.status, InsuranceSettlement.Status.CANCELLED)
        self.assertEqual(document.cancel_reason, "سداد بالخطأ")
        self.assertIsNotNone(document.cancelled_at)
        # الصف باقٍ (لا حذف) والالتزام رجع كاملًا على ٢٢١٠.
        self.assertTrue(InsuranceSettlement.objects.filter(pk=document.pk).exists())
        self.assertEqual(self._insurance_due(), document.total_amount)
        payment = document.payments.get()
        self.assertIsNotNone(payment.cancelled_at)
        self.assertIsNotNone(payment.reversal_transaction)

    def test_cancel_needs_reason(self):
        document = self._create()
        with self.assertRaisesMessage(ValidationError, "سببًا"):
            cancel_insurance_settlement(document, reason="  ", user=self.user)

    def test_cancel_single_payment_returns_its_amount(self):
        document = self._create()
        half = (document.total_amount / 2).quantize(Decimal("0.01"))
        pay_insurance_settlement(
            document,
            amount=half,
            treasury_account=self.cash,
            payment_date=datetime.date(2027, 2, 5),
            user=self.user,
        )
        payment = document.payments.get()
        cancel_insurance_settlement_payment(payment, reason="مبلغ خاطئ", user=self.user)
        document.refresh_from_db()
        self.assertEqual(document.status, InsuranceSettlement.Status.DRAFT)
        self.assertEqual(document.amount_paid, Decimal("0"))
        self.assertEqual(self._insurance_due(), document.total_amount)

    # ---------------------------------------- المسارات الأخرى على ٢٢١٠ لم تُمسّ
    def test_other_2210_paths_still_work(self):
        """المستند لا يضع حارسًا على ٢٢١٠: خمسة مسارات تبقى كما كانت."""
        document = self._create()
        account = get_account(self.company, "2210")
        # (٢) سداد مستحق الجهة من شاشة التسويات القديمة — تأمينات بلا مستند شهر.
        legacy = settle_entity_liability(
            company=self.company,
            treasury_account=self.cash,
            liability="insurance",
            amount=Decimal("100"),
            settlement_date=datetime.date(2027, 2, 5),
            created_by=self.user,
        )
        # (٣) عكس تسوية الجهة.
        reverse_liability_settlement(legacy.pk, actor=self.user)
        # (٥) حركة خزينة يدوية حسابها المقابل ٢٢١٠ (بلا إشارة نية).
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("50"),
            transaction_date=datetime.date(2027, 2, 6),
            description="سداد تأمينات يدوي",
            counterpart_account=account,
            created_by=self.user,
        )
        # الرصيد تحرّك فعلًا بهذه الحركة اليدوية، ولم تُرفض.
        self.assertEqual(self._insurance_due(), document.total_amount - Decimal("50"))

    def test_dues_report_separates_documented_and_undocumented(self):
        document = self._create()
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("70"),
            transaction_date=datetime.date(2027, 2, 5),
            description="سداد يدوي بلا مستند",
            counterpart_account=get_account(self.company, "2210"),
            created_by=self.user,
        )
        dues = insurance_settlement_dues(self.company)
        self.assertEqual(Decimal(dues["documented_due"]), document.remaining_amount)
        self.assertEqual(Decimal(dues["ledger_due"]), document.total_amount - Decimal("70"))
        self.assertEqual(Decimal(dues["undocumented_due"]), Decimal("-70"))
        self.assertEqual(dues["by_authority"][0]["authority_name"], self.authority.name)


class InsuranceSettlementApiTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund("200000")
        self._employee(basic="10000", insurance_wage="10000")
        self.cycle = self._run_cycle_to(self._cycle(), "posted")
        self.authority = ensure_default_authority(self.company)

    def test_create_pay_and_cancel_via_api(self):
        resp = self.client.post(
            "/api/hr/insurance-settlements/",
            {"period_key": PERIOD, "authority": self.authority.pk, "notes": "يناير"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        document_id = resp.data["id"]
        total = Decimal(resp.data["total_amount"])
        self.assertEqual(Decimal(resp.data["total_employee"]) + Decimal(resp.data["total_employer"]), total)

        resp = self.client.post(
            f"/api/hr/insurance-settlements/{document_id}/pay/",
            {
                "amount": str(total),
                "treasury_account": self.cash.pk,
                "payment_date": "2027-02-05",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], InsuranceSettlement.Status.PAID)
        self.assertEqual(Decimal(resp.data["remaining_amount"]), Decimal("0"))

        resp = self.client.post(
            f"/api/hr/insurance-settlements/{document_id}/cancel/",
            {"reason": "سداد بالخطأ"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], InsuranceSettlement.Status.CANCELLED)

    def test_preview_and_dues_endpoints(self):
        resp = self.client.get(f"/api/hr/insurance-settlements/preview/?period_key={PERIOD}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertGreater(Decimal(resp.data["total_amount"]), Decimal("0"))
        resp = self.client.get("/api/hr/insurance-settlements/dues/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["account_code"], "2210")

    def test_document_cannot_be_deleted_or_edited(self):
        resp = self.client.post(
            "/api/hr/insurance-settlements/", {"period_key": PERIOD, "authority": self.authority.pk}, format="json"
        )
        document_id = resp.data["id"]
        self.assertEqual(self.client.delete(f"/api/hr/insurance-settlements/{document_id}/").status_code, 400)
        self.assertEqual(
            self.client.patch(
                f"/api/hr/insurance-settlements/{document_id}/", {"notes": "تعديل"}, format="json"
            ).status_code,
            400,
        )

    def test_authority_crud(self):
        resp = self.client.post(
            "/api/hr/insurance-authorities/",
            {"name": "مصلحة التأمينات — فرع طنطا", "is_default": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(resp.data["is_default"])
        # الافتراضية واحدة: تعليم جهة جديدة يرفع العلم عن القديمة.
        self.assertFalse(InsuranceAuthority.objects.get(pk=self.authority.pk).is_default)
