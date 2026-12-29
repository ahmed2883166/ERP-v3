"""تعجيل سداد أقساط العربية: سياسة الشركة (غرامة أو خصم) على المتبقي.

السياسة على مستوى الشركة، تُحسب على الأقساط المتبقية، وتُرحَّل في قيد
منفصل بحساب واضح، وتُقفل الجدول وتُظهر في شاشة العقد وكشف العميل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines
from cartrade.models import VehicleEarlySettlement, VehicleInstallmentPlan
from cartrade.services import (
    create_installment_plan,
    early_settlement_policy,
    early_settlement_quote,
    pay_installment,
    sell_vehicle,
    settle_early,
)
from cartrade.tests_cartrade import CartradeTests
from modules.services import activate_module
from treasury.models import TreasuryAccount


class EarlySettlementTests(TestCase):
    vehicle = CartradeTests.vehicle

    def setUp(self):  # noqa: N802 - نفس اسم unittest
        CartradeTests.setUp(self)
        # مسارات الـAPI محجوبة بموديول «تجارة السيارات»؛ تفعيله شرط لبلوغها
        # (نفس ما تفعله تستات شاشة الأقساط: tests_dec26_installments_screen).
        activate_module(self.company, "cartrade")

    def _sold_on_credit(self, chassis="ES-1", price="1000000"):
        v = self.vehicle(chassis)
        v = sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal(price),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )
        invoice = v.sale_invoice_line.invoice
        invoice.refresh_from_db()
        return v, invoice

    def _plan(self, invoice, **kwargs):
        params = {"installments_count": 2, "first_due_date": datetime.date(2026, 2, 1)}
        params.update(kwargs)
        return create_installment_plan(invoice, user=self.user, **params)

    def _policy(self, mode, rate):
        policy = early_settlement_policy(self.company)
        policy.mode = mode
        policy.rate = Decimal(rate)
        policy.save()
        return policy

    def _balance(self, code="1100"):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _cash(self):
        return TreasuryAccount.objects.get(pk=self.cash.pk).current_balance

    def test_discount_is_a_share_of_the_remaining_interest_only(self):
        _v, invoice = self._sold_on_credit()
        plan = self._plan(invoice, finance_charge=Decimal("100000"), interest_method="FLAT")
        self._policy("DISCOUNT", "20")

        quote = early_settlement_quote(plan)

        self.assertEqual(Decimal(quote["remaining_principal"]), Decimal("1140000"))
        self.assertEqual(Decimal(quote["remaining_interest"]), Decimal("100000"))
        self.assertEqual(Decimal(quote["discount_amount"]), Decimal("20000"))
        self.assertEqual(Decimal(quote["charged_interest"]), Decimal("80000"))
        self.assertEqual(Decimal(quote["total_due"]), Decimal("1220000"))
        self.assertEqual(quote["discount_account_code"], "4235")

    def test_penalty_is_a_share_of_the_remaining_principal(self):
        _v, invoice = self._sold_on_credit(chassis="ES-2")
        plan = self._plan(invoice, finance_charge=Decimal("100000"), interest_method="FLAT")
        self._policy("PENALTY", "5")

        quote = early_settlement_quote(plan)

        self.assertEqual(Decimal(quote["penalty_amount"]), Decimal("57000"))
        self.assertEqual(Decimal(quote["discount_amount"]), Decimal("0"))
        self.assertEqual(Decimal(quote["total_due"]), Decimal("1297000"))
        self.assertEqual(quote["penalty_account_code"], "4240")

    def test_quote_ignores_paid_installments(self):
        _v, invoice = self._sold_on_credit(chassis="ES-3")
        plan = self._plan(invoice)
        first = plan.installments.order_by("sequence").first()
        pay_installment(first, treasury_account=self.cash, payment_date=datetime.date(2026, 2, 5), user=self.user)
        self._policy("DISCOUNT", "10")

        quote = early_settlement_quote(plan)

        self.assertEqual(Decimal(quote["remaining_principal"]), Decimal("570000"))
        self.assertEqual(quote["remaining_installments"], 1)

    def test_discount_settlement_closes_the_plan_and_clears_the_receivable(self):
        _v, invoice = self._sold_on_credit(chassis="ES-4")
        plan = self._plan(invoice, finance_charge=Decimal("100000"), interest_method="FLAT")
        self._policy("DISCOUNT", "20")
        before_cash = self._cash()

        doc = settle_early(plan, treasury_account=self.cash, settlement_date=datetime.date(2026, 3, 1), user=self.user)

        plan.refresh_from_db()
        self.assertEqual(plan.status, VehicleInstallmentPlan.Status.CLOSED)
        self.assertEqual(plan.remaining_amount, Decimal("0"))
        self.assertFalse(plan.installments.exclude(status="PAID").exists())
        self.assertEqual(self._balance(), Decimal("0"))
        self.assertEqual(self._cash(), before_cash + Decimal("1220000"))
        # قيد منفصل بحساب واضح: خصم تعجيل السداد مدين 4235 / دائن 1100.
        self.assertIsNotNone(doc.adjustment_entry_id)
        discount_lines = effective_journal_lines(self.company).filter(account__code="4235")
        self.assertEqual(sum((line.debit for line in discount_lines), Decimal("0")), Decimal("20000"))
        self.assertEqual(doc.receipt.amount, Decimal("1140000"))
        self.assertEqual(doc.interest_txn.amount, Decimal("80000"))
        self.assertEqual(VehicleEarlySettlement.objects.filter(plan=plan).count(), 1)

    def test_penalty_settlement_books_the_penalty_as_its_own_income(self):
        _v, invoice = self._sold_on_credit(chassis="ES-5")
        plan = self._plan(invoice, finance_charge=Decimal("100000"), interest_method="FLAT")
        self._policy("PENALTY", "5")
        before_cash = self._cash()

        doc = settle_early(plan, treasury_account=self.cash, settlement_date=datetime.date(2026, 3, 1), user=self.user)

        self.assertEqual(self._balance(), Decimal("0"))
        self.assertEqual(self._cash(), before_cash + Decimal("1297000"))
        penalty_lines = effective_journal_lines(self.company).filter(account__code="4240")
        self.assertEqual(sum((line.credit for line in penalty_lines), Decimal("0")), Decimal("57000"))
        self.assertEqual(doc.penalty_txn.amount, Decimal("57000"))
        self.assertIsNotNone(doc.adjustment_entry_id)

    def test_no_policy_closes_the_plan_without_an_adjustment_entry(self):
        _v, invoice = self._sold_on_credit(chassis="ES-6")
        plan = self._plan(invoice)

        doc = settle_early(plan, treasury_account=self.cash, settlement_date=datetime.date(2026, 3, 1), user=self.user)

        plan.refresh_from_db()
        self.assertEqual(plan.status, VehicleInstallmentPlan.Status.CLOSED)
        self.assertIsNone(doc.adjustment_entry_id)
        self.assertEqual(self._balance(), Decimal("0"))

    def test_settlement_cannot_repeat_and_rejects_a_closed_plan(self):
        _v, invoice = self._sold_on_credit(chassis="ES-7")
        plan = self._plan(invoice)
        settle_early(plan, treasury_account=self.cash, settlement_date=datetime.date(2026, 3, 1), user=self.user)

        with self.assertRaisesMessage(ValueError, "الجدول مسدد بالكامل"):
            settle_early(plan, treasury_account=self.cash, settlement_date=datetime.date(2026, 3, 2), user=self.user)

    def test_policy_and_settlement_endpoints(self):
        _v, invoice = self._sold_on_credit(chassis="ES-8")
        plan = self._plan(invoice, finance_charge=Decimal("100000"), interest_method="FLAT")
        client = APIClient()
        client.force_authenticate(user=self.user)

        response = client.patch(
            "/api/cartrade/early-settlement-policy/", {"mode": "DISCOUNT", "rate": "20.0000"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["mode"], "DISCOUNT")

        preview = client.get(f"/api/cartrade/plans/{plan.pk}/early-settlement-preview/")
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual(Decimal(preview.json()["discount_amount"]), Decimal("20000"))

        settled = client.post(
            f"/api/cartrade/plans/{plan.pk}/early-settlement/",
            {"treasury_account": self.cash.pk, "settlement_date": "2026-03-01"},
            format="json",
        )
        self.assertEqual(settled.status_code, 201, settled.content)
        self.assertEqual(Decimal(settled.json()["total_paid"]), Decimal("1220000"))
        plan.refresh_from_db()
        self.assertEqual(plan.status, VehicleInstallmentPlan.Status.CLOSED)
