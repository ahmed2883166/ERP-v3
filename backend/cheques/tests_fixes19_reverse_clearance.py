"""fixes19: عكس تحصيل شيك لتصحيح خطأ — بلا تسجيل ارتداد (7721eda3 على بنية main).

الشيك المحصَّل كان الطريق الوحيد لعكسه هو الارتداد، فيُسجَّل مرتدًا وهو لم
يرتد ويتلوث تقرير المرتدّات. `reverse_cheque_clearance` يعكس مستند التحصيل
ويردّ القيد والخزينة والذمم والأعمار، ويُرجع الشيك لحالته السابقة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque
from accounting.services import reverse_journal
from cheques.services import (
    bounce_cheque,
    clear_cheque,
    create_cheque,
    deposit_cheque,
    reverse_cheque_clearance,
)
from partners.services import create_customer_with_opening
from reports.services import ar_aging
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import customer_outstanding, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ReverseClearanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل عكس تحصيل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف عكس",
            sku="RC-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك عكس التحصيل",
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
            source_id="rc",
        )
        cls.invoice = SalesInvoice.objects.create(
            company=cls.company,
            branch=cls.branch,
            customer=cls.customer,
            number="INV-RC",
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

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account=get_account(self.company, code))
        return sum((line.debit - line.credit for line in lines), Decimal("0")).quantize(Decimal("0.01"))

    def _cheque(self, number="RC-1", due_in_days=30):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("300"),
            issue_date=self.today - datetime.timedelta(days=1),
            due_date=self.today + datetime.timedelta(days=due_in_days),
            customer=self.customer,
            related_invoice_id=self.invoice.pk,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _cleared_cheque(self, number="RC-1", due_in_days=30):
        cheque = self._cheque(number=number, due_in_days=due_in_days)
        clear_cheque(
            cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=self.today,
            active_branch=self.branch,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        return cheque

    def test_reverse_restores_ledger_treasury_receivable_and_aging(self):
        cheque = self._cleared_cheque()
        self.assertEqual(self._gl("1010"), Decimal("300.00"))
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        self.assertEqual(self._gl("1120"), Decimal("0.00"))
        # بند ٣٢: التحصيل يقفل ورقة القبض، والتسوية على خطة الشيك — فالأعمار
        # صفر، والمستحق الفاتوري صفر كذلك لأن ذمة العميل سُدّت عند الاستلام
        # (1100 دائن بقيمة الشيك) — المصدر واحد للأعمار والمستحق.
        self.assertEqual(
            Decimal(str(ar_aging(self.company, self.today)["net_total"])).quantize(Decimal("0.01")),
            Decimal("0.00"),
        )
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))

        reverse_cheque_clearance(cheque, user=self.user, reason="خطأ في تحصيل شيك آخر", active_branch=self.branch)

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.cleared_at)
        self.assertIsNotNone(cheque.reversal_entry)
        # الشيك لم يرتد: لا أثر ارتداد على الورقة ولا في تقرير المرتدّات.
        self.assertIsNone(cheque.bounced_at)
        self.assertEqual(cheque.bounce_reason, "")
        # الدفتر والخزينة والذمم والأعمار رجعت كما كانت: الشيك عاد للدرج
        # فورقة القبض قائمة (1120) وذمته مقفولة (1100 = 0) — بند ٣٢.
        self.assertEqual(self._gl("1010"), Decimal("0.00"))
        self.assertEqual(self._gl("1100"), Decimal("0.00"))
        self.assertEqual(self._gl("1120"), Decimal("300.00"))
        # ورقة القبض قائمة وذمة العميل مقفولة على 1100 ⇒ المستحق صفر،
        # مطابقًا للأعمار والدليل (بند ٣٢: مصدر واحد).
        self.assertEqual(customer_outstanding(self.company, self.customer), Decimal("0.00"))
        # التسوية على خطة الشيك باقية (الاستلام لم يُعكس)، فالأعمار صفر
        # ومطابقة لـ1100 — بند ٣٢.
        self.assertEqual(
            Decimal(str(ar_aging(self.company, self.today)["net_total"])).quantize(Decimal("0.01")),
            Decimal("0.00"),
        )

    def test_reason_is_mandatory_and_changes_nothing(self):
        cheque = self._cleared_cheque()
        with self.assertRaisesMessage(ValueError, "سبب عكس التحصيل مطلوب"):
            reverse_cheque_clearance(cheque, user=self.user, reason="   ", active_branch=self.branch)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(self._gl("1010"), Decimal("300.00"))

    def test_only_cleared_cheque_can_be_reversed(self):
        cheque = self._cheque(number="RC-2")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "العكس للشيك المحصَّل فقط"):
            reverse_cheque_clearance(cheque, user=self.user, reason="محاولة", active_branch=self.branch)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)

    def test_restore_to_cancelled_records_cancel_reason_not_bounce(self):
        cheque = self._cleared_cheque(number="RC-3")
        reverse_cheque_clearance(
            cheque,
            user=self.user,
            reason="شيك ملغى باتفاق العميل",
            restore_status="CANCELLED",
            active_branch=self.branch,
        )
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
        self.assertEqual(cheque.cancel_reason, "شيك ملغى باتفاق العميل")
        self.assertIsNone(cheque.bounced_at)
        self.assertEqual(cheque.bounce_reason, "")

    def test_endpoint_requires_reason_and_returns_restored_cheque(self):
        cheque = self._cleared_cheque(number="RC-4")
        client = APIClient()
        client.force_authenticate(user=self.user)
        url = f"/api/cheques/cheques/{cheque.pk}/reverse_clearance/"
        missing = client.post(url, {}, format="json")
        self.assertEqual(missing.status_code, 400, missing.content)
        ok = client.post(url, {"reason": "تصحيح خطأ تحصيل"}, format="json")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.data["status"], Cheque.Status.PENDING)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertEqual(self._gl("1010"), Decimal("0.00"))

    def test_generic_journal_reversal_does_not_mark_cheque_bounced(self):
        """عكس قيد شيك من مسار غير الارتداد لا يجعل الشيك مرتدًا."""
        cheque = self._cleared_cheque(number="RC-5")
        reverse_journal(cheque.journal_entry, created_by=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertIsNone(cheque.bounced_at)
        self.assertEqual(cheque.bounce_reason, "")
        self.assertIsNotNone(cheque.reversal_entry)

    def test_bounce_still_marks_cheque_bounced(self):
        """المسار الحقيقي للارتداد لسه بيسجّل BOUNCED — الإصلاح مش تعطيل."""
        cheque = self._cleared_cheque(number="RC-6")
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertIsNotNone(cheque.bounced_at)
        self.assertEqual(cheque.bounce_reason, "رصيد غير كافٍ")
