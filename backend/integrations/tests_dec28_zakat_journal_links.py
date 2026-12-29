"""«القيد يبان من الشاشة» — إقرار الزكاة (٢٨ ديسمبر ٢٠٢٦).

الإقرار بيرحّل قيدين: استحقاق عند الاعتماد (`zakat_return`) وقيد سداد عند
الدفع (`zakat_payment`). الشاشة كانت بتعرض الحالة والمبلغ بس، فمفيش طريق
من الإقرار لقيده. الـserializer بقى بيرجّع رقم القيدين، والتست بيثبت إن
الرقمين راجعين في رد الـAPI اللي الشاشة بتقرأ منه.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, post_journal
from django.test import TestCase
from integrations.models import ZakatReturn
from integrations.services import approve_zakat, compute_zakat, pay_zakat
from integrations.tests import make_company
from rest_framework.test import APIClient
from treasury.models import TreasuryAccount


class ZakatJournalVisibilityTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("100000"),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 2),
            description="رأس المال",
            lines=[
                {"account": get_account(self.company, "1010"), "debit": Decimal("100000")},
                {"account": get_account(self.company, "3000"), "credit": Decimal("100000")},
            ],
            created_by=self.user,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _approved_return(self):
        obj = ZakatReturn.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 11, 30),
            equity=Decimal("100000"),
            long_term_liabilities=Decimal("0"),
            provisions=Decimal("0"),
            fixed_assets=Decimal("0"),
            long_term_investments=Decimal("0"),
            created_by=self.user,
        )
        compute_zakat(obj)
        obj.save()
        approve_zakat(obj, user=self.approver)
        obj.refresh_from_db()
        return obj

    def _row(self, obj):
        resp = self.client.get(f"/api/integrations/zakat-returns/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        return next(r for r in rows if r["id"] == obj.pk)

    def test_accrual_journal_number_is_returned(self):
        obj = self._approved_return()
        self.assertIsNotNone(obj.journal_entry_id)
        row = self._row(obj)
        self.assertEqual(row["journal_entry"], obj.journal_entry_id)
        self.assertEqual(row["journal_number"], obj.journal_entry.number)

    def test_payment_journal_number_is_returned(self):
        obj = self._approved_return()
        pay_zakat(obj, self.bank, user=self.user, amount=Decimal("1000"))
        obj.refresh_from_db()
        self.assertIsNotNone(obj.payment_entry_id)
        row = self._row(obj)
        self.assertEqual(row["payment_entry"], obj.payment_entry_id)
        self.assertEqual(row["payment_journal_number"], obj.payment_entry.number)

    def test_draft_return_has_no_journal_numbers(self):
        obj = ZakatReturn.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            period_end=datetime.date(2026, 11, 30),
            equity=Decimal("100000"),
            long_term_liabilities=Decimal("0"),
            provisions=Decimal("0"),
            fixed_assets=Decimal("0"),
            long_term_investments=Decimal("0"),
            created_by=self.user,
        )
        row = self._row(obj)
        self.assertIsNone(row["journal_entry"])
        self.assertIsNone(row["journal_number"])
        self.assertIsNone(row["payment_entry"])
        self.assertIsNone(row["payment_journal_number"])
