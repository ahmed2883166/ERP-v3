"""شهادة مقاول باطن على عقد من شركة أخرى مرفوضة (خدمة + دفعة)."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from contracting.models import Subcontractor, SubcontractorCertificate, SubcontractorContract, Project
from contracting.services import create_subcontractor_certificate, create_subcontractor_payment
from contracting.tests import make_company
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening, create_supplier_with_opening
from treasury.models import TreasuryAccount


def make_contract(company, number):
    customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
    supplier = create_supplier_with_opening(company=company, name="مورّد", opening_balance=0)
    project = Project.objects.create(company=company, name="مشروع", client=customer, status=Project.Status.ACTIVE)
    sub = Subcontractor.objects.create(company=company, supplier=supplier, name="مقاول باطن")
    return SubcontractorContract.objects.create(
        company=company,
        subcontractor=sub,
        project=project,
        number=number,
        title="أعمال",
        amount=Decimal("50000"),
        retention_rate=Decimal("0"),
        status=SubcontractorContract.Status.ACTIVE,
    )


class SubcontractorCrossCompanyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.today = datetime.date.today()
        self.own_contract = make_contract(self.company, "SC-A")
        self.other_company = create_company_with_setup(name="شركة أخرى")
        self.foreign_contract = make_contract(self.other_company, "SC-B")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    def test_certificate_on_foreign_contract_refused(self):
        with self.assertRaisesMessage(ValueError, "لا ينتمي"):
            create_subcontractor_certificate(
                company=self.company,
                contract=self.foreign_contract,
                certificate_date=self.today,
                amount=Decimal("10000"),
                user=self.user,
            )
        self.assertEqual(SubcontractorCertificate.objects.filter(company=self.company).count(), 0)
        self.assertEqual(SubcontractorCertificate.objects.filter(contract=self.foreign_contract).count(), 0)

    def test_certificate_on_own_contract_ok(self):
        cert = create_subcontractor_certificate(
            company=self.company,
            contract=self.own_contract,
            certificate_date=self.today,
            amount=Decimal("10000"),
            user=self.user,
        )
        self.assertEqual(cert.contract_id, self.own_contract.pk)
        self.assertEqual(cert.company_id, self.company.pk)

    def test_payment_on_foreign_contract_refused(self):
        with self.assertRaisesMessage(ValueError, "لا ينتمي"):
            create_subcontractor_payment(
                company=self.company,
                branch=self.branch,
                contract=self.foreign_contract,
                treasury_account=self.cash,
                payment_date=self.today,
                amount=Decimal("10000"),
                user=self.user,
            )
