"""اختبارات الشيكات: التسجيل بلا قيد، التحصيل/الصرف، الارتداد،
الإلغاء، الاستحقاق، والصلاحيات."""

import datetime
from decimal import Decimal

from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal
from core.models import User
from modules.tests import make_company
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import CustomerReceipt
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import (
    bounce_cheque,
    cancel_cheque,
    clear_cheque,
    create_cheque,
    refresh_due_cheques,
)


class ChequeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from purchasing.models import PurchaseInvoice

        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        cls.customer = Customer.objects.create(
            company=cls.company,
            name="عميل أ",
            opening_balance=Decimal("5000"),
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company,
            name="مورّد ب",
            opening_balance=Decimal("0"),
        )
        # دين مورّد قائم بفاتورة مرحّلة (حتى يقبل حارس الدفع).
        post_journal(
            company=cls.company,
            entry_date=datetime.date.today(),
            description="فاتورة شراء اختبار",
            lines=[
                {"account": get_account(cls.company, "1200"), "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": get_account(cls.company, "2000"), "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            created_by=cls.user,
        )

        cls.purchase_invoice = PurchaseInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            supplier=cls.supplier,
            number="PI-TEST-1",
            status=PurchaseInvoice.Status.POSTED,
            invoice_date=datetime.date.today(),
            total=Decimal("3000"),
            subtotal=Decimal("3000"),
        )
        roles = seed_default_roles(cls.company)
        cls.viewer = User.objects.create_user(
            username="viewer",
            password="Viewer123",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.viewer, roles["viewer"], cls.company, cls.branch)
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _received(self, amount="1000", due_in_days=30, number="CH-1"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            treasury_account=self.bank,
            created_by=self.user,
        )

    def _issued(self, amount="1000", due_in_days=30, number="CH-2"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            supplier=self.supplier,
            treasury_account=self.bank,
            created_by=self.user,
        )

    # -- التسجيل ------------------------------------------------------------
    def test_create_posts_receipt_entry_without_bank(self):
        """بند ٣٢: استلام الشيك الوارد المؤجل يُرَحّل «مدين أوراق قبض (1120) /
        دائن العميل (1100)» — قيد واحد، وبلا أي سطر على البنك: الشيك ورقة
        في الدرج لم تلمس البنك بعد، فأي حركة بنكية هنا تُدخل قبضًا وصرفًا
        لم يحدثا في الكشف وتعطّل المطابقة."""
        before = JournalEntry.objects.filter(company=self.company).count()
        cheque = self._received()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        # حقل `journal_entry` مخصّص لقيد التحصيل/الصرف، والاستلام له قيده.
        self.assertIsNone(cheque.journal_entry)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before + 1)
        receipt_entry = cheque.post_dated_receipt_entry
        self.assertIsNotNone(receipt_entry)
        lines = list(receipt_entry.lines.all())
        notes_line = [l for l in lines if l.account.code == "1120"][0]
        customer_line = [l for l in lines if l.account.code == "1100"][0]
        self.assertEqual(notes_line.debit, Decimal("1000"))
        self.assertEqual(customer_line.credit, Decimal("1000"))
        self.assertEqual([l for l in lines if l.account.code == "1010"], [])
        # ذمة العميل سُدّت عند الاستلام لا عند التحصيل — والأثر يظهر في
        # رصيد 1100 وفي الأعمار وفي `customer_outstanding` معًا (مصدر واحد):
        # افتتاحي 5,000 ناقص شيك 1,000 = 4,000.
        from accounting.services import effective_journal_lines
        from retail.services import customer_outstanding

        ar_net = sum(
            (l.debit - l.credit)
            for l in effective_journal_lines(self.company).filter(account=get_account(self.company, "1100"))
        )
        self.assertEqual(ar_net, Decimal("-1000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("4000"))

    def test_create_validates_kind_partner_and_dates(self):
        with self.assertRaisesMessage(ValueError, "يحتاج عميلًا"):
            create_cheque(
                company=self.company,
                kind=Cheque.Kind.RECEIVED,
                allocate_to_balance=True,
                cheque_number="X1",
                bank_name="بنك",
                amount=Decimal("100"),
                issue_date=self.today,
                due_date=self.today,
                created_by=self.user,
            )
        with self.assertRaisesMessage(ValueError, "قبل تاريخ الإصدار"):
            create_cheque(
                company=self.company,
                kind=Cheque.Kind.RECEIVED,
                allocate_to_balance=True,
                cheque_number="X2",
                bank_name="بنك",
                amount=Decimal("100"),
                issue_date=self.today,
                due_date=self.today - datetime.timedelta(days=1),
                customer=self.customer,
                created_by=self.user,
            )
        self._received()
        with self.assertRaisesMessage(ValueError, "مكرر"):
            self._received()

    # -- التحصيل/الصرف ------------------------------------------------------
    def test_clear_received_posts_receipt_journal(self):
        cheque = self._received("1000")
        bank_before = self.bank.current_balance
        clear_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertIsNotNone(cheque.journal_entry)
        # بند ٣٢: الشيك الوارد المؤجل سُدّدت ذمته عند الاستلام، فتحصيله يقفل
        # «أوراق قبض» وحدها بقيد خزينة مباشر — بلا إيصال عميل ثانٍ يُدين 1100
        # مرتين، وبلا سطر على البنك عند الاستلام.
        self.assertIsNone(cheque.clearance_receipt_id)
        # القيد: مدين البنك / دائن أوراق قبض (1120).
        lines = list(cheque.journal_entry.lines.all())
        bank_line = [l for l in lines if l.account.code == "1010"][0]
        notes_line = [l for l in lines if l.account.code == "1120"][0]
        self.assertEqual(bank_line.debit, Decimal("1000"))
        self.assertEqual(notes_line.credit, Decimal("1000"))
        # المستحق على العميل انخفض، ورصيد البنك الحالي زاد.
        from accounting.services import effective_journal_lines
        from retail.services import customer_outstanding

        ar_net = sum(
            (l.debit - l.credit)
            for l in effective_journal_lines(self.company).filter(account=get_account(self.company, "1100"))
        )
        self.assertEqual(ar_net, Decimal("-1000"))
        # بند ٣٢: التسوية تعيش على خطة الشيك، والمستحق يتحرك مع 1100
        # (مصدر واحد) — 4,000 بعد شيك 1,000 على افتتاحي 5,000.
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("4000"))
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, bank_before + Decimal("1000"))
        self.assertIsNone(cheque.clearance_receipt_id)  # بند ٣٢: قيد خزينة مباشر بلا إيصال عميل

    def test_clear_issued_posts_supplier_payment_journal(self):
        # استحقاق اليوم: الشيك الصادر لا يُصرف قبل استحقاقه (حارس جديد).
        cheque = self._issued("1000", due_in_days=0)
        bank_before = self.bank.current_balance
        clear_cheque(cheque, user=self.user, confirm_negative_treasury=True)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        # fix3-5: الشيك الصادر المستحق اليوم أو بعده يُرحَّل عند الإصدار
        # (مدين 2000 / دائن 2105 «شيكات صادرة مستحقة»)، فقيد التحصيل يقفل
        # الوسيط وحده: مدين 2105 / دائن البنك — لا دفعة مورد ثانية تُدين
        # 2000 مرتين. سداد المورد يتحقق على قيد الإصدار أدناه.
        lines = list(cheque.journal_entry.lines.all())
        interim_line = [l for l in lines if l.account.code == "2105"][0]
        bank_line = [l for l in lines if l.account.code == "1010"][0]
        self.assertEqual(interim_line.debit, Decimal("1000"))
        self.assertEqual(bank_line.credit, Decimal("1000"))
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        from purchasing.models import SupplierPayment

        issue_payment = SupplierPayment.objects.get(pk=cheque.post_dated_issue_payment_id)
        issue_lines = list(issue_payment.treasury_transaction.journal_entry.lines.all())
        issue_supplier = [l for l in issue_lines if l.account.code == "2000"][0]
        self.assertEqual(issue_supplier.debit, Decimal("1000"))
        # الوسيط 2105 يُدان عند الإصدار في قيد وسيط مستقل (مدين البنك /
        # دائن 2105) ويسده قيد التحصيل أعلاه.
        interim_lines = list(cheque.post_dated_interim_entry.lines.all())
        interim_credit = [l for l in interim_lines if l.account.code == "2105"][0]
        self.assertEqual(interim_credit.credit, Decimal("1000"))
        from purchasing.services import supplier_outstanding

        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("2000"))
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, bank_before - Decimal("1000"))

    def test_clear_invalid_clear_date_rejected_not_silently_today(self):
        """تاريخ تحصيل غير صالح مرفوض برسالة واضحة — لا يسقط بصمت على
        تاريخ اليوم فيرحّل القيد في فترة خاطئة."""
        cheque = self._received("1000")
        with self.assertRaisesMessage(ValueError, "غير صالح"):
            clear_cheque(cheque, user=self.user, clear_date="2026-13-45")
        with self.assertRaisesMessage(ValueError, "غير صالح"):
            clear_cheque(cheque, user=self.user, clear_date="not-a-date")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        # قيد فاتورة الشراء + قيد استلام الشيك الوارد المؤجل (بند ٣٢).
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), 2)

    def test_clear_valid_string_date_used(self):
        cheque = self._received("1000")
        clear_cheque(cheque, user=self.user, clear_date=str(self.today))
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        # بند ٣٢: التحصيل قيد خزينة مباشر لا إيصال عميل — التاريخ يظهر على القيد.
        self.assertIsNone(cheque.clearance_receipt_id)
        self.assertEqual(cheque.journal_entry.entry_date, self.today)

    def test_clear_refused_for_cleared_or_bounced(self):
        cheque = self._received("1000")
        clear_cheque(cheque, user=self.user)
        with self.assertRaisesMessage(ValueError, "لا يمكن تحصيل/صرف"):
            clear_cheque(cheque, user=self.user)

    def test_clear_received_refused_above_customer_outstanding(self):
        # دين العميل 5000 (افتتاحي) — شيك 6000 يتجاوز المستحق.
        # استحق قبل اليوم (غير مؤجل): لم يُرحَّل له قيد استلام، فذمة العميل
        # قائمة ويبقى حارس «أكبر من المستحق» هو المسار. (المستحق اليوم أو
        # بعده مؤجل عند fix3-5: ذمته تُسَدّد عند الاستلام — بند ٣٢ — فلا
        # يمرّ بحارس المستحق عند التحصيل.)
        # مفتاح الشيك المؤجل مطفأ: لا قيد استلام يُسَدّد ذمة العميل، فذمته
        # قائمة ويبقى حارس «أكبر من المستحق» هو المسار عند التحصيل.
        type(self.company).objects.filter(pk=self.company.pk).update(post_dated_cheques_enabled=False)
        self.company.refresh_from_db()
        cheque = self._received("6000", due_in_days=0)
        with self.assertRaisesMessage(ValueError, "أكبر من المستحق"):
            clear_cheque(cheque, user=self.user)

    def test_clear_requires_bank_account(self):
        cheque = self._received("1000")
        cheque.treasury_account = None
        cheque.save(update_fields=["treasury_account"])
        with self.assertRaisesMessage(ValueError, "حدّد حساب البنك"):
            clear_cheque(cheque, user=self.user)

    # -- الارتداد ------------------------------------------------------------
    def test_bounce_pending_reverses_receipt_entry(self):
        """بند ٣٢: الاستلام رحّل «مدين أوراق قبض / دائن العميل»، فالشيك الذي
        يرتد قبل التحصيل **لازم** يُعكس قيد استلامه — وإلا بقيت ورقة قبض
        وذمة عميل مسدَّدة بلا مستند."""
        before = JournalEntry.objects.filter(company=self.company).count()
        cheque = self._received("1000")
        receipt_entry = cheque.post_dated_receipt_entry
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        # لا قيد تحصيل بعد، لكن قيد الاستلام ظهر ثم عُكس.
        self.assertIsNone(cheque.journal_entry)
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), before + 2)
        receipt_entry.refresh_from_db()
        self.assertEqual(receipt_entry.status, JournalEntry.Status.REVERSED)
        from retail.services import customer_outstanding

        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("5000"))

    def test_bounce_cleared_reverses_journal_and_restores_balances(self):
        cheque = self._received("1000")
        receipt_entry = cheque.post_dated_receipt_entry
        clear_cheque(cheque, user=self.user)
        entry = cheque.journal_entry
        self.bank.refresh_from_db()
        bank_before = self.bank.current_balance
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertIsNotNone(cheque.reversal_entry)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        # بند ٣٢: لا إيصال عميل عند التحصيل (ذمة العميل سُدّدت عند الاستلام)،
        # فالمرتد يعكس قيد التحصيل وقيد الاستلام معًا ويعيد الذمة كما كانت.
        self.assertIsNone(cheque.clearance_receipt_id)
        receipt_entry.refresh_from_db()
        self.assertEqual(receipt_entry.status, JournalEntry.Status.REVERSED)
        from retail.services import customer_outstanding

        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("5000"))
        # رصيد البنك الحالي عاد كما كان قبل التحصيل.
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, bank_before - Decimal("1000"))
        # المحصلة الصافية في الدفاتر صفر (الأصل + العكس).
        from accounting.services import effective_journal_lines

        net = sum(
            (l.debit - l.credit)
            for l in effective_journal_lines(self.company).filter(
                account=get_account(self.company, "1010"),
                entry__source_type="treasury_transaction",
            )
        )
        self.assertEqual(net, Decimal("0"))

    def test_bounce_cleared_issued_restores_supplier_and_bank(self):
        # استحقاق اليوم: الشيك الصادر لا يُصرف قبل استحقاقه (حارس جديد).
        cheque = self._issued("1000", due_in_days=0)
        clear_cheque(cheque, user=self.user, confirm_negative_treasury=True)
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        from purchasing.services import supplier_outstanding

        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("3000"))

    # -- الإلغاء والاستحقاق --------------------------------------------------
    def test_cancel_only_before_clearance(self):
        cheque = self._received("1000")
        cancel_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
        cheque2 = self._received("500", number="CH-9")
        clear_cheque(cheque2, user=self.user)
        with self.assertRaisesMessage(ValueError, "لا يمكن إلغاء"):
            cancel_cheque(cheque2, user=self.user)

    def test_pending_becomes_due_on_due_date(self):
        cheque = self._received("1000", due_in_days=0, number="CH-DUE")
        refresh_due_cheques(self.company)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.DUE)

    def test_due_endpoint_lists_due_and_overdue(self):
        self._received("1000", due_in_days=0, number="CH-TODAY")
        self._issued("500", due_in_days=-0, number="CH-X")
        res = self.client.get("/api/cheques/cheques/due/")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(len(res.data["due_today"]), 2)

    # -- الواجهة والصلاحيات ---------------------------------------------------
    def test_api_create_clear_bounce_and_viewer_forbidden(self):
        res = self.client.post(
            "/api/cheques/cheques/",
            {
                "kind": "RECEIVED",
                "cheque_number": "API-1",
                "bank_name": "بنك مصر",
                "amount": "1000",
                "issue_date": str(self.today),
                "due_date": str(self.today + datetime.timedelta(days=10)),
                "customer": self.customer.pk,
                "treasury_account": self.bank.pk,
                # بند ٢٢٧: الشيك الوارد يُعلن تصنيفه — هنا رصيد العميل.
                "allocate_to_balance": True,
            },
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        cid = res.data["id"]
        # استحقاقه بعد 10 أيام: التحصيل المبكر يحتاج تأكيدًا صريحًا.
        res = self.client.post(f"/api/cheques/cheques/{cid}/clear/", {"confirm_early_collection": True}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["status"], "CLEARED")
        # الارتداد يحتاج سببًا مكتوبًا (إجراء يغيّر مصير ورقة الدفع).
        res = self.client.post(f"/api/cheques/cheques/{cid}/bounce/", {"reason": "رصيد غير كافٍ"}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["status"], "BOUNCED")
        self.client.force_authenticate(user=self.viewer)
        res = self.client.post(
            "/api/cheques/cheques/",
            {
                "kind": "RECEIVED",
                "cheque_number": "API-2",
                "bank_name": "بنك مصر",
                "amount": "100",
                "issue_date": str(self.today),
                "due_date": str(self.today),
                "customer": self.customer.pk,
            },
            format="json",
        )
        self.assertEqual(res.status_code, 403)


class ChequeClearanceConcurrencyTests(TransactionTestCase):
    """تحصيلا شيك متزامنان: واحد فقط ينجح بقيد تحصيل واحد."""

    serialized_rollback = True

    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.customer = Customer.objects.create(company=self.company, name="عميل أ", opening_balance=Decimal("5000"))
        self.today = datetime.date.today()
        self.cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-CONC-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            created_by=self.user,
        )

    def test_concurrent_clear_creates_single_journal(self):
        from contracting.tests_concurrency import run_concurrent

        def attempt():
            cheque = Cheque.objects.get(pk=self.cheque.pk)
            return clear_cheque(cheque, user=self.user).pk

        results = run_concurrent(attempt, count=2)
        oks = [r for r in results if r[0] == "ok"]
        errs = [r for r in results if r[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIn("لا يمكن تحصيل/صرف", errs[0][1])
        self.cheque.refresh_from_db()
        self.assertEqual(self.cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(
            CustomerReceipt.objects.filter(pk=self.cheque.clearance_receipt_id).count(), 0
        )  # بند ٣٢: بلا إيصال
        self.assertEqual(JournalEntry.objects.filter(pk=self.cheque.journal_entry_id).count(), 1)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("11000"))
