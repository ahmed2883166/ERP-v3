"""بند ٤٩ من تقرير الست سنوات: إيقاف صرف الشيك الصادر والتحصيل الجزئي.

القرار المحاسبي المتعارف عليه (المطبَّق هنا):
- إيقاف الصرف تعليمة للمصرف لا صرف ولا إلغاء: الالتزام قائم على المورّد،
  والورقة موجودة. الأثر الوحيد أن قيد الإصدار المؤجل (مدين ٢٠٠٠ / دائن
  ٢١٠٥) يُعكس، فترجع ذمة المورّد عادية وتُعاد فاتورته مفتوحة، ولا يبقى
  مبلغ في «شيكات صادرة مستحقة» على ورقة لن تُصرف. لا مصروف ولا إيراد.
- إلغاء الإيقاف يعيد قيد الإصدار، فيعود الشيك كما كان بلا أثر مزدوج.
- الشيك المقدَّم بعد الإيقاف ورُدّ: واقعة مصرفية بتاريخها، بلا قيد.
- الشيك المقدَّم بعد الإيقاف وصُرف رغم الإيقاف: المال خرج، فيُسجَّل صرفًا
  فعليًا بتاريخ التقديم وتُحفظ تعليمة الإيقاف للتدقيق.
- التحصيل الجزئي: الجزء المحصَّل يُرحَّل قيده (إيصال/دفعة) ويبقى الباقي
  مستحقًا على الورقة بحالة PARTIAL، وخطتها تُقلَّل بالمقدار المنفَّذ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import accounting_settings, get_account
from cheques.models import Cheque
from cheques.services import (
    clear_cheque,
    create_cheque,
    lift_cheque_stop,
    record_stop_presentment,
    reverse_cheque_clearance,
    stop_cheque_payment,
)
from partners.services import create_customer_with_opening, create_supplier_with_opening
from retail.models import CustomerReceipt
from retail.tests import make_company
from treasury.models import TreasuryAccount


class Item49Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        # الشيك الصادر المؤجل يُرحَّل عند الإصدار بمفتاح الشركة.
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل ٤٩", opening_balance=Decimal("10000")
        )
        cls.supplier = create_supplier_with_opening(
            company=cls.company, name="مورّد ٤٩", opening_balance=Decimal("10000")
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك ٤٩",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
            branch=cls.branch,
        )
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])
        cls.today = datetime.date.today()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _cheque(self, number, *, due_in_days=10, amount="3000", kind=Cheque.Kind.ISSUED):
        issue = self.today - datetime.timedelta(days=abs(due_in_days) + 30)
        return create_cheque(
            company=self.company,
            kind=kind,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=issue,
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )


class StopPaymentTests(Item49Base):
    def test_stop_payment_reverses_the_issue_entry_and_keeps_the_liability(self):
        cheque = self._cheque("CH-S1", due_in_days=10, amount="3000")
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        interim_entry_id = cheque.post_dated_interim_entry_id
        self.assertIsNotNone(interim_entry_id)

        stop_cheque_payment(cheque, user=self.user, reason="المورّد طلب عدم الصرف", stop_date=self.today)
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.STOPPED)
        self.assertEqual(cheque.stop_date, self.today)
        self.assertIn("المورّد", cheque.stop_reason)
        # أثر الإصدار مُحوّل: لا دفعة قائمة ولا وسيط قائم — الالتزام رجع ذمة
        # عادية على المورّد لا «شيكات مستحقة».
        self.assertIsNone(cheque.post_dated_issue_payment_id)
        self.assertIsNone(cheque.post_dated_interim_entry_id)
        interim = JournalEntry.objects.get(pk=interim_entry_id)
        self.assertEqual(interim.status, JournalEntry.Status.REVERSED)
        # سجل القيود الدائم يبقى (التسوية البنكية تستبعده بالمصدر).
        self.assertTrue(cheque.post_dated_issue_entry_ids)

    def test_presented_after_stop_is_recorded_without_a_posting(self):
        cheque = self._cheque("CH-S2", due_in_days=10, amount="2500")
        stop_cheque_payment(cheque, user=self.user, reason="خطأ في المبلغ", stop_date=self.today)
        entries_before = JournalEntry.objects.filter(company=self.company).count()

        record_stop_presentment(cheque, user=self.user, presented_date=self.today)
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.STOPPED)
        self.assertEqual(cheque.stop_presented_date, self.today)
        # الإيقاف نجح: لا قيد جديد، والالتزام كما هو.
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)

    def test_presented_after_stop_and_paid_despite_the_stop(self):
        cheque = self._cheque("CH-S3", due_in_days=-2, amount="1500")
        stop_cheque_payment(cheque, user=self.user, reason="طلب إيقاف", stop_date=self.today)
        record_stop_presentment(
            cheque,
            user=self.user,
            presented_date=self.today,
            paid=True,
            treasury_account=self.bank,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.collected_amount, Decimal("1500"))
        self.assertIsNotNone(cheque.journal_entry_id)
        # تعليمة الإيقاف تبقى في الملف للتدقيق: صُرف رغم الإيقاف.
        self.assertEqual(cheque.stop_date, self.today)

    def test_lifting_the_stop_restores_the_issue_entry(self):
        cheque = self._cheque("CH-S4", due_in_days=10, amount="4000")
        stop_cheque_payment(cheque, user=self.user, reason="إيقاف مؤقت", stop_date=self.today)
        lift_cheque_stop(cheque, user=self.user, reason="المورّد وافق على الصرف", action_date=self.today)
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.stop_date)
        self.assertEqual(cheque.stop_reason, "")
        # قيد الإصدار عاد: الالتزام مرة أخرى «شيكات صادرة مستحقة».
        self.assertIsNotNone(cheque.post_dated_issue_payment_id)
        self.assertIsNotNone(cheque.post_dated_interim_entry_id)
        interim = JournalEntry.objects.get(pk=cheque.post_dated_interim_entry_id)
        self.assertEqual(interim.status, JournalEntry.Status.POSTED)

    def test_stop_refused_for_received_cheque(self):
        cheque = self._cheque("CH-S5", due_in_days=10, amount="1000", kind=Cheque.Kind.RECEIVED)
        with self.assertRaises(ValueError):
            stop_cheque_payment(cheque, user=self.user, reason="محاولة", stop_date=self.today)

    def test_stop_endpoint_requires_reason(self):
        cheque = self._cheque("CH-S6", due_in_days=10, amount="1000")
        response = self.client.post(f"/api/cheques/cheques/{cheque.pk}/stop/", {}, format="json")
        self.assertEqual(response.status_code, 400)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)


class PartialCollectionTests(Item49Base):
    def test_partial_collection_records_the_part_and_keeps_the_rest_due(self):
        cheque = self._cheque("CH-P1", due_in_days=-1, amount="1000", kind=Cheque.Kind.RECEIVED)
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=self.today,
            amount=Decimal("400"),
        )
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("400"))
        self.assertEqual(cheque.remaining_amount, Decimal("600"))
        receipt = CustomerReceipt.objects.get(pk=cheque.clearance_receipt_id)
        self.assertEqual(receipt.amount, Decimal("400"))
        self.assertEqual(cheque.clearances.count(), 1)
        self.assertEqual(cheque.clearances.first().amount, Decimal("400"))

    def test_completing_the_remaining_part_closes_the_cheque(self):
        cheque = self._cheque("CH-P2", due_in_days=-1, amount="1000", kind=Cheque.Kind.RECEIVED)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("400"))
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.collected_amount, Decimal("1000"))
        self.assertEqual(cheque.remaining_amount, Decimal("0"))
        self.assertEqual(cheque.clearances.count(), 2)

    def test_partial_more_than_the_remaining_is_refused(self):
        cheque = self._cheque("CH-P3", due_in_days=-1, amount="1000", kind=Cheque.Kind.RECEIVED)
        with self.assertRaises(ValueError):
            clear_cheque(
                cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("1200")
            )
        cheque.refresh_from_db()
        self.assertEqual(cheque.collected_amount, Decimal("0"))

    def test_reversing_the_partial_collection_restores_the_remaining(self):
        cheque = self._cheque("CH-P4", due_in_days=-1, amount="1000", kind=Cheque.Kind.RECEIVED)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("400"))
        cheque.refresh_from_db()
        receipt = CustomerReceipt.objects.get(pk=cheque.clearance_receipt_id)

        reverse_cheque_clearance(cheque, user=self.user, reason="تحصيل سُجّل بالخطأ", action_date=self.today)
        cheque.refresh_from_db()

        self.assertEqual(cheque.collected_amount, Decimal("0"))
        self.assertEqual(cheque.status, Cheque.Status.DUE)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, "REVERSED")

    def test_partial_collection_of_an_issued_cheque_pays_the_supplier_partially(self):
        cheque = self._cheque("CH-P5", due_in_days=-1, amount="1000", kind=Cheque.Kind.ISSUED)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today, amount=Decimal("600"))
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PARTIAL)
        self.assertEqual(cheque.collected_amount, Decimal("600"))
        self.assertIsNotNone(cheque.clearance_payment_id)

    def test_partial_endpoint_collects_the_given_amount(self):
        cheque = self._cheque("CH-P6", due_in_days=-1, amount="1000", kind=Cheque.Kind.RECEIVED)
        response = self.client.post(
            f"/api/cheques/cheques/{cheque.pk}/clear/",
            {"amount": "300", "clear_date": self.today.isoformat()},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], Cheque.Status.PARTIAL)
        self.assertEqual(Decimal(response.data["remaining_amount"]), Decimal("700"))
