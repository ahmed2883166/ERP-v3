"""اختبارات إصلاحات CB-01..09 (الخزينة والعمليات النقدية)."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from approvals.models import FinancialApprovalRequest
from approvals.services import create_approval_request
from cheques.models import Cheque
from cheques.services import clear_cheque, create_cheque
from core.models import Branch, Currency, User
from hr.models import Employee
from modules.tests import make_company
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles
from petty_cash.services import add_expense, close_fund, create_fund, reverse_expense
from reconciliation.services import book_balance, create_reconciliation, import_statement_csv, preview_statement_import
from treasury.models import TreasuryAccount, TreasuryTransfer
from treasury.models import TreasuryTransaction
from treasury.services import (
    create_treasury_transfer_draft,
    post_treasury_transaction,
    post_existing_treasury_transfer,
    post_treasury_opening,
    post_treasury_transfer,
)


class CbFixesTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ب")
        self.today = datetime.date.today()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك أ",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        self.other_bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك ب",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.other_branch,
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("10000"),
        )
        self.other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.other_branch,
            current_balance=Decimal("10000"),
        )
        roles = seed_default_roles(self.company)
        self.branch_user = User.objects.create_user(
            username="branch_acc",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.branch_user, roles["accountant"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _branch_client(self):
        client = APIClient()
        client.force_authenticate(user=self.branch_user)
        return client

    # CB-01
    def test_cb01_book_balance_not_double_opening(self):
        post_treasury_opening(self.bank, user=self.user, entry_date=self.today)
        self.assertEqual(book_balance(self.company, self.bank, self.today), Decimal("1000"))

    # CB-02: stale full save simulated via API after clear -> 400, stays CLEARED
    def test_cb02_patch_after_clear_rejected(self):
        customer = Customer.objects.create(company=self.company, name="عميل", opening_balance=Decimal("5000"))
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-CB2",
            bank_name="بنك",
            amount=Decimal("100"),
            issue_date=self.today,
            due_date=self.today,
            customer=customer,
            treasury_account=self.bank,
            created_by=self.user,
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        res = self.client.patch(f"/api/cheques/cheques/{cheque.pk}/", {"notes": "x"}, format="json")
        self.assertEqual(res.status_code, 400)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

    # CB-03: branch user cannot use other branch treasury in 4 modules
    def test_cb03_branch_scope_treasury_paths(self):
        client = self._branch_client()
        customer = Customer.objects.create(company=self.company, name="عميل2", opening_balance=Decimal("5000"))
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="CH-CB3",
            bank_name="بنك",
            amount=Decimal("100"),
            issue_date=self.today,
            due_date=self.today,
            customer=customer,
            treasury_account=self.bank,
            created_by=self.user,
        )
        res = client.post(
            f"/api/cheques/cheques/{cheque.pk}/clear/",
            {"treasury_account": self.other_bank.pk},
            format="json",
        )
        self.assertEqual(res.status_code, 400)

        from cash_commitments.models import CashCommitment
        from cash_commitments.services import create_commitment

        commitment = create_commitment(
            company=self.company,
            type=CashCommitment.Type.OTHER,
            title="التزام",
            description="",
            amount=Decimal("100"),
            currency=Currency.objects.get(code="EGP"),
            exchange_rate=Decimal("1"),
            due_date=self.today,
            payable_account=get_account(self.company, "2200"),
            created_by=self.user,
        )
        res = client.post(
            f"/api/cash_commitments/commitments/{commitment.pk}/pay/",
            {"amount": "100", "treasury_account": self.other_cash.pk, "payment_date": str(self.today)},
            format="json",
        )
        self.assertEqual(res.status_code, 400)

        employee = Employee.objects.create(
            company=self.company,
            code="E-CB3",
            full_name_ar="موظف",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        res = client.post(
            "/api/custody/custodies/",
            {
                "employee": employee.pk,
                "amount": "100",
                "purpose": "عهدة",
                "treasury_account": self.other_cash.pk,
                "issue_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400)

        res = client.post(
            "/api/petty_cash/funds/",
            {
                "name": "صندوق",
                "code": "PC-CB3",
                "custodian": employee.pk,
                "approved_amount": "1000",
                "initial_funding_amount": "100",
                "funding_treasury_account": self.other_cash.pk,
                "funding_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400)

    # CB-04 + CB-08 delete
    def test_cb04_delete_account_with_opening_journal_rejected(self):
        post_treasury_opening(self.bank, user=self.user, entry_date=self.today)
        res = self.client.delete(f"/api/treasury/accounts/{self.bank.pk}/")
        self.assertEqual(res.status_code, 400)
        self.assertTrue(TreasuryAccount.objects.filter(pk=self.bank.pk).exists())

    # CB-05 approval gate on draft transfer
    def test_cb05_transfer_approval_gate(self):
        draft = create_treasury_transfer_draft(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("300"),
            transfer_date=self.today,
            created_by=self.user,
        )
        create_approval_request(
            self.company,
            doc_type=FinancialApprovalRequest.DocType.TREASURY_TRANSFER,
            document_id=draft.pk,
            user=self.user,
            reason="اعتماد تحويل",
        )
        with self.assertRaises(ValueError):
            post_existing_treasury_transfer(draft, created_by=self.user)
        draft.refresh_from_db()
        self.assertEqual(draft.status, TreasuryTransfer.Status.DRAFT)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("10000"))

    # CB-06 identical no-reference rows in one file both import
    def test_cb06_import_no_reference_duplicates_kept(self):
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.today.year,
            month=self.today.month,
            statement_balance=Decimal("0"),
            created_by=self.user,
        )
        csv_text = f"date,description,amount,reference\n{self.today},رسوم,-10,\n{self.today},رسوم,-10,\n"
        mapping = {"date": "date", "description": "description", "amount": "amount", "reference": "reference"}
        preview = preview_statement_import(recon, csv_text, mapping=mapping)
        self.assertEqual(preview["duplicate_rows"], 0)
        result = import_statement_csv(recon, csv_text, mapping=mapping, user=self.user)
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["skipped_duplicates"], 0)

    # CB-07 reverse expense of closed fund rejected
    def test_cb07_reverse_expense_closed_fund_rejected(self):
        employee = Employee.objects.create(
            company=self.company,
            code="E-CB7",
            full_name_ar="أمين",
            branch=self.branch,
            hire_date=self.today,
            basic_salary=Decimal("1000"),
            currency=self.company.currency,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("10000"),
            transaction_date=self.today,
            created_by=self.user,
        )
        fund = create_fund(
            company=self.company,
            name="صندوق CB7",
            code="PC-CB7",
            custodian=employee,
            approved_amount=Decimal("1000"),
            initial_funding_amount=Decimal("1000"),
            funding_treasury_account=self.cash,
            funding_date=self.today,
            created_by=self.user,
        )
        expense = add_expense(
            fund,
            expense_account=get_account(self.company, "6000"),
            amount=Decimal("100"),
            description="مصروف",
            receipt_ref="R1",
            expense_date=self.today,
            created_by=self.user,
        )
        close_fund(fund, treasury_account=self.cash, created_by=self.user)
        with self.assertRaises(ValidationError):
            reverse_expense(expense.pk, actor=self.user)

    # CB-08 bad amount / missing date -> 400 not 500
    def test_cb08_bad_input_400(self):
        res = self.client.post(
            "/api/treasury/transactions/",
            {
                "treasury_account": self.cash.pk,
                "kind": "RECEIPT",
                "amount": "abc",
                "transaction_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.post(
            "/api/treasury/transactions/",
            {"treasury_account": self.cash.pk, "kind": "RECEIPT", "amount": "100"},
            format="json",
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.post(
            "/api/treasury/transfers/",
            {
                "from_account": self.cash.pk,
                "to_account": self.bank.pk,
                "amount": "abc",
                "transfer_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(res.status_code, 400)

    # CB-09 inactive checked on locked row (stale active object)
    def test_cb09_inactive_locked_account_rejected(self):
        stale = TreasuryAccount.objects.get(pk=self.cash.pk)
        TreasuryAccount.objects.filter(pk=self.cash.pk).update(is_active=False)
        with self.assertRaises(ValueError):
            post_treasury_transfer(
                company=self.company,
                from_account=stale,
                to_account=self.bank,
                amount=Decimal("100"),
                transfer_date=self.today,
                created_by=self.user,
            )
        self.assertFalse(TreasuryTransfer.objects.filter(company=self.company, status="POSTED").exists())
