"""اختبارات بحث وفلترة قوائم الشيكات (?search= و ?status= و ?date_from/?date_to=)."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import create_cheque
from modules.tests import make_company
from partners.models import Customer, Supplier
from treasury.models import TreasuryAccount


class ChequeSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.qs = f"?company={cls.company.pk}"
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل أ", opening_balance=Decimal("5000"))
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورّد ب", opening_balance=Decimal("0"))
        cls.today = datetime.date.today()
        cls.ch1 = create_cheque(
            company=cls.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-101",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=cls.today,
            due_date=cls.today + datetime.timedelta(days=10),
            customer=cls.customer,
            treasury_account=cls.bank,
            created_by=cls.user,
        )
        cls.ch2 = create_cheque(
            company=cls.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="CH-202",
            bank_name="البنك الأهلي",
            amount=Decimal("2000"),
            issue_date=cls.today,
            due_date=cls.today + datetime.timedelta(days=40),
            supplier=cls.supplier,
            treasury_account=cls.bank,
            created_by=cls.user,
        )
        cls.ch3 = create_cheque(
            company=cls.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-303",
            bank_name="بنك مصر",
            amount=Decimal("3000"),
            issue_date=cls.today,
            due_date=cls.today + datetime.timedelta(days=70),
            customer=cls.customer,
            treasury_account=cls.bank,
            created_by=cls.user,
        )
        # حالة مختلفة لاختبار فلتر الحالة (تجهيز بيانات فقط).
        Cheque.objects.filter(pk=cls.ch3.pk).update(status=Cheque.Status.CLEARED)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _list(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    def _numbers(self, rows):
        return {r["cheque_number"] for r in rows}

    def test_search_by_cheque_number(self):
        rows = self._list(f"/api/cheques/cheques/{self.qs}&search=CH-202")
        self.assertEqual(self._numbers(rows), {"CH-202"})

    def test_search_by_bank_name(self):
        rows = self._list(f"/api/cheques/cheques/{self.qs}&search=بنك مصر")
        self.assertEqual(self._numbers(rows), {"CH-101", "CH-303"})

    def test_search_by_partner_name(self):
        rows = self._list(f"/api/cheques/cheques/{self.qs}&search=مورّد ب")
        self.assertEqual(self._numbers(rows), {"CH-202"})
        rows = self._list(f"/api/cheques/cheques/{self.qs}&search=عميل أ")
        self.assertEqual(self._numbers(rows), {"CH-101", "CH-303"})

    def test_status_filter(self):
        rows = self._list(f"/api/cheques/cheques/{self.qs}&status=CLEARED")
        self.assertEqual(self._numbers(rows), {"CH-303"})
        rows = self._list(f"/api/cheques/cheques/{self.qs}&status=PENDING")
        self.assertEqual(self._numbers(rows), {"CH-101", "CH-202"})

    def test_due_date_range(self):
        date_from = self.today + datetime.timedelta(days=30)
        date_to = self.today + datetime.timedelta(days=50)
        rows = self._list(f"/api/cheques/cheques/{self.qs}&date_from={date_from}&date_to={date_to}")
        self.assertEqual(self._numbers(rows), {"CH-202"})
        rows = self._list(f"/api/cheques/cheques/{self.qs}&date_from={self.today + datetime.timedelta(days=60)}")
        self.assertEqual(self._numbers(rows), {"CH-303"})

    def test_combined_search_status_dates(self):
        date_from = self.today + datetime.timedelta(days=1)
        date_to = self.today + datetime.timedelta(days=20)
        rows = self._list(
            f"/api/cheques/cheques/{self.qs}&search=بنك مصر&status=PENDING&date_from={date_from}&date_to={date_to}"
        )
        self.assertEqual(self._numbers(rows), {"CH-101"})

    def test_search_empty(self):
        rows = self._list(f"/api/cheques/cheques/{self.qs}&search=ZZZNOTFOUND")
        self.assertEqual(rows, [])

    def test_existing_kind_filter_still_works(self):
        rows = self._list(f"/api/cheques/cheques/{self.qs}&kind=ISSUED")
        self.assertEqual(self._numbers(rows), {"CH-202"})
