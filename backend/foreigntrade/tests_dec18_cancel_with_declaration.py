"""إلغاء شحنة ببيان جمركي مرحّل: يُعكس القيد في فترة العكس، والأصل يُوسم.

النسخة الأولى كانت تحرس على تاريخ القيد الأصلي: ترفض الإلغاء لأن ديسمبر
مقفل ولو كان شهر العكس مفتوحًا، وتسمح به إن كان الأصل مفتوحًا وشهر العكس
مقفلًا. الصحيح: الحراسة على تاريخ العكس الفعلي، والأصل المقفل يُوسم في
التدقيق. وكذلك: قيد البيان مملوك للمستند (لا يُعكس من دفتر اليومية)،
والقفل موحّد (شحنة ← بيان) في الترحيل والإلغاء، والبيان المعكوس لا
يُحمّل رسمًا في التكلفة الواقعة.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from accounting.models import JournalEntry, JournalLine
from accounting.services import reverse_journal
from core.models import Period
from core.services import create_fiscal_year
from foreigntrade.models import CustomsDeclaration
from foreigntrade.services import cancel_shipment, post_customs_declaration

from .tests import TradeBase


def _balance(company, account_id):
    row = JournalLine.objects.filter(entry__company=company, account_id=account_id).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))


class CancelShipmentWithPostedDeclarationTests(TradeBase):
    def setUp(self):
        super().setUp()
        create_fiscal_year(self.company, 2026)

    def _posted_declaration(self, shipment, date):
        declaration = CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_no="CUS-CANCEL-1",
            customs_office="الإسكندرية",
            declaration_date=date,
            duty_amount=Decimal("500"),
            paid_duty=Decimal("300"),
            vat_amount=Decimal("1000"),
            paid_vat=Decimal("1000"),
        )
        return post_customs_declaration(declaration.pk, company=self.company, actor=self.admin)

    def _close_month(self, month):
        Period.objects.filter(fiscal_year__company=self.company, start_date__month=month).update(is_closed=True)

    def test_cancel_reverses_declaration_journal(self):
        shipment = self.make_shipment()
        declaration = self._posted_declaration(shipment, datetime.date(2026, 11, 10))
        entry = declaration.journal_entry
        self.assertIsNotNone(entry)
        accounts = {line.account_id for line in entry.lines.all()}
        self.assertTrue(any(_balance(self.company, account) != 0 for account in accounts))

        cancelled = cancel_shipment(shipment.pk, company=self.company, actor=self.admin)

        self.assertEqual(cancelled.status, "CANCELLED")
        declaration.refresh_from_db()
        self.assertEqual(declaration.status, CustomsDeclaration.Status.REVERSED)
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        for account in accounts:
            self.assertEqual(_balance(self.company, account), Decimal("0"))

    def test_closed_original_period_does_not_block_cancel(self):
        shipment = self.make_shipment()
        declaration = self._posted_declaration(shipment, datetime.date(2026, 11, 10))
        entry = declaration.journal_entry
        self._close_month(11)

        cancelled = cancel_shipment(shipment.pk, company=self.company, actor=self.admin)

        self.assertEqual(cancelled.status, "CANCELLED")
        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        reversal = JournalEntry.objects.filter(reversal_of=entry).first()
        self.assertIsNotNone(reversal)
        # العكس وقع في فترة اليوم لا في نوفمبر المقفل.
        self.assertNotEqual(reversal.entry_date.month, 11)

    def test_closed_reversal_period_blocks_cancel(self):
        shipment = self.make_shipment()
        declaration = self._posted_declaration(shipment, datetime.date(2026, 11, 10))
        today = timezone.localdate()
        self._close_month(today.month)

        with self.assertRaisesMessage(ValueError, "مقفلة"):
            cancel_shipment(shipment.pk, company=self.company, actor=self.admin)

        shipment.refresh_from_db()
        self.assertNotEqual(shipment.status, "CANCELLED")
        declaration.refresh_from_db()
        self.assertEqual(declaration.status, CustomsDeclaration.Status.POSTED)

    def test_declaration_journal_cannot_be_reversed_from_general_ledger(self):
        shipment = self.make_shipment()
        declaration = self._posted_declaration(shipment, datetime.date(2026, 11, 10))
        with self.assertRaisesMessage(ValueError, "مستندًا"):
            reverse_journal(declaration.journal_entry, created_by=self.admin)

    def test_draft_declaration_shows_duty_in_preview(self):
        """معاينة التكلفة تعرض رسم المسودة كما كانت — بلا قيد فعلي."""
        shipment = self.make_shipment()
        CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_no="CUS-DRAFT-1",
            declaration_date=datetime.date(2026, 11, 10),
            duty_amount=Decimal("500"),
            paid_duty=Decimal("0"),
            vat_amount=Decimal("1000"),
        )
        shipment = type(shipment).objects.get(pk=shipment.pk)
        self.assertEqual(shipment.customs_duty, Decimal("500"))
        self.assertEqual(shipment.landed_total, shipment.goods_value + shipment.costs_total + Decimal("500"))
        # ولا قيد على المسودة: البيان لم يُرحّل.
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="foreigntrade_customs").exists())

    def test_receipt_with_draft_declaration_is_still_refused(self):
        from foreigntrade.services import receive_shipment

        shipment = self.make_shipment()
        CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_no="CUS-DRAFT-2",
            declaration_date=datetime.date(2026, 11, 10),
            duty_amount=Decimal("500"),
            vat_amount=Decimal("0"),
        )
        with self.assertRaises(ValueError):
            receive_shipment(shipment.pk, company=self.company, actor=self.admin)

    def test_reversed_declaration_no_longer_loads_customs_duty(self):
        shipment = self.make_shipment()
        self._posted_declaration(shipment, datetime.date(2026, 11, 10))
        shipment.refresh_from_db()
        self.assertEqual(shipment.customs_duty, Decimal("500"))
        cancel_shipment(shipment.pk, company=self.company, actor=self.admin)
        shipment = type(shipment).objects.get(pk=shipment.pk)
        self.assertEqual(shipment.customs_duty, Decimal("0"))

    def test_cancel_does_not_touch_other_journals_on_the_same_accounts(self):
        """قيد آخر على نفس الحسابات (استلام/استحقاق) يبقى كما هو بعد العكس."""
        from accounting.services import get_or_create_account, post_journal

        shipment = self.make_shipment()
        declaration = self._posted_declaration(shipment, datetime.date(2026, 11, 10))
        self.assertIsNotNone(declaration.journal_entry)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 11, 20),
            description="استحقاق مستقل",
            lines=[
                {
                    "account": get_or_create_account(self.company, "5990"),
                    "debit": Decimal("100"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(self.company, "2120"),
                    "debit": Decimal("0"),
                    "credit": Decimal("100"),
                },
            ],
            created_by=self.admin,
        )

        def by_code(code):
            account = get_or_create_account(self.company, code)
            return _balance(self.company, account.pk)

        before_difference = by_code("5990")
        before_accrued = by_code("2120")

        cancel_shipment(shipment.pk, company=self.company, actor=self.admin)

        # أثر البيان وحده اختفى: فرق الرسم 200 والاستحقاق 1,200 راحوا،
        # وقيد الاستحقاق المستقل (100) باقٍ كما هو.
        self.assertEqual(by_code("5990"), before_difference - Decimal("200"))
        self.assertEqual(by_code("2120"), before_accrued + Decimal("1200"))
