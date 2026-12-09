"""RISK-012/014: تحصيل واعتماد مستخلصات متزامنة لا تتجاوز المستحق/البند."""

import datetime
import threading
from decimal import Decimal

from django.db import connection

from core.models import User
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
        self.approver = User.objects.create_user(
            username="approver", password="x", company=self.company, branch=self.branch
        )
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
        approve_billing(billing.pk, actor=self.approver, company=self.company)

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
            return approve_billing(billing_id, actor=self.approver, company=self.company).pk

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
            approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        self.assertNotEqual(billing.status, ProgressBilling.Status.APPROVED)

    def test_duplicate_boq_lines_within_quantity_accepted(self):
        billing = self._billing_lines("PB-OK", ["40", "60"])
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(billing.amount, Decimal("100000.00"))

    def test_duplicate_boq_lines_count_prior_billings(self):
        approve_billing(self._billing("PB-PRIOR", "50").pk, actor=self.user, company=self.company)
        billing = self._billing_lines("PB-DUP2", ["30", "30"])
        with self.assertRaisesMessage(ValueError, "تتجاوز كمية المقايسة"):
            approve_billing(billing.pk, actor=self.approver, company=self.company)


class SubcontractorConcurrencyTests(TransactionTestCase):
    """شهادات/دفعات مقاول باطن متزامنة لا تتجاوز العقد/الشهادة.

    قبل الإصلاح: اعتماد شهادتين 40000 على عقد 50000 كان يمرّ
    (القفل على الشهادة لا على العقد)، ودفعتان 40000 على شهادة
    50000 كانتا تمرّان (المتبقي يُحسب بلا قفل على الشهادة).
    """

    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = User.objects.create_user(
            username="approver", password="x", company=self.company, branch=self.branch
        )
        from partners.services import create_supplier_with_opening

        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        # تمويل الصندوق بقيد محاسبي (لا رصيد مباشر): فحص «الرصيد تحت الصفر»
        # يقرأ رصيد حساب 1000 في دفتر الأستاذ، لا حقل current_balance وحده.
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("100000"),
            transaction_date=datetime.date.today(),
            description="تمويل",
        )
        self.project = Project.objects.create(
            company=self.company, name="مشروع", client=self.customer, status=Project.Status.ACTIVE
        )
        from contracting.models import Subcontractor, SubcontractorCertificate, SubcontractorContract

        self.Subcontractor = Subcontractor
        self.SubcontractorContract = SubcontractorContract
        self.SubcontractorCertificate = SubcontractorCertificate
        sub = Subcontractor.objects.create(company=self.company, supplier=supplier, name="مقاول باطن")
        self.contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            number="SC-1",
            title="أعمال",
            amount=Decimal("50000"),
            retention_rate=Decimal("0"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        self.today = datetime.date.today()

    def _certificate(self, amount):
        from contracting.services import create_subcontractor_certificate

        return create_subcontractor_certificate(
            company=self.company,
            contract=self.contract,
            certificate_date=self.today,
            amount=Decimal(amount),
            user=self.user,
        )

    def _pay(self, amount, certificate=None):
        from contracting.services import create_subcontractor_payment

        return create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.contract,
            treasury_account=self.cash,
            payment_date=self.today,
            amount=Decimal(amount),
            certificate=certificate,
            user=self.user,
        ).pk

    def test_concurrent_approvals_two_certificates_reject_excess(self):
        from contracting.services import approve_subcontractor_certificate, approved_certificates_total

        first = self._certificate("40000")
        second = self._certificate("40000")
        ids = iter([first.pk, second.pk])
        lock = threading.Lock()
        # حاجز: يدخل الخيطان الاعتماد معًا، فيقرأ كلاهما المستحق قبل
        # أن يرحّل الآخر — بلا الحاجز قد ينتهي الأول قبل أن يبدأ الثاني
        # فيمرّ الاختبار صدفة رغم غياب القفل على العقد.
        barrier = threading.Barrier(2)

        def approve():
            with lock:
                cert_id = next(ids)
            barrier.wait(timeout=30)
            return approve_subcontractor_certificate(cert_id, actor=self.approver, company=self.company).pk

        results = run_concurrent(approve)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(approved_certificates_total(self.contract), Decimal("40000.00"))
        self.assertEqual(
            self.SubcontractorCertificate.objects.filter(status=self.SubcontractorCertificate.Status.APPROVED).count(),
            1,
        )

    def test_concurrent_payments_same_certificate_reject_excess(self):
        from contracting.services import approve_subcontractor_certificate, certificate_paid_total

        cert = self._certificate("50000")
        approve_subcontractor_certificate(cert.pk, actor=self.approver, company=self.company)
        cert = self.SubcontractorCertificate.objects.get(pk=cert.pk)

        def pay():
            return self._pay("40000", certificate=cert)

        results = run_concurrent(pay)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(certificate_paid_total(cert), Decimal("40000.00"))
        from contracting.models import SubcontractorPayment

        self.assertEqual(SubcontractorPayment.objects.filter(certificate=cert).count(), 1)

    def test_concurrent_unlinked_payments_same_contract_reject_excess(self):
        def pay():
            return self._pay("40000")

        results = run_concurrent(pay)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        from contracting.models import SubcontractorPayment

        self.assertEqual(SubcontractorPayment.objects.filter(contract=self.contract).count(), 1)
