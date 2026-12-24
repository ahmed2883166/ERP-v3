"""سقف استعلامات وزمن لتقارير الكشوف والربحية — «مفيش بطء» قرار معلن.

القاعدة المحمية: عدد الاستعلامات لا يتبع عدد المستندات. تقرير بمئة مستند
لا يفتح مئة استعلام. والتقرير الذي يقرأ مستندًا مستندًا بطبيعته (ربحية
المشاريع: كل صف هو تقرير تكلفة مشروعه) يُقاس بسقف مطلق يمنع انفجار
العدد، ويُطبع متوسطه لكل مشروع.

كل قياس يطبع أرقامه الفعلية في سجل التشغيل ([perf] ...) فيكون الرقم
قابلًا للقراءة قبل/بعد أي تغيير، لا حكمًا مجردًا.
"""

import datetime
import time
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from accounting.services import get_account
from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import approve_subcontractor_certificate, create_subcontractor_certificate
from contracting.tests import make_approver, make_company
from core.services import create_fiscal_year
from hr.models import Employee
from logistics.models import OwnerSettlement, Waybill
from logistics.tests import LogisticsBase
from medical.models import Patient, Visit
from medical.services import create_visit_invoice, post_visit_invoice
from partners.models import Customer, Supplier
from reports.services import (
    owner_profitability_report,
    patient_statement,
    project_profitability_report,
    service_contract_profitability,
    subcontractor_statement,
)
from reports.tests_dec22_patient_project import _medical_company
from services.models import ServiceContract
from services.tests import ServicesBase
from treasury.models import TreasuryAccount

D = Decimal


def measure(fn):
    """(النتيجة، عدد الاستعلامات، الزمن بالثواني) — قياس واحد لكل قراءة."""
    with CaptureQueriesContext(connection) as captured:
        started = time.monotonic()
        payload = fn()
        elapsed = time.monotonic() - started
    return payload, len(captured.captured_queries), elapsed


def log(label, queries, elapsed, detail=""):
    print(f"\n[perf] {label}: {queries} queries, {elapsed:.2f}s {detail}")


class PatientStatementPerfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = _medical_company()
        self.doctor = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="D-PERF",
            full_name_ar="دكتور القياس",
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=D("10000"),
            currency=self.company.currency,
        )
        self.patient = Patient.objects.create(company=self.company, name="مريض القياس")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق القياس",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("0"),
        )

    def _invoices(self, count, month=3):
        for index in range(count):
            on_date = datetime.date(2026, month, 1 + index)
            visit = Visit.objects.create(
                company=self.company, branch=self.branch, patient=self.patient, doctor=self.doctor, visit_date=on_date
            )
            invoice = create_visit_invoice(
                company=self.company,
                branch=self.branch,
                visit=visit,
                invoice_date=on_date,
                examination_fee=D("500"),
                user=self.user,
            )
            post_visit_invoice(invoice.pk, company=self.company, actor=self.user)

    def _run(self):
        return patient_statement(self.company, self.patient, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31))

    def test_query_count_does_not_grow_with_visits(self):
        self._invoices(2)
        _, small_queries, small_elapsed = measure(self._run)
        self._invoices(6, month=4)
        payload, big_queries, big_elapsed = measure(self._run)

        log("patient-statement 2 invoices", small_queries, small_elapsed)
        log("patient-statement 8 invoices", big_queries, big_elapsed)
        self.assertEqual(len(payload["rows"]), 8)
        # ٢ ← ٨ فواتير لا تفتح استعلامات إضافية: كل الحركة تُقرأ مرة واحدة.
        self.assertLessEqual(abs(big_queries - small_queries), 2, f"{small_queries} → {big_queries}")
        self.assertLess(big_elapsed, 10, f"{big_elapsed:.1f}s")


class ProjectProfitabilityPerfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, 2026)

    def test_ceiling_holds_with_many_projects(self):
        for index in range(8):
            Project.objects.create(company=self.company, branch=self.branch, name=f"مشروع {index}")

        payload, queries, elapsed = measure(lambda: project_profitability_report(self.company))

        log("project-profitability 8 projects", queries, elapsed, f"({queries / 8:.1f}/project)")
        self.assertEqual(payload["count"], 8)
        # التقرير يقرأ مستندات كل مشروع على حدة بطبيعته؛ السقف يمنع الانفجار
        # (مئات الاستعلامات لمشروع واحد) ولا يفرض عددًا لا يطيقه التصميم.
        self.assertLess(queries, 500, f"{queries} queries for 8 projects")
        self.assertLess(elapsed, 20, f"{elapsed:.1f}s")


class SubcontractorStatementPerfTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        create_fiscal_year(self.company, 2026)
        self.project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع قياس")
        self.subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول القياس")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=self.subcontractor,
            project=self.project,
            title="عقد القياس",
            amount=D("500000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )

    def _certificates(self, count, start_day=1):
        for index in range(count):
            certificate = create_subcontractor_certificate(
                company=self.company,
                contract=self.contract,
                certificate_date=datetime.date(2026, 3, start_day + index),
                amount=D("1000"),
            )
            approve_subcontractor_certificate(certificate.pk, company=self.company, actor=self.approver)

    def _run(self):
        return subcontractor_statement(
            self.company, self.subcontractor, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)
        )

    def test_query_count_does_not_grow_with_certificates(self):
        self._certificates(2)
        _, small_queries, small_elapsed = measure(self._run)
        self._certificates(8, start_day=10)
        payload, big_queries, big_elapsed = measure(self._run)

        log("subcontractor-statement 2 certificates", small_queries, small_elapsed)
        log("subcontractor-statement 10 certificates", big_queries, big_elapsed)
        self.assertEqual(payload["count"], 10)
        self.assertLessEqual(abs(big_queries - small_queries), 2, f"{small_queries} → {big_queries}")
        self.assertLess(big_elapsed, 10, f"{big_elapsed:.1f}s")


class ServiceContractProfitabilityPerfTests(ServicesBase):
    def setUp(self):
        super().setUp()
        self.customer = Customer.objects.create(company=self.company, name="عميل القياس")

    def _contracts(self, count):
        return [
            ServiceContract.objects.create(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                title=f"عقد قياس {index}",
                price=D("12000"),
                start_date=datetime.date(2027, 1, 1),
            )
            for index in range(count)
        ]

    def _run(self):
        return service_contract_profitability(self.company, datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))

    def test_query_count_does_not_grow_with_contracts(self):
        self._contracts(2)
        _, small_queries, small_elapsed = measure(self._run)
        self._contracts(6)
        payload, big_queries, big_elapsed = measure(self._run)

        log("service-contract-profitability 2 contracts", small_queries, small_elapsed)
        log("service-contract-profitability 8 contracts", big_queries, big_elapsed)
        self.assertEqual(payload["count"], 8)
        self.assertLessEqual(abs(big_queries - small_queries), 2, f"{small_queries} → {big_queries}")
        self.assertLess(big_elapsed, 20, f"{big_elapsed:.1f}s")


class OwnerProfitabilityPerfTests(LogisticsBase):
    def setUp(self):
        self.shipper = Customer.objects.create(company=self.company, name="مشحون القياس")

    def _owners(self, count, start=1):
        owners = []
        for index in range(start, start + count):
            owner = Supplier.objects.create(company=self.company, name=f"صاحب قياس {index}")
            Waybill.objects.create(
                company=self.company,
                branch=self.branch,
                shipper=self.shipper,
                owner=owner,
                origin="طنطا",
                destination="القاهرة",
                pickup_date=datetime.date(2027, 2, 3),
                delivery_date=datetime.date(2027, 2, 4),
                client_price=D("1200"),
                owner_price=D("1000"),
                profit_amount=D("200"),
                status=Waybill.Status.DELIVERED,
            )
            OwnerSettlement.objects.create(
                company=self.company,
                branch=self.branch,
                owner=owner,
                settlement_date=datetime.date(2027, 2, 10),
                gross_entitlement=D("1000"),
                commission_total=D("200"),
                net_paid=D("1000"),
                status=OwnerSettlement.Status.POSTED,
            )
            owners.append(owner)
        return owners

    def _run(self):
        return owner_profitability_report(self.company, datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))

    def test_query_count_does_not_grow_with_owners(self):
        self._owners(2)
        _, small_queries, small_elapsed = measure(self._run)
        self._owners(6, start=10)
        payload, big_queries, big_elapsed = measure(self._run)

        log("owner-profitability 2 owners", small_queries, small_elapsed)
        log("owner-profitability 8 owners", big_queries, big_elapsed)
        self.assertEqual(payload["count"], 8)
        self.assertLessEqual(abs(big_queries - small_queries), 4, f"{small_queries} → {big_queries}")
        self.assertLess(big_elapsed, 20, f"{big_elapsed:.1f}s")
