"""جديد2: تعديل مبلغ/طرف/استحقاق شيك مؤجل مرحّل — واردًا وصادرًا."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import accounting_settings, get_account
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.models import Customer, Supplier
from treasury.models import TreasuryAccount

from .models import Cheque
from .services import assert_amount_edit_allowed, assert_post_dated_terms_edit_allowed, create_cheque


class PostDatedTermsEditTests(TestCase):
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
            name="بنك جديد2",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        cls.supplier = Supplier.objects.create(company=cls.company, name="مورّد جديد2", opening_balance=Decimal("10000"))
        cls.customer = Customer.objects.create(company=cls.company, name="عميل جديد2")
        settings_row = accounting_settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])

    def _received(self, number="PD-IN-1"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _issued(self, number="PD-OUT-1"):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal("10000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            supplier=self.supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def test_received_amount_edit_rejected_after_receipt_posted(self):
        cheque = self._received()
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        with self.assertRaises(ValueError):
            assert_amount_edit_allowed(cheque, Decimal("12000"))
        assert_amount_edit_allowed(cheque, Decimal("10000"))  # نفس المبلغ ليس تعديلًا

    def test_terms_edit_rejected_for_received_and_issued(self):
        for cheque in (self._received("PD-IN-2"), self._issued("PD-OUT-2")):
            with self.assertRaises(ValueError):
                assert_post_dated_terms_edit_allowed(cheque, field_label="طرف الشيك")
            with self.assertRaises(ValueError):
                assert_post_dated_terms_edit_allowed(cheque, field_label="تاريخ الاستحقاق")

    def test_api_patch_amount_party_due_rejected(self):
        cheque = self._received("PD-IN-3")
        other = Customer.objects.create(company=self.company, name="عميل آخر")
        client = APIClient()
        client.force_authenticate(user=self.user)
        url = f"/api/cheques/cheques/{cheque.pk}/"
        for payload in (
            {"amount": "12000"},
            {"customer": other.pk},
            {"due_date": str(self.today + datetime.timedelta(days=60))},
        ):
            res = client.patch(url, payload, format="json")
            self.assertEqual(res.status_code, 400, payload)
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("10000.00"))
        self.assertEqual(cheque.customer_id, self.customer.pk)
