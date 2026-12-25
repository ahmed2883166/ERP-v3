"""إصلاحات الشيكات (11 ديسمبر 2026) — الملاحظات الثلاث عشرة المؤكدة.

كل اختبار يقابل ملاحظة واحدة: فرع القيد، الشيك بلا فرع، الارتداد عبر
مسار المستند، حفظ رقم الفاتورة، تأكيد الرصيد السالب من الطلب، المبلغ
غير الرقمي، التعديل الجزئي، التاريخ المستقبلي، تصفح «مستحق»، سباق رقم
الشيك، وشكل التخصيصات وفرع الشيك من شركة أخرى.
"""

import datetime
import threading
from decimal import Decimal

from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.tests import make_company
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice
from retail.models import SalesInvoice
from retail.services import customer_outstanding, sales_invoice_payment_map
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import bounce_cheque, clear_cheque, create_cheque

BASE = "/api/cheques/cheques/"


class ChequeFixTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch1 = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        roles = seed_default_roles(self.company)
        # محاسب في الفرع الأول فقط — بلا صلاحية كل الفروع.
        self.accountant = User.objects.create_user(
            username="fixacc",
            password="FixAcc123",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch1,
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch1)
        # بنك مشترك على مستوى الشركة (بلا فرع) وبنك لكل فرع.
        self.bank_shared = self._bank("بنك الشركة", None, "50000")
        self.bank1 = self._bank("بنك الفرع الأول", self.branch1, "10000")
        self.bank2 = self._bank("بنك الفرع الثاني", self.branch2, "10000")
        self.customer = Customer.objects.create(
            company=self.company,
            name="عميل أ",
            opening_balance=Decimal("5000"),
        )
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد ب", opening_balance=Decimal("0"))
        # دين مورّد قائم بفاتورة مرحّلة حتى يقبل حارس الدفع.
        post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="فاتورة شراء اختبار",
            lines=[
                {"account": get_account(self.company, "1200"), "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "2000"), "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            created_by=self.admin,
        )
        self.purchase_invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch1,
            supplier=self.supplier,
            number="PI-FIX-1",
            status=PurchaseInvoice.Status.POSTED,
            invoice_date=datetime.date.today(),
            total=Decimal("3000"),
            subtotal=Decimal("3000"),
        )
        self.today = datetime.date.today()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _bank(self, name, branch, balance):
        return TreasuryAccount.objects.create(
            company=self.company,
            branch=branch,
            name=name,
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal(balance),
            current_balance=Decimal(balance),
        )

    def _cheque(
        self,
        *,
        number,
        branch=None,
        account=None,
        kind=Cheque.Kind.RECEIVED,
        amount="1000",
        due_in_days=30,
    ):
        return create_cheque(
            company=self.company,
            kind=kind,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=amount,
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            treasury_account=account,
            branch=branch,
            created_by=self.admin,
        )

    def _sales_invoice(self, number, total="1000"):
        return SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch1,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal(total),
        )

    # 1 — فرع قيد التحصيل = فرع حساب البنك (بند ٣٢: بلا إيصال عميل).
    def test_clearance_entry_branch_follows_bank_account(self):
        # بنك مشترك بلا فرع: قيد التحصيل بلا فرع (لا فرع المستخدم).
        cheque = self._cheque(number="FIX-1", branch=self.branch2, account=self.bank_shared)
        clear_cheque(cheque, user=self.admin)
        cheque.refresh_from_db()
        # بند ٣٢: الشيك الوارد المؤجل يُرَحّل «أوراق قبض» عند الاستلام،
        # فتحصيله قيد خزينة مباشر بلا إيصال عميل ثانٍ.
        self.assertIsNone(cheque.clearance_receipt_id)
        # بند ٣٢: التحصيل يمرّر فرع الشيك صراحةً إلى قيد الخزينة
        # (`post_receipt_clearance`) — فالقيد على فرع الشيك ولو كان البنك
        # مشتركًا بلا فرع.
        self.assertEqual(cheque.journal_entry.branch_id, self.branch2.pk)

    def test_clearance_entry_branch_matches_bank_branch_and_cheque_branch(self):
        # شيك وبنك في الفرع نفسه: قيد التحصيل على فرع الشيك.
        cheque = self._cheque(number="FIX-1B", branch=self.branch2, account=self.bank2)
        clear_cheque(cheque, user=self.admin)
        cheque.refresh_from_db()
        self.assertIsNone(cheque.clearance_receipt_id)
        self.assertEqual(cheque.journal_entry.branch_id, self.branch2.pk)
        self.assertTrue(cheque.journal_entry.lines.filter(branch=self.branch2).exists())
        self.assertFalse(cheque.journal_entry.lines.filter(branch=self.branch1).exists())

    # 2 — الشيك بلا فرع: يُنسب لفرع تحصيله ولا يمرّ بلا فحص فرع.
    def test_branchless_cheque_is_stamped_with_clearing_branch(self):
        cheque = self._cheque(number="FIX-2", branch=None, account=self.bank1)
        clear_cheque(cheque, user=self.accountant, active_branch=self.branch1)
        cheque.refresh_from_db()
        self.assertEqual(cheque.branch_id, self.branch1.pk)
        self.assertIsNone(cheque.clearance_receipt_id)  # بند ٣٢: بلا إيصال عميل

    def test_branch_scoped_user_cannot_clear_or_bounce_other_branch_cheque(self):
        cheque = self._cheque(number="FIX-3", branch=self.branch2, account=self.bank_shared)
        with self.assertRaisesMessage(ValueError, "فرع آخر"):
            clear_cheque(cheque, user=self.accountant, active_branch=self.branch1)
        with self.assertRaisesMessage(ValueError, "فرع آخر"):
            bounce_cheque(cheque, user=self.accountant, active_branch=self.branch1)
        with self.assertRaisesMessage(ValueError, "فرع آخر"):
            from .services import cancel_cheque

            cancel_cheque(cheque, user=self.accountant, active_branch=self.branch1)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)

    def test_cheque_branch_of_another_company_is_rejected(self):
        other_company = create_company_with_setup(name="شركة أخرى")
        other_branch = other_company.branches.filter(is_main=True).first()
        cheque = self._cheque(number="FIX-4", branch=None, account=self.bank_shared)
        # صف تالف (فرع من شركة أخرى) — لا يمكن إنشاؤه من المسار الطبيعي.
        Cheque.objects.filter(pk=cheque.pk).update(branch=other_branch)
        with self.assertRaisesMessage(ValueError, "لا ينتمي إلى هذه الشركة"):
            clear_cheque(cheque, user=self.admin)

    # 3 — الارتداد يعكس المستند بدل حذفه: الخزينة والفواتير تعود كما كانت.
    def test_bounce_reverses_clearance_and_restores_invoice_balance(self):
        invoice = self._sales_invoice("SI-FIX-1")
        cheque = self._cheque(number="FIX-5", branch=self.branch1, account=self.bank1)
        clear_cheque(cheque, user=self.admin, allocations=[{"invoice": invoice.pk, "amount": "1000"}])
        # بند ٣٢: التحصيل يقفل ورقة القبض على خطة الشيك — فالأعمار تحسم
        # الفاتورة (٥٠٠٠ افتتاحي) والمستحق الفاتوري لا يتحرك.
        from reports.services import ar_aging

        self.assertEqual(
            Decimal(str(ar_aging(self.company, self.today)["net_total"])).quantize(Decimal("0.01")),
            Decimal("5000.00"),
        )
        receipt_id = cheque.clearance_receipt_id
        bank_before = TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance

        bounce_cheque(cheque, user=self.admin)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertIsNotNone(cheque.reversal_entry_id)
        # بند ٣٢: لا إيصال عميل في مسار الشيك المؤجل؛ الارتداد يعكس قيد
        # التحصيل وقيد الاستلام معًا فيعود المستحق كما كان.
        self.assertIsNone(receipt_id)
        # الذمة ورصيد الفاتورة عادا كما كانا قبل التحصيل.
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("6000"))
        self.assertEqual(
            sales_invoice_payment_map(self.company, [invoice])[invoice.pk]["remaining_amount"], Decimal("1000")
        )
        # ورصيد البنك رجع بمقدار التحصيل.
        self.assertEqual(TreasuryAccount.objects.get(pk=self.bank1.pk).current_balance, bank_before - Decimal("1000"))

    def test_bounce_keeps_supplier_payment_reversed(self):
        from purchasing.services import supplier_outstanding

        # الشيك الصادر لا يُصرف قبل استحقاقه — استحقاق اليوم حتى يبقى
        # مقصود الاختبار (عكس الدفعة عند الارتداد) لا تاريخ الاستحقاق.
        cheque = self._cheque(
            number="FIX-6", kind=Cheque.Kind.ISSUED, branch=self.branch1, account=self.bank1, due_in_days=0
        )
        clear_cheque(cheque, user=self.admin)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("2000"))
        # fix3-5: الشيك الصادر المستحق اليوم يُرحَّل عند الإصدار (دفعة مورد +
        # قيد وسيط)، فقيد التحصيل يقفل 2105 وحده ولا ينشئ دفعة — الدفعة
        # المعنية هي دفعة الإصدار.
        payment_id = cheque.post_dated_issue_payment_id

        bounce_cheque(cheque, user=self.admin)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        from purchasing.models import SupplierPayment

        payment = SupplierPayment.objects.get(pk=payment_id)
        self.assertEqual(payment.status, SupplierPayment.Status.REVERSED)
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("3000"))

    # 4 — ربط الفاتورة بالشيك يبقى محفوظًا مع التحصيل.
    def test_clear_saves_related_invoice_number(self):
        """بعد v9 الربط صار `related_invoice_id` + سطر توزيع، والنص للعرض فقط.

        `related_invoice_number` كان خانة نصية مكتوبة بالإيد؛ v9 جعلها
        للعرض (تُشتق من الفاتورة) فلم تعد تُكتب عند التحصيل. الربط الفعلي
        يُثبت بـ`related_invoice_id` وسطر `ChequeAllocation` للمبلغ نفسه.
        """
        invoice = self._sales_invoice("SI-FIX-2")
        # بند ٣٢: الشيك الوارد المؤجل يُسَدّد عند **الاستلام** بقيد مباشر
        # (مدين أوراق قبض / دائن العميل)، فلا تخصيص عند التحصيل — التخصيص
        # المُمرَّر هناك بلا معنى. الربط يُمرَّر عند الإنشاء ويُثبت أن
        # الاستلام سدّد الفاتورة المربوطة.
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="FIX-7",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            related_invoice_id=invoice.pk,
            treasury_account=self.bank1,
            branch=self.branch1,
            created_by=self.admin,
        )
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        from retail.services import invoice_remaining_for_allocation

        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("0"))
        clear_cheque(cheque, user=self.admin)
        cheque.refresh_from_db()
        self.assertEqual(cheque.related_invoice_id, invoice.pk)

    # 5 — تأكيد الرصيد السالب يُقرأ من الطلب (و«false» نصًا ليست تأكيدًا).
    def test_clear_issued_honours_request_confirmation(self):
        small_bank = self._bank("بنك رصيده صغير", self.branch1, "100")
        cheque = self._cheque(
            number="FIX-8", kind=Cheque.Kind.ISSUED, branch=self.branch1, account=small_bank, due_in_days=0
        )
        res = self.client.post(f"{BASE}{cheque.pk}/clear/", {}, format="json")
        self.assertEqual(res.status_code, 409, res.content)
        res = self.client.post(f"{BASE}{cheque.pk}/clear/", {"confirm_negative_treasury": "false"}, format="json")
        self.assertEqual(res.status_code, 409, res.content)
        res = self.client.post(f"{BASE}{cheque.pk}/clear/", {"confirm_negative_treasury": True}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["status"], "CLEARED")

    # 6 — مبلغ غير رقمي: 400 برسالة عربية لا 500.
    def test_non_numeric_amount_is_400_not_500(self):
        payload = {
            "kind": "RECEIVED",
            "cheque_number": "FIX-9",
            "bank_name": "بنك مصر",
            "amount": "abc",
            "issue_date": str(self.today),
            "due_date": str(self.today + datetime.timedelta(days=10)),
            "customer": self.customer.pk,
            "treasury_account": self.bank1.pk,
        }
        res = self.client.post(BASE, payload, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        # التحقق صار في مسلسل الإدخال: رسالة الحقل بدل رسالة خدمة عامة.
        self.assertIn("amount", res.data)
        payload["amount"] = "1000.005"
        res = self.client.post(BASE, payload, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        payload["amount"] = ""
        res = self.client.post(BASE, payload, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        self.assertFalse(Cheque.objects.filter(company=self.company, cheque_number="FIX-9").exists())

    # 7 — التعديل الجزئي يتحقق مثل الإنشاء.
    def test_partial_update_validates_editable_fields(self):
        cheque = self._cheque(number="FIX-10", branch=self.branch1, account=self.bank1)
        res = self.client.patch(f"{BASE}{cheque.pk}/", {"bank_name": "   "}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        res = self.client.patch(f"{BASE}{cheque.pk}/", {"related_invoice_number": "x" * 65}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.bank_name, "بنك مصر")
        res = self.client.patch(
            f"{BASE}{cheque.pk}/",
            {"bank_name": " بنك القاهرة ", "notes": None, "related_invoice_number": " INV-9 "},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.bank_name, "بنك القاهرة")
        self.assertEqual(cheque.notes, "")
        self.assertEqual(cheque.related_invoice_number, "INV-9")

    # 8 — تحصيل بتاريخ مستقبلي مرفوض.
    def test_future_clear_date_rejected(self):
        cheque = self._cheque(number="FIX-11", branch=self.branch1, account=self.bank1)
        tomorrow = self.today + datetime.timedelta(days=1)
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            clear_cheque(cheque, user=self.admin, clear_date=tomorrow)
        res = self.client.post(f"{BASE}{cheque.pk}/clear/", {"clear_date": str(tomorrow)}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)

    # 9 — «مستحق» مقسّم على صفحات مع عدد كل مجموعة.
    def test_due_action_paginates_with_counts(self):
        for index in range(3):
            self._cheque(number=f"FIX-DUE-{index}", branch=self.branch1, account=self.bank1, due_in_days=0)
        res = self.client.get(f"{BASE}due/?page_size=2")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(len(res.data["due_today"]), 2)
        self.assertEqual(res.data["counts"]["due_today"], 3)
        self.assertTrue(res.data["has_next"]["due_today"])
        res = self.client.get(f"{BASE}due/?page_size=2&page=2")
        self.assertEqual(len(res.data["due_today"]), 1)
        self.assertFalse(res.data["has_next"]["due_today"])
        res = self.client.get(f"{BASE}due/?page_size=0")
        self.assertEqual(res.status_code, 400, res.content)
        res = self.client.get(f"{BASE}due/?page=abc")
        self.assertEqual(res.status_code, 400, res.content)

    # 11 — شكل التخصيصات: 400 واضح لا 500.
    def test_allocations_must_be_list_of_dicts(self):
        cheque = self._cheque(number="FIX-12", branch=self.branch1, account=self.bank1)
        with self.assertRaisesMessage(ValueError, "قائمة"):
            clear_cheque(cheque, user=self.admin, allocations="not-a-list")
        res = self.client.post(f"{BASE}{cheque.pk}/clear/", {"allocations": ["x"]}, format="json")
        self.assertEqual(res.status_code, 400, res.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)

    # 12 — مستخدم مشرف عام بشركة غير موجودة: 400 لا 500.
    def test_create_with_unknown_company_is_400(self):
        superuser = User.objects.create_superuser(username="fixroot", password="FixRoot12345")
        self.client.force_authenticate(user=superuser)
        res = self.client.post(
            f"{BASE}?company=999999",
            {
                "kind": "RECEIVED",
                "cheque_number": "FIX-13",
                "bank_name": "بنك مصر",
                "amount": "100",
                "issue_date": str(self.today),
                "due_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.content)

    # 10 — رقم الشيك مكرر: قيد فريد في القاعدة يحمي حتى مع سباق الفحص.
    def test_duplicate_cheque_number_is_blocked_by_db_constraint(self):
        self._cheque(number="FIX-DUP")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Cheque.objects.create(
                    company=self.company,
                    kind=Cheque.Kind.RECEIVED,
                    cheque_number="FIX-DUP",
                    bank_name="بنك مصر",
                    amount=Decimal("100"),
                    issue_date=self.today,
                    due_date=self.today,
                    customer=self.customer,
                )


class ChequeNumberRaceTests(TransactionTestCase):
    """سباق رقم الشيك: طلبان متزامنان بنفس الرقم — واحد فقط ينجح."""

    serialized_rollback = True

    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.customer = Customer.objects.create(company=self.company, name="عميل", opening_balance=Decimal("5000"))
        self.today = datetime.date.today()

    def test_concurrent_same_number_creates_one_cheque(self):
        results = []

        def worker():
            try:
                cheque = create_cheque(
                    company=self.company,
                    kind=Cheque.Kind.RECEIVED,
                    allocate_to_balance=True,
                    cheque_number="RACE-1",
                    bank_name="بنك مصر",
                    amount=Decimal("100"),
                    issue_date=self.today,
                    due_date=self.today + datetime.timedelta(days=10),
                    customer=self.customer,
                    created_by=self.user,
                )
                results.append(("ok", cheque.pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        oks = [row for row in results if row[0] == "ok"]
        errs = [row for row in results if row[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIn("مكرر", errs[0][1])
        self.assertEqual(Cheque.objects.filter(company=self.company, cheque_number="RACE-1").count(), 1)


class ChequeBounceRestoresTreasuryTests(TestCase):
    """ارتداد شيك محصَّل: القيد الأصلي يصبح REVERSED وقيد العكس يلغي أثره."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل", opening_balance=Decimal("5000"))
        cls.today = datetime.date.today()

    def test_bounce_after_clear_reverses_entry_and_keeps_audit_trail(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="BR-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=10),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        clear_cheque(cheque, user=self.user)
        entry = cheque.journal_entry
        receipt_id = cheque.clearance_receipt_id
        bounce_cheque(cheque, user=self.user)

        cheque.refresh_from_db()
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        self.assertEqual(cheque.reversal_entry.reversal_of_id, entry.pk)
        # بند ٣٢: لا إيصال عميل في مسار الشيك المؤجل — قيد التحصيل نفسه
        # هو المستند الباقي للإشارة، وحالته معكوسة.
        self.assertEqual(cheque.clearance_receipt_id, receipt_id)
        self.assertIsNone(receipt_id)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("10000"))
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("5000"))
