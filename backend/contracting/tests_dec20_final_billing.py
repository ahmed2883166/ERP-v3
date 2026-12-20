"""بند ٦٨ — نوع المستخلص: جزئي/ختامي، وختامي واحد لكل عقد، وبوابة إغلاق.

قبل الإصلاح كان المستخلص بلا نوع: العقد يُنهى على آخر مستخلص جزئي فلا يثبت
أن الأعمال استُخلصت كلها، ولا يمنع النظام مستخلصين ختاميين متعارضين.
"""

import datetime
from decimal import Decimal as D

from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from .models import Contract, ProgressBilling, Project
from .services import assert_contract_finally_billed
from .tests import make_approver, make_company


class FinalBillingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج سكني", status="ACTIVE", budget=D("500000")
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد المقاولة",
            amount=D("100000"),
            retention_rate=D("10"),
            status=Contract.Status.ACTIVE,
            start_date=datetime.date(2026, 1, 1),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _billing(self, kind, status=ProgressBilling.Status.DRAFT, day=datetime.date(2026, 11, 30)):
        return ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=day,
            amount=D("1000"),
            net_amount=D("900"),
            retention_amount=D("100"),
            kind=kind,
            status=status,
        )

    # ————— النوع والقيد —————

    def test_default_kind_is_partial(self):
        billing = ProgressBilling.objects.create(
            company=self.company, project=self.project, billing_date=datetime.date(2026, 11, 30), amount=D("0")
        )
        self.assertEqual(billing.kind, ProgressBilling.Kind.PARTIAL)

    def test_a_second_final_billing_is_refused_by_the_database(self):
        self._billing(ProgressBilling.Kind.FINAL)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._billing(ProgressBilling.Kind.FINAL, day=datetime.date(2026, 12, 15))

    def test_a_reversed_final_billing_does_not_block_its_replacement(self):
        first = self._billing(ProgressBilling.Kind.FINAL)
        first.status = ProgressBilling.Status.REVERSED
        first.save(update_fields=["status"])
        second = self._billing(ProgressBilling.Kind.FINAL, day=datetime.date(2026, 12, 15))
        self.assertIsNotNone(second.pk)

    def test_several_partial_billings_are_allowed(self):
        self._billing(ProgressBilling.Kind.PARTIAL)
        self._billing(ProgressBilling.Kind.PARTIAL, day=datetime.date(2026, 12, 15))
        self.assertEqual(self.contract.billings.count(), 2)

    # ————— بوابة الإغلاق —————

    def test_contract_cannot_be_completed_without_a_final_billing(self):
        self._billing(ProgressBilling.Kind.PARTIAL, status=ProgressBilling.Status.APPROVED)
        with self.assertRaisesMessage(ValueError, "مستخلص ختامي"):
            assert_contract_finally_billed(self.contract)

    def test_contract_can_be_completed_with_an_approved_final_billing(self):
        self._billing(ProgressBilling.Kind.FINAL, status=ProgressBilling.Status.APPROVED)
        self.assertIsNone(assert_contract_finally_billed(self.contract))

    def test_api_refuses_completing_the_contract_without_a_final_billing(self):
        resp = self.client.patch(
            f"/api/contracting/contracts/{self.contract.pk}/", {"status": "COMPLETED"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مستخلص ختامي", str(resp.data))

    def test_api_allows_completing_after_the_final_billing(self):
        self._billing(ProgressBilling.Kind.FINAL, status=ProgressBilling.Status.APPROVED)
        resp = self.client.patch(
            f"/api/contracting/contracts/{self.contract.pk}/", {"status": "COMPLETED"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status, Contract.Status.COMPLETED)
