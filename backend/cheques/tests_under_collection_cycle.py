"""دورة «مودع للتحصيل» — الحالة بين الانتظار والتحصيل.

شيك وارد: تسجيل (PENDING) → إيداع في البنك (UNDER_COLLECTION، بلا قيد)
→ تحصيل (CLEARED بالقيد المعتاد) أو ارتداد (BOUNCED بلا عكس لأن شيئًا
لم يُرحَّل بعد) أو سحب/إلغاء (CANCELLED).

الشرط في كل خطوة: الدفتر (1010/1100) والذمة وتقرير الأعمار متساويين،
والشيك المودع لا يُحتسب معلّقًا ولا محصّلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque
from cheques.services import (
    bounce_cheque,
    cancel_cheque,
    clear_cheque,
    create_cheque,
    deposit_cheque,
    due_cheques,
    refresh_due_cheques,
    revert_cheque_action,
)
from partners.services import create_customer_with_opening
from reports.services import ar_aging
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import customer_outstanding, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount, TreasuryTransaction


class UnderCollectionCycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل إيداع", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="UC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="البنك الأهلي",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )
        cls.today = datetime.date.today()
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="uc",
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="INV-UC",
            invoice_date=cls.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("3"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(cls.invoice, created_by=cls.user)

    # -- أدوات ---------------------------------------------------------------
    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _ar_report(self):
        return Decimal(str(ar_aging(self.company, self.today)["net_total"])).quantize(Decimal("0.01"))

    def _cheque(self, due_in_days=30, number="UC-1", issue_days_ago=0):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("300"),
            issue_date=self.today - datetime.timedelta(days=issue_days_ago),
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _assert_books(self, bank, receivable, outstanding, under_collection=Decimal("0.00")):
        # بند ٣٢: استلام الشيك الوارد المؤجل يقفل ذمة العميل على «أوراق
        # قبض» (1120) — فـ1100 يبقى صفرًا حتى التحصيل، والأعمار تتبعه.
        # المستحق الفاتوري (`customer_outstanding`) لا يتحرك لأن التسوية
        # تعيش على خطة الشيك.
        self.assertEqual(self._gl("1010"), bank)
        self.assertEqual(self._gl("1100"), receivable)
        # العُرف المحاسبي: الشيك المودع يقف في «شيكات برسم التحصيل» حتى يُحصَّل.
        self.assertEqual(self._gl("1130"), under_collection)
        self.assertEqual(self._ar_report(), self._gl("1100"))
        self.assertEqual(customer_outstanding(self.company, self.customer), outstanding)

    # -- الانتقالات -----------------------------------------------------------
    def test_deposit_parks_the_cheque_in_under_collection_without_touching_the_bank(self):
        """الإيداع قيد واحد: مدين 1130 / دائن أوراق القبض — بلا أي سطر بنكي.

        الشيك المؤجل المستلَم سُدّدت ذمته عند الاستلام على أوراق القبض، فالإيداع
        ينقله من أوراق القبض إلى «شيكات برسم التحصيل»؛ والبنك لا يتغيّر.
        """
        cheque = self._cheque()
        transactions_before = TreasuryTransaction.objects.filter(company=self.company).count()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)
        self.assertEqual(cheque.deposit_date, self.today)
        # حقل journal_entry مخصّص لقيد التحصيل/الصرف — قيد الإيداع في حقله.
        self.assertIsNone(cheque.journal_entry)
        self.assertIsNotNone(cheque.under_collection_entry)
        entry = cheque.under_collection_entry
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        lines = {line.account.code: (line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(lines["1130"], (Decimal("300.00"), Decimal("0.00")))
        self.assertEqual(lines["1120"], (Decimal("0.00"), Decimal("300.00")))
        self.assertNotIn("1010", lines)
        # ولا حركة خزينة: الإيداع ليس قبضًا ولا صرفًا.
        self.assertEqual(TreasuryTransaction.objects.filter(company=self.company).count(), transactions_before)
        self.assertIsNone(cheque.cleared_at)
        self._assert_books(Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("300.00"))

    def test_deposited_cheque_is_neither_pending_nor_collected(self):
        # شيك استحق أمس (إصدار قبل أسبوع) ومودع اليوم.
        cheque = self._cheque(due_in_days=-1, number="UC-2", issue_days_ago=7)
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        # تحديث الاستحقاق لا يخرج الشيك المودع من حالته.
        refresh_due_cheques(self.company)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)
        buckets = due_cheques(self.company)
        self.assertIn(cheque.pk, list(buckets["under_collection"].values_list("pk", flat=True)))
        self.assertNotIn(cheque.pk, list(buckets["due_today"].values_list("pk", flat=True)))
        self.assertNotIn(cheque.pk, list(buckets["due_soon"].values_list("pk", flat=True)))
        # متأخر متابعةً رغم إيداعه: المال لم يدخل بعد. صار يظهر في «المتأخر»
        # وفي «منها» (under_collection_overdue)؛ قبل الإصلاح كان يختفي من
        # «المتأخر» ومن كل خانة (لا معلّق ولا محصّل ولا متأخر) فلا يراه أحد.
        # التست لسه بيقيس نفس الشيء المقصود: المودع ليس معلّقًا ولا محصّلًا
        # ولا في due_today/due_soon، ودفتره سليم — والجديد ظهوره في المتأخر.
        self.assertTrue(cheque.is_overdue)
        self.assertIn(cheque.pk, list(buckets["overdue"].values_list("pk", flat=True)))
        self.assertIn(cheque.pk, list(buckets["under_collection_overdue"].values_list("pk", flat=True)))

    def test_collect_after_deposit_posts_the_usual_entry(self):
        cheque = self._cheque()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        # بند ٣٢ + العُرف: الاستلام يقفل الذمة على أوراق القبض، والإيداع
        # ينقلها إلى «شيكات برسم التحصيل» ⇒ المستحق صفر و1130 = 300.
        self._assert_books(Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("300.00"))
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            allocations=[{"invoice": self.invoice.pk, "amount": "300"}],
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        # بعد التحصيل: البنك مدين، 1130 يُقفل، 1100 صفر، والمستحق صفر.
        self._assert_books(Decimal("300.00"), Decimal("0.00"), Decimal("0.00"), Decimal("0.00"))
        # تحصيل الشيك المودع سطر واحد (مدين البنك / دائن 1130) بلا إيصال عميل
        # جديد — الذمة سُدّدت عند الإيداع.
        self.assertIsNone(cheque.clearance_receipt_id)
        lines = {line.account.code: (line.debit, line.credit) for line in cheque.journal_entry.lines.all()}
        self.assertEqual(lines["1010"], (Decimal("300.00"), Decimal("0.00")))
        self.assertEqual(lines["1130"], (Decimal("0.00"), Decimal("300.00")))

    def test_bounce_after_deposit_reverses_nothing(self):
        cheque = self._cheque()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        # قيد الإيداع يُعكس فيرجع الشيك من «شيكات برسم التحصيل» لذمة الطرف.
        self.assertIsNone(cheque.journal_entry)
        self.assertIsNone(cheque.reversal_entry)
        deposit_entry = JournalEntry.objects.get(pk=cheque.under_collection_entry_id)
        self.assertEqual(deposit_entry.status, JournalEntry.Status.REVERSED)
        # بند ٣٢: الارتداد قبل التحصيل يمحو أثر الاستلام (undo_issue) فيرجع
        # 1100 مدينًا بالذمة كما كان قبل الشيك.
        self._assert_books(Decimal("0.00"), Decimal("300.00"), Decimal("300.00"))

    def test_withdraw_deposited_cheque_by_cancel(self):
        # L-006: الشيك المودع لا يُلغى مباشرةً (يبقى في البنك والدفاتر
        # تلغيه) — يُرجع إيداعه أولًا ثم يُلغى. التست لا يزال يقيس ما
        # كُتب له: سحب شيك مودع ينتهي ملغى بلا أي أثر محاسبي.
        cheque = self._cheque()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        revert_cheque_action(cheque, user=self.user, reason="سحب من البنك", active_branch=self.branch)
        cancel_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
        self.assertIsNone(cheque.deposit_date)
        # الإلغاء يمحو أثر الاستلام كذلك — الذمة تعود على 1100.
        self._assert_books(Decimal("0.00"), Decimal("300.00"), Decimal("300.00"))

    # -- الحراسة --------------------------------------------------------------
    def test_cannot_deposit_a_cleared_cheque(self):
        cheque = self._cheque()
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            allocations=[{"invoice": self.invoice.pk, "amount": "300"}],
        )
        with self.assertRaisesMessage(ValueError, "لا يمكن إيداع"):
            deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

    def test_deposit_date_cannot_be_future_or_before_issue(self):
        cheque = self._cheque()
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            deposit_cheque(
                cheque,
                user=self.user,
                deposit_date=self.today + datetime.timedelta(days=1),
            )
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ إصدار الشيك"):
            deposit_cheque(
                cheque,
                user=self.user,
                deposit_date=self.today - datetime.timedelta(days=1),
            )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)

    def test_cannot_collect_before_the_deposit_date(self):
        cheque = self._cheque()
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ إيداع الشيك"):
            clear_cheque(
                cheque,
                user=self.user,
                treasury_account=self.bank,
                clear_date=self.today - datetime.timedelta(days=1),
                allocations=[{"invoice": self.invoice.pk, "amount": "300"}],
            )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)
        # الشيك مودع ولم يُحصَّل: 1130 = 300 والذمة والبنك صفر.
        self._assert_books(Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("300.00"))

    # -- الواجهة --------------------------------------------------------------
    def test_api_deposit_endpoint_returns_under_collection(self):
        cheque = self._cheque()
        client = APIClient()
        client.force_authenticate(self.user)
        response = client.post(
            f"/api/cheques/cheques/{cheque.pk}/deposit/",
            {"deposit_date": str(self.today)},
            format="json",
        )
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        self.assertEqual(response.data["status"], Cheque.Status.UNDER_COLLECTION)
        self.assertEqual(response.data["status_display"], "مودع للتحصيل")
        self.assertEqual(response.data["deposit_date"], str(self.today))
        self.assertIsNone(response.data["journal_entry"])
        # قيد الإيداع في حقله الخاص: 1130 = 300 بلا أي سطر بنكي.
        self._assert_books(Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("300.00"))
