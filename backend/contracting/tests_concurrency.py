"""RISK-012/014: تحصيل واعتماد مستخلصات متزامنة لا تتجاوز المستحق/البند."""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase

from accounting.services import get_account
from contracting.models import BOQItem, BillingCollection, BillingLine, Contract, ProgressBilling, Project
from contracting.services import approve_billing, billing_collected, collect_billing
from contracting.tests import make_company
from partners.services import create_customer_with_opening
from treasury.models import TreasuryAccount


def run_concurrent(fn, count=2):
    results = []

    def worker():
        try:
            results.append(("ok", fn()))
        except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
            results.append(("err", str(exc)))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


class ContractingConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.project = Project.objects.create(
            company=self.company, name="مشروع", client=self.customer, status=Project.Status.ACTIVE
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            retention_rate=Decimal("0"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="خرسانة",
            unit="م3",
            quantity=Decimal("100"),
            unit_price=Decimal("1000"),
        )

    def _billing(self, number, qty):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=datetime.date.today(),
            retention_rate=Decimal("0"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=Decimal(qty), unit_price=Decimal("1000")
        )
        return billing

    def test_concurrent_collections_reject_excess(self):
        billing = self._billing("PB-1", "10")  # صافي 10000
        approve_billing(billing.pk, actor=self.user)

        def collect():
            return collect_billing(
                company=self.company,
                branch=self.branch,
                billing=ProgressBilling.objects.get(pk=billing.pk),
                treasury_account=self.cash,
                collection_date=datetime.date.today(),
                amount=Decimal("8000"),
                user=self.user,
            ).pk

        results = run_concurrent(collect)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(billing_collected(billing), Decimal("8000.00"))
        self.assertEqual(BillingCollection.objects.filter(billing=billing).count(), 1)

    def test_concurrent_approvals_same_boq_reject_excess(self):
        first = self._billing("PB-A", "60")
        second = self._billing("PB-B", "60")
        ids = iter([first.pk, second.pk])
        lock = threading.Lock()

        def approve():
            with lock:
                billing_id = next(ids)
            return approve_billing(billing_id, actor=self.user).pk

        results = run_concurrent(approve)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        approved = ProgressBilling.objects.filter(status=ProgressBilling.Status.APPROVED)
        self.assertEqual(approved.count(), 1)

    def _billing_lines(self, number, quantities):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=datetime.date.today(),
            retention_rate=Decimal("0"),
        )
        for qty in quantities:
            BillingLine.objects.create(
                billing=billing, boq_item=self.boq, executed_quantity=Decimal(qty), unit_price=Decimal("1000")
            )
        return billing

    def test_duplicate_boq_lines_aggregated_rejected(self):
        billing = self._billing_lines("PB-DUP", ["60", "60"])
        with self.assertRaisesMessage(ValueError, "تتجاوز كمية المقايسة"):
            approve_billing(billing.pk, actor=self.user)
        billing.refresh_from_db()
        self.assertNotEqual(billing.status, ProgressBilling.Status.APPROVED)

    def test_duplicate_boq_lines_within_quantity_accepted(self):
        billing = self._billing_lines("PB-OK", ["40", "60"])
        approve_billing(billing.pk, actor=self.user)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(billing.amount, Decimal("100000.00"))

    def test_duplicate_boq_lines_count_prior_billings(self):
        approve_billing(self._billing("PB-PRIOR", "50").pk, actor=self.user)
        billing = self._billing_lines("PB-DUP2", ["30", "30"])
        with self.assertRaisesMessage(ValueError, "تتجاوز كمية المقايسة"):
            approve_billing(billing.pk, actor=self.user)
