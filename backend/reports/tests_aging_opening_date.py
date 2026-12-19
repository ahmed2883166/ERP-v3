"""fixes11 بند 13 — تاريخ سريان الرصيد الافتتاحي في أعمار الذمم.

عميل/مورّد أُنشئ في ديسمبر برصيد افتتاحي 50,000 لا يظهر في تقرير
أعمار بتاريخ 30 يونيو من السنة نفسها، ويظهر كاملًا في تقرير ديسمبر.
الشريحة: L-034 (١٩ ديسمبر) — العمر من تاريخ سريان الرصيد، لا 90+ دائمًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.models import JournalEntry
from partners.models import Customer
from partners.services import (
    adjust_customer_opening_balance,
    adjust_supplier_opening_balance,
    create_customer_with_opening,
    create_supplier_with_opening,
)
from reports.services import ap_aging, ar_aging, partner_statement
from reports.tests_ap_aging import make_company


class AgingOpeningEffectiveDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        self.december = datetime.date(self.year, 12, 10)
        self.june = datetime.date(self.year, 6, 30)

    def _backdate_opening(self, source_type, partner, when=None):
        when = when or self.december
        JournalEntry.objects.filter(company=self.company, source_type=source_type, source_id=str(partner.pk)).update(
            entry_date=when
        )
        type(partner).objects.filter(pk=partner.pk).update(
            created_at=timezone.make_aware(datetime.datetime(when.year, when.month, when.day, 12, 0))
        )

    def test_customer_opening_hidden_before_effective_date(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل ديسمبر", opening_balance=Decimal("50000")
        )
        self._backdate_opening("customer_opening", customer)

        june = ar_aging(self.company, self.june)
        self.assertEqual(june["total"], "0.00")
        self.assertEqual(june["customers"], [])

        december = ar_aging(self.company, datetime.date(self.year, 12, 31))
        self.assertEqual(december["total"], "50000.00")
        # L-034: العمر من تاريخ سريان الرصيد (10 ديسمبر) لا 90+ دائمًا —
        # 21 يومًا حتى 31 ديسمبر ⇒ شريحة 1–30.
        self.assertEqual(december["buckets"]["1_30"], "50000.00")
        self.assertEqual(december["buckets"]["over_90"], "0.00")
        self.assertEqual(december["customers"][0]["total"], "50000.00")

    def test_supplier_opening_hidden_before_effective_date(self):
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد ديسمبر", opening_balance=Decimal("50000")
        )
        self._backdate_opening("supplier_opening", supplier)

        june = ap_aging(self.company, self.june)
        self.assertEqual(june["total"], "0.00")
        self.assertEqual(june["suppliers"], [])

        december = ap_aging(self.company, datetime.date(self.year, 12, 31))
        self.assertEqual(december["total"], "50000.00")
        # L-034 على الموردين كذلك: العمر من تاريخ السريان (10 ديسمبر) ⇒ 1–30.
        self.assertEqual(december["buckets"]["1_30"], "50000.00")
        self.assertEqual(december["buckets"]["over_90"], "0.00")

    def test_supplier_opening_aged_from_its_effective_date(self):
        """نفس الرصيد بتاريخ سريان قديم (١ مارس) عمره ٣٠٥ يومًا في ٣١ ديسمبر ⇒ 90+."""
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد مارس", opening_balance=Decimal("50000")
        )
        self._backdate_opening("supplier_opening", supplier, when=datetime.date(self.year, 3, 1))

        # قبل تاريخ السريان: غير ظاهر إطلاقًا.
        self.assertEqual(ap_aging(self.company, datetime.date(self.year, 2, 28))["total"], "0.00")

        december = ap_aging(self.company, datetime.date(self.year, 12, 31))
        self.assertEqual(december["total"], "50000.00")
        self.assertEqual(december["buckets"]["over_90"], "50000.00")
        self.assertEqual(december["buckets"]["1_30"], "0.00")

    def test_opening_without_journal_falls_back_to_creation_date(self):
        customer = Customer.objects.create(
            company=self.company, name="بلا قيد افتتاحي", opening_balance=Decimal("7000")
        )
        Customer.objects.filter(pk=customer.pk).update(
            created_at=timezone.make_aware(datetime.datetime(self.year, 12, 10, 12, 0))
        )
        self.assertEqual(ar_aging(self.company, self.june)["total"], "0.00")
        self.assertEqual(ar_aging(self.company, datetime.date(self.year, 12, 31))["total"], "7000.00")


class AgingOpeningAdjustmentHistoryTests(TestCase):
    """تعديل افتتاحي مؤرخ بعد تاريخ التقرير لا يدخل أعمار ذلك
    التاريخ — 10,000 في نوفمبر لا 15,000 بعد تعديل ديسمبر،
    مطابقةً لكشف الشريك."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        self.october = datetime.date(self.year, 10, 1)
        self.november = datetime.date(self.year, 11, 30)
        self.december = datetime.date(self.year, 12, 31)
        self.adj_date = datetime.date(self.year, 12, 15)

    def _backdate(self, source_type, partner, entry_date):
        JournalEntry.objects.filter(company=self.company, source_type=source_type, source_id=str(partner.pk)).update(
            entry_date=entry_date
        )

    def test_customer_december_adjustment_excluded_from_november_aging(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل تعديل لاحق", opening_balance=Decimal("10000")
        )
        self._backdate("customer_opening", customer, self.october)
        adjust_customer_opening_balance(customer=customer, new_opening_balance=Decimal("15000"), reason="تصحيح")
        self._backdate("customer_opening_adjustment", customer, self.adj_date)
        customer.refresh_from_db()
        self.assertEqual(customer.opening_balance, Decimal("15000.00"))

        november = ar_aging(self.company, self.november)
        self.assertEqual(november["total"], "10000.00")
        self.assertEqual(november["customers"][0]["total"], "10000.00")
        statement = partner_statement(
            self.company, "customer", customer, datetime.date(self.year, 11, 1), self.november
        )
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal(november["total"]))

        december = ar_aging(self.company, self.december)
        self.assertEqual(december["total"], "15000.00")

    def test_supplier_december_adjustment_excluded_from_november_aging(self):
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد تعديل لاحق", opening_balance=Decimal("10000")
        )
        self._backdate("supplier_opening", supplier, self.october)
        adjust_supplier_opening_balance(supplier=supplier, new_opening_balance=Decimal("15000"), reason="تصحيح")
        self._backdate("supplier_opening_adjustment", supplier, self.adj_date)

        self.assertEqual(ap_aging(self.company, self.november)["total"], "10000.00")
        self.assertEqual(ap_aging(self.company, self.december)["total"], "15000.00")
