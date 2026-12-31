"""شيك واحد على فاتورة واحدة — الرحلة الكاملة من الاستلام حتى التسوية (طلب المالك، ٣١ ديسمبر).

السيناريو المطلوب: شيك وارد (مؤجل، أو مودع للتحصيل) موزَّع بالكامل على فاتورة
واحدة، يُحصَّل جزءه ثم باقيه، ثم يُعكس أحد التحصيلين، وتُقرأ بعد كل خطوة
الأرصدة: ١١٠٠ ذمم العملاء، ١١٢٠ أوراق القبض، ١١٣٠ شيكات برسم التحصيل،
والبنك ١٠١٠، وأعمار الذمم — كل رقم في مكانه في كل خطوة.

القاعدة المحاسبية التي يثبتها الملف:
- الاستلام (المؤجل): مدين ١١٢٠ / دائن ١١٠٠ — ذمة العميل سُدّدت بورقة قبض.
- الإيداع للتحصيل: مدين ١١٣٠ / دائن ١١٢٠ (أو ١١٠٠ للشيك العادي) — بلا بنك.
- التحصيل: مدين البنك / دائن ١١٣٠ — الجزء المحصَّل وحده، والباقي على الورقة.
- العكس: يردّ آخر تحصيل سارٍ وحده، والتحصيلات السابقة تبقى صحيحة.

والثابت الذي يُفحص في كل خطوة (وظيفة `_assert_step` نفسها):
- مجموع ما هو مفتوح على الفاتورة (`invoice_remaining_for_allocation`) =
  ما يقوله الدفتر أنه مستحق عليها (`_customer_invoice_carrying_remaining`) =
  رصيد ١١٠٠ = إجمالي الأعمار = مستحق العميل.
- وقيمة الفاتورة لا تغيب بين خطوة وأخرى:
  ١١٠٠ + ١١٢٠ + ١١٣٠ + ١٠١٠ = ١٠٠٠ دائمًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque, ChequeAllocation, ChequeClearance
from cheques.services import clear_cheque, create_cheque, deposit_cheque, reverse_cheque_clearance
from partners.services import create_customer_with_opening
from reports.services import ar_aging
from retail.costing import receive_stock
from retail.models import CustomerReceipt, Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    _customer_invoice_carrying_remaining,
    customer_outstanding,
    invoice_remaining_for_allocation,
    post_sales_invoice,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction


class ChequeCollectionEndToEndBase(TestCase):
    """فاتورة آجلة واحدة بمبلغ ١٠٠٠ على ١١٠٠، وعميل بلا رصيد افتتاحي."""

    INVOICE_TOTAL = Decimal("1000.00")

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        # الشيك الوارد المؤجل يحتاج مفتاح الشركة وربط «أوراق القبض» (1120) —
        # make_company تضبط الربط، والمفتاح هنا صريح فلا يعتمد على افتراضي.
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل شيك الرحلة", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف شيك الرحلة",
            sku="E2E-CHEQUE-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك شيك الرحلة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="e2e-cheque",
        )
        # فاتورة عمرها ٤٠ يومًا: تقع في شريحة ٣١–٦٠ من الأعمار.
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="INV-E2E-CHEQUE",
            invoice_date=cls.today - datetime.timedelta(days=40),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("10"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(cls.invoice, created_by=cls.user)

    # -- أدوات القياس ---------------------------------------------------------

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _lines_by_account(self, entry):
        """{كود الحساب: (مدين, دائن)} لقيد واحد."""
        totals = {}
        for line in entry.lines.select_related("account"):
            debit, credit = totals.get(line.account.code, (Decimal("0"), Decimal("0")))
            totals[line.account.code] = (debit + line.debit, credit + line.credit)
        return totals

    def _invoice_outstanding(self):
        """المتبقي على الفاتورة من جهة التخصيص (ما لم يُسدَّد بعد)."""
        return invoice_remaining_for_allocation(self.company, self.invoice).quantize(Decimal("0.01"))

    def _ledger_invoice_remaining(self):
        """المتبقي على الفاتورة من جهة الدفتر — نفس مساعد الأعمار."""
        rows = _customer_invoice_carrying_remaining(self.company, self.customer)
        _owed, remaining, _original = rows.get(self.invoice.pk, (Decimal("0"), Decimal("0"), Decimal("0")))
        return Decimal(remaining).quantize(Decimal("0.01"))

    def _assert_step(self, label, *, receivable, notes, under_collection, bank):
        """كل الأرصدة والمتبقي والأعمار بعد خطوة — لا رقم واحد بمعزل عن الآخر."""
        self.assertEqual(self._gl("1100"), Decimal(receivable), f"{label} — 1100 ذمم العملاء")
        self.assertEqual(self._gl("1120"), Decimal(notes), f"{label} — 1120 أوراق قبض")
        self.assertEqual(self._gl("1130"), Decimal(under_collection), f"{label} — 1130 شيكات برسم التحصيل")
        self.assertEqual(self._gl("1010"), Decimal(bank), f"{label} — 1010 البنك")
        # قيمة الفاتورة في أحد الحسابات الأربعة دائمًا، لا تختفي ولا تتضاعف.
        self.assertEqual(
            sum(Decimal(value) for value in (receivable, notes, under_collection, bank)),
            self.INVOICE_TOTAL,
            f"{label} — مجموع الحسابات الأربعة",
        )
        # الثابت المطلوب: متبقي الفاتورة (تخصيصًا) = متبقيها في الدفتر.
        outstanding = self._invoice_outstanding()
        ledger = self._ledger_invoice_remaining()
        self.assertEqual(outstanding, ledger, f"{label} — متبقي الفاتورة في التخصيص مقابل الدفتر")
        self.assertEqual(outstanding, Decimal(receivable), f"{label} — متبقي الفاتورة مقابل 1100")
        # الأعمار والكشف والمستحق على نفس الرقم.
        aging = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["total"]), Decimal(receivable), f"{label} — إجمالي الأعمار")
        self.assertEqual(Decimal(aging["net_total"]), Decimal(receivable), f"{label} — صافي الأعمار")
        self.assertEqual(Decimal(aging["buckets"]["31_60"]), Decimal(receivable), f"{label} — شريحة ٣١–٦٠")
        self.assertEqual(Decimal(aging["overdue"]), Decimal(receivable), f"{label} — المتأخر")
        self.assertEqual(
            customer_outstanding(self.company, self.customer).quantize(Decimal("0.01")),
            Decimal(receivable),
            f"{label} — مستحق العميل",
        )


class PostDatedChequeCollectionEndToEndTests(ChequeCollectionEndToEndBase):
    """الشيك المؤجل: ١١٢٠ يظهر عند الاستلام ويخرج عند الإيداع، ثم ١١٣٠ حتى التحصيل."""

    def test_receipt_partial_collection_remainder_reversal_and_settlement(self):
        # ٠) الفاتورة مفتوحة على ذمة العميل قبل أي شيك.
        self._assert_step("قبل الشيك", receivable="1000", notes="0", under_collection="0", bank="0")

        # ١) استلام شيك مؤجل موزَّع بالكامل على الفاتورة: لا قيد تحصيل،
        #    وقيد استلام واحد مدين ١١٢٠ / دائن ١١٠٠.
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="E2E-PD-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=5),
            due_date=self.today + datetime.timedelta(days=15),
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": self.invoice.pk, "amount": "1000"}],
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)
        self.assertIsNone(cheque.under_collection_entry_id)
        receipt_entry = cheque.post_dated_receipt_entry
        self.assertIsNotNone(receipt_entry)
        self.assertEqual(receipt_entry.status, JournalEntry.Status.POSTED)
        receipt_lines = self._lines_by_account(receipt_entry)
        self.assertEqual(receipt_lines["1120"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(receipt_lines["1100"], (Decimal("0.00"), Decimal("1000.00")))
        self.assertNotIn("1010", receipt_lines)
        self.assertEqual(
            [(row.invoice_id, row.amount) for row in ChequeAllocation.objects.filter(cheque=cheque).order_by("id")],
            [(self.invoice.pk, Decimal("1000.00"))],
        )
        self._assert_step("بعد الاستلام", receivable="0", notes="1000", under_collection="0", bank="0")

        # ٢) الإيداع للتحصيل: نقل من أوراق القبض إلى شيكات برسم التحصيل،
        #    وبلا أي حركة بنكية.
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)
        self.assertEqual(cheque.deposit_date, self.today)
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), 0)
        deposit_lines = self._lines_by_account(cheque.under_collection_entry)
        self.assertEqual(deposit_lines["1130"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(deposit_lines["1120"], (Decimal("0.00"), Decimal("1000.00")))
        self.assertNotIn("1010", deposit_lines)
        self._assert_step("بعد الإيداع", receivable="0", notes="0", under_collection="1000", bank="0")

        # ٣) تحصيل جزئي ٤٠٠: مدين البنك / دائن ١١٣٠ بالجزء وحده.
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=self.today,
            amount=Decimal("400"),
            confirm_early_collection=True,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("400"))
        self.assertEqual(cheque.remaining_amount, Decimal("600"))
        # الشيك المودع لا يولّد إيصال عميل وهميًا على البنك.
        self.assertIsNone(cheque.clearance_receipt_id)
        self.assertFalse(CustomerReceipt.objects.filter(company=self.company).exists())
        first_clearance_entry = cheque.journal_entry
        first_lines = self._lines_by_account(first_clearance_entry)
        self.assertEqual(first_lines["1010"], (Decimal("400.00"), Decimal("0.00")))
        self.assertEqual(first_lines["1130"], (Decimal("0.00"), Decimal("400.00")))
        self.assertEqual(ChequeClearance.objects.filter(cheque=cheque).count(), 1)
        self._assert_step("بعد التحصيل الجزئي ٤٠٠", receivable="0", notes="0", under_collection="600", bank="400")

        # ٤) تحصيل الباقي ٦٠٠: الشيك يُقفل والـ١١٣٠ يرجع صفرًا.
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=self.today,
            amount=Decimal("600"),
            confirm_early_collection=True,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.collected_amount, Decimal("1000"))
        self.assertEqual(cheque.remaining_amount, Decimal("0"))
        second_clearance_entry = cheque.journal_entry
        second_lines = self._lines_by_account(second_clearance_entry)
        self.assertEqual(second_lines["1010"], (Decimal("600.00"), Decimal("0.00")))
        self.assertEqual(second_lines["1130"], (Decimal("0.00"), Decimal("600.00")))
        self.assertEqual(ChequeClearance.objects.filter(cheque=cheque).count(), 2)
        self._assert_step("بعد تحصيل الباقي", receivable="0", notes="0", under_collection="0", bank="1000")

        # ٥) عكس تحصيل الباقي وحده: ٦٠٠ ترجع على ١١٣٠، والـ٤٠٠ الأولى تبقى.
        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح تحصيل الباقي", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("400"))
        self.assertEqual(cheque.remaining_amount, Decimal("600"))
        self.assertEqual(cheque.cleared_date, self.today)
        self.assertEqual(cheque.journal_entry_id, first_clearance_entry.pk)
        second_clearance_entry.refresh_from_db()
        self.assertEqual(second_clearance_entry.status, JournalEntry.Status.REVERSED)
        self.assertIsNotNone(cheque.reversal_entry_id)
        self._assert_step("بعد عكس تحصيل الباقي", receivable="0", notes="0", under_collection="600", bank="400")

        # ٦) إعادة تحصيل الباقي بعد التصحيح: النهاية ١٠٠٠ في البنك وصفر في الـ١١٣٠.
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=self.today,
            amount=Decimal("600"),
            confirm_early_collection=True,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.collected_amount, Decimal("1000"))
        self.assertEqual(cheque.remaining_amount, Decimal("0"))
        self.assertEqual(ChequeClearance.objects.filter(cheque=cheque).count(), 3)
        self._assert_step("بعد إعادة تحصيل الباقي", receivable="0", notes="0", under_collection="0", bank="1000")


class DepositedChequeCollectionEndToEndTests(ChequeCollectionEndToEndBase):
    """الشيك العادي المودع للتحصيل: لا ١١٢٠ أصلًا — ذمة العميل تُقفل عند الإيداع."""

    def test_deposit_partial_collection_remainder_and_reversal(self):
        # ٠) الفاتورة مفتوحة قبل الشيك.
        self._assert_step("قبل الشيك", receivable="1000", notes="0", under_collection="0", bank="0")

        # ١) شيك مستحق في الدرج (لا مؤجل): تسجيله خطة فقط، بلا أي قيد،
        #    فالفاتورة تبقى مفتوحة وذمة العميل قائمة.
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="E2E-DEP-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today - datetime.timedelta(days=10),
            due_date=self.today - datetime.timedelta(days=1),
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": self.invoice.pk, "amount": "1000"}],
        )
        cheque.refresh_from_db()
        # التسجيل لا يغيّر الحالة: تبقى «بانتظار الاستحقاق» حتى يراها العرض
        # بعد تاريخ استحقاقها (refresh_due_cheques) — والمهم هنا أنها ليست مودعة.
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)
        self.assertIsNone(cheque.post_dated_receipt_entry_id)
        self._assert_step("بعد تسجيل شيك في الدرج", receivable="1000", notes="0", under_collection="0", bank="0")

        # ٢) الإيداع للتحصيل: مدين ١١٣٠ / دائن ١١٠٠ — هنا تُقفل ذمة العميل.
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)
        deposit_lines = self._lines_by_account(cheque.under_collection_entry)
        self.assertEqual(deposit_lines["1130"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(deposit_lines["1100"], (Decimal("0.00"), Decimal("1000.00")))
        self.assertNotIn("1010", deposit_lines)
        self._assert_step("بعد الإيداع", receivable="0", notes="0", under_collection="1000", bank="0")

        # ٣) تحصيل جزئي ٢٥٠.
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("250"))
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("250"))
        self.assertEqual(cheque.remaining_amount, Decimal("750"))
        self._assert_step("بعد تحصيل ٢٥٠", receivable="0", notes="0", under_collection="750", bank="250")

        # ٤) تحصيل الباقي ٧٥٠.
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("750"))
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.collected_amount, Decimal("1000"))
        self._assert_step("بعد تحصيل الباقي", receivable="0", notes="0", under_collection="0", bank="1000")

        # ٥) عكس تحصيل الباقي: يعود الشيك «مودعًا للتحصيل» بباقي ٧٥٠.
        reverse_cheque_clearance(cheque, user=self.user, reason="تصحيح تحصيل الباقي", action_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("250"))
        self.assertEqual(cheque.remaining_amount, Decimal("750"))
        self._assert_step("بعد عكس تحصيل الباقي", receivable="0", notes="0", under_collection="750", bank="250")
