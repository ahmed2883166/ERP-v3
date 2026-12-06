"""fixes11 بند 13 — تاريخ سريان الرصيد الافتتاحي في أعمار الذمم.

عميل/مورّد أُنشئ في ديسمبر برصيد افتتاحي 50,000 لا يظهر في تقرير
أعمار بتاريخ 30 يونيو من السنة نفسها، ويظهر كاملًا في تقرير ديسمبر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.models import JournalEntry
from partners.models import Customer
from partners.services import create_customer_with_opening, create_supplier_with_opening
from reports.services import ap_aging, ar_aging
from reports.tests_ap_aging import make_company


class AgingOpeningEffectiveDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        self.december = datetime.date(self.year, 12, 10)
        self.june = datetime.date(self.year, 6, 30)

    def _backdate_opening(self, source_type, partner):
        JournalEntry.objects.filter(company=self.company, source_type=source_type, source_id=str(partner.pk)).update(
            entry_date=self.december
        )
        type(partner).objects.filter(pk=partner.pk).update(
            created_at=timezone.make_aware(datetime.datetime(self.year, 12, 10, 12, 0))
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
        self.assertEqual(december["buckets"]["over_90"], "50000.00")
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
        self.assertEqual(december["buckets"]["over_90"], "50000.00")

    def test_opening_without_journal_falls_back_to_creation_date(self):
        customer = Customer.objects.create(
            company=self.company, name="بلا قيد افتتاحي", opening_balance=Decimal("7000")
        )
        Customer.objects.filter(pk=customer.pk).update(
            created_at=timezone.make_aware(datetime.datetime(self.year, 12, 10, 12, 0))
        )
        self.assertEqual(ar_aging(self.company, self.june)["total"], "0.00")
        self.assertEqual(ar_aging(self.company, datetime.date(self.year, 12, 31))["total"], "7000.00")
