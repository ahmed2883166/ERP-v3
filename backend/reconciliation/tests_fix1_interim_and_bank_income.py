"""جديد4: وسيط المؤجل خارج التسوية بعد الارتداد + ب-5: إيراد بنكي عبر API."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import AccountingSettings
from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import bounce_cheque, create_cheque
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Supplier
from treasury.models import TreasuryAccount

from .services import add_statement_line, book_items, create_reconciliation


class InterimAfterBounceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك جديد4",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورّد جديد4", opening_balance=Decimal("10000"))

    def test_bounced_post_dated_pair_stays_out_of_book_items(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number="PD-BOUNCE-1",
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=40),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        bounce_cheque(cheque, user=self.user, reason="ارتداد قبل الصرف")
        cheque.refresh_from_db()
        self.assertIsNone(cheque.post_dated_issue_payment_id, "الرابط الحي انمسح — الاستبعاد بالمصدر وحده")
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal("0"),
        )
        items = book_items(self.company, self.bank, recon.period_start, recon.period_end)
        self.assertEqual([i for i in items if i["amount"] != 0], [], "الزوج وعكساه لا يعودون بنودًا معلقة")

    def test_bank_income_endpoint_posts_and_matches(self):
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.bank_income_account = get_account(self.company, "4200")
        settings_row.save(update_fields=["bank_income_account"])
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal("100500"),
        )
        line = add_statement_line(
            recon=recon, line_date=self.today, description="فائدة بنكية", amount=Decimal("500")
        )
        client = APIClient()
        client.force_authenticate(user=self.user)
        res = client.post(
            f"/api/reconciliation/reconciliations/{recon.pk}/statement-lines/{line.pk}/bank-income/",
            {},
            format="json",
        )
        self.assertEqual(res.status_code, 201, res.content)
        line.refresh_from_db()
        self.assertIsNotNone(line.matched_entry_id)
