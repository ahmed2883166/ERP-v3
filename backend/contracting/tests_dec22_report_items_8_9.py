"""بندا التقرير 8 و9 (تقرير 2026-12-22 على رأس a186f2c3) — مقاولات.

بند 8: شهادة مقاول باطن لعقد له بنود كانت تُرفض عند الاعتماد بلا أي مسار
لإدخال البنود (السيريالايزر بلا lines والـViewSet لا يمررها للخدمة).
بند 9: مستخلص ختامي FINAL لم يكن ممكنًا إنشاءه — kind في read_only_fields
وغير موجود في fields، فأي إرسال يُرفض «حقل غير معروف»، وبوابة إنهاء العقد
تشترطه فلا يُنهى عقد مقاولات من الواجهة أبدًا.

السيناريوهان بأرقام التقرير: عقد باطن ببند (10 × 10,000) وشهادة 20,000؛
وعقد 100,000 بمقايسة 100 × 1,000 ومستخلص ختامي.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase
from rest_framework.test import APIClient

from core.services import create_fiscal_year

from .models import (
    BOQItem,
    Contract,
    ProgressBilling,
    Project,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorContract,
    SubcontractorContractLine,
)
from .services import approve_subcontractor_certificate
from .tests import make_approver, make_company

YEAR = 2026


class SubcontractorCertificateLinesApiTests(TestCase):
    """بند 8: بنود شهادة مقاول الباطن من الشاشة/API."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, YEAR)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع نقل أتربة")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن بنود")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد نقل أتربة",
            amount=D("100000"),
            retention_rate=D("5"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.contract_line = SubcontractorContractLine.objects.create(
            contract=self.contract,
            description="نقل أتربة",
            unit="طن",
            quantity=D("10"),
            unit_price=D("10000"),
        )

    def _payload(self, **overrides):
        payload = {
            "contract": self.contract.pk,
            "certificate_date": "2026-03-10",
            "amount": 20000,
            "lines": [
                {
                    "contract_line": self.contract_line.pk,
                    "description": "نقل أتربة",
                    "quantity": 2,
                    "unit_price": 10000,
                }
            ],
        }
        payload.update(overrides)
        return payload

    def test_certificate_with_lines_is_created_and_approved(self):
        response = self.client.post("/api/contracting/subcontractor-certificates/", self._payload(), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        certificate = SubcontractorCertificate.objects.get(pk=response.data["id"])
        self.assertEqual(certificate.amount, D("20000"))
        self.assertEqual(certificate.lines.count(), 1)
        self.assertEqual(certificate.lines.first().contract_line_id, self.contract_line.pk)

        approved = approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)
        self.assertEqual(approved.status, SubcontractorCertificate.Status.APPROVED)
        self.assertIsNotNone(approved.journal_entry_id)

    def test_lines_total_must_match_the_certificate_amount(self):
        response = self.client.post(
            "/api/contracting/subcontractor-certificates/", self._payload(amount=25000), format="json"
        )
        self.assertEqual(response.status_code, 400, response.data)


class FinalProgressBillingApiTests(TestCase):
    """بند 9: مستخلص ختامي FINAL من الواجهة."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, YEAR)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع ختامي")
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            title="عقد صغير",
            amount=D("100000"),
            retention_rate=D("5"),
            status=Contract.Status.ACTIVE,
            start_date=datetime.date(YEAR, 1, 1),
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="بند تنفيذ",
            unit="م",
            quantity=D("100"),
            unit_price=D("1000"),
        )

    def _payload(self, kind):
        return {
            "project": self.project.pk,
            "contract": self.contract.pk,
            "billing_date": "2026-06-30",
            "kind": kind,
            "lines": [{"boq_item": self.boq.pk, "executed_quantity": 100, "unit_price": 1000}],
        }

    def test_final_billing_kind_is_accepted_on_create(self):
        response = self.client.post("/api/contracting/billings/", self._payload("FINAL"), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        billing = ProgressBilling.objects.get(pk=response.data["id"])
        self.assertEqual(billing.kind, ProgressBilling.Kind.FINAL)

    def test_a_second_final_billing_for_the_same_contract_is_refused(self):
        first = self.client.post("/api/contracting/billings/", self._payload("FINAL"), format="json")
        self.assertEqual(first.status_code, 201, first.data)
        second = self.client.post("/api/contracting/billings/", self._payload("FINAL"), format="json")
        self.assertEqual(second.status_code, 400, second.data)
        self.assertIn("kind", second.data)
