"""PARTNER-HIST-01 — تعديل الرصيد الافتتاحي لا يفسد كشوف الفترات السابقة.

عميل/مورّد رصيده الافتتاحي 5,000 عُدّل إلى 8,000 بقيد في ديسمبر:
كشف نوفمبر يبدأ بـ5,000 ويُغلق عليها بلا حركات، وكشف ديسمبر يبدأ
بـ5,000 ويعرض حركة تعديل +3,000 بتاريخ قيدها ويُغلق على 8,000.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from partners.services import (
    adjust_customer_opening_balance,
    adjust_supplier_opening_balance,
    create_customer_with_opening,
    create_supplier_with_opening,
)
from purchasing.tests import make_company
from reports.services import partner_statement


class PartnerStatementOpeningHistoryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = datetime.date.today().year
        self.october = datetime.date(self.year, 10, 1)
        self.nov_from = datetime.date(self.year, 11, 1)
        self.nov_to = datetime.date(self.year, 11, 30)
        self.dec_from = datetime.date(self.year, 12, 1)
        self.dec_to = datetime.date(self.year, 12, 31)
        self.adj_date = datetime.date(self.year, 12, 15)

    def _backdate(self, source_type, partner, entry_date):
        JournalEntry.objects.filter(company=self.company, source_type=source_type, source_id=str(partner.pk)).update(
            entry_date=entry_date
        )

    def _assert_history(self, partner_type, partner):
        november = partner_statement(self.company, partner_type, partner, self.nov_from, self.nov_to)
        self.assertEqual(Decimal(november["opening_balance"]), Decimal("5000.00"))
        # الرصيد الافتتاحي سطر ظاهر أول الكشف (من #720)، فشهر بلا حركات
        # بيبقى فيه سطر واحد: «رصيد ما قبل الفترة».
        self.assertEqual([row["doc_type"] for row in november["lines"]], ["رصيد ما قبل الفترة"])
        self.assertEqual(Decimal(november["closing_balance"]), Decimal("5000.00"))

        december = partner_statement(self.company, partner_type, partner, self.dec_from, self.dec_to)
        self.assertEqual(Decimal(december["opening_balance"]), Decimal("5000.00"))
        self.assertEqual([row["doc_type"] for row in december["lines"]], ["رصيد ما قبل الفترة", "تعديل رصيد افتتاحي"])
        line = december["lines"][1]
        self.assertEqual(line["date"], str(self.adj_date))
        self.assertEqual(line["doc_type"], "تعديل رصيد افتتاحي")
        if partner_type == "customer":
            self.assertEqual(Decimal(line["debit"]), Decimal("3000.00"))
            self.assertEqual(Decimal(line["credit"]), Decimal("0.00"))
        else:
            self.assertEqual(Decimal(line["debit"]), Decimal("0.00"))
            self.assertEqual(Decimal(line["credit"]), Decimal("3000.00"))
        self.assertEqual(Decimal(line["balance"]), Decimal("8000.00"))
        self.assertEqual(Decimal(december["closing_balance"]), Decimal("8000.00"))

    def test_customer_opening_adjustment_history(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل تاريخي", opening_balance=Decimal("5000")
        )
        self._backdate("customer_opening", customer, self.october)
        adjust_customer_opening_balance(customer=customer, new_opening_balance=Decimal("8000"), reason="تصحيح")
        self._backdate("customer_opening_adjustment", customer, self.adj_date)
        customer.refresh_from_db()
        self.assertEqual(customer.opening_balance, Decimal("8000.00"))
        self._assert_history("customer", customer)

    def test_supplier_opening_adjustment_history(self):
        supplier = create_supplier_with_opening(
            company=self.company, name="مورّد تاريخي", opening_balance=Decimal("5000")
        )
        self._backdate("supplier_opening", supplier, self.october)
        adjust_supplier_opening_balance(supplier=supplier, new_opening_balance=Decimal("8000"), reason="تصحيح")
        self._backdate("supplier_opening_adjustment", supplier, self.adj_date)
        supplier.refresh_from_db()
        self.assertEqual(supplier.opening_balance, Decimal("8000.00"))
        self._assert_history("supplier", supplier)
