"""سيناريو مطابقة مقاولات كامل حتى ميزان المراجعة.

يغطي مستخلص العميل ومحجوزه وتحصيله، وشهادتي مقاول باطن ودفعة مرتبطة
بإحداهما مع محجوز ضمان. تبقى أرصدة جزئية عمدًا حتى تثبت المطابقة
المستندات الفرعية مقابل الأستاذ، لا مجرد تصفير كل الحسابات.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal, seed_default_chart, trial_balance
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening, create_supplier_with_opening
from treasury.models import TreasuryAccount

from .models import (
    BOQItem,
    BillingLine,
    Contract,
    ProgressBilling,
    Project,
    Subcontractor,
    SubcontractorContract,
)
from .services import (
    approve_billing,
    approve_subcontractor_certificate,
    billing_collected,
    billing_collectible,
    billing_outstanding,
    certificate_paid_total,
    collect_billing,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    project_cost_report,
    release_retention,
    retention_remaining,
    subcontractor_outstanding,
)

D = Decimal
# سنة ماضية لا مستقبلية: حارس core.posting_dates يرفض أي مستند مالي بتاريخ
# لم يأتِ (تحصيل/إفراج/دفعة)، والسنة ثابتة نسبيًا فلا يتقادم الاختبار.
YEAR = datetime.date.today().year - 1


class ContractingReconciliationTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة مطابقة المقاولات")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "contracting")
        create_fiscal_year(self.company, YEAR)
        self.branch = self.company.branches.get(is_main=True)
        self.customer = create_customer_with_opening(
            company=self.company,
            name="مالك المشروع",
            opening_balance=0,
        )
        self.supplier = create_supplier_with_opening(
            company=self.company,
            name="مقاول الباطن المرتبط",
            opening_balance=0,
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق المشروع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=D("200000"),
            current_balance=D("200000"),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(YEAR, 1, 1),
            description="رأس مال افتتاحي نقدًا",
            lines=[
                {"account": "1000", "debit": D("200000"), "credit": D("0")},
                {"account": "3000", "debit": D("0"), "credit": D("200000")},
            ],
            source_type="contracting_reconciliation_opening",
            branch=self.branch,
        )
        self.project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="برج المطابقة",
            client=self.customer,
            budget=D("100000"),
            status=Project.Status.ACTIVE,
        )
        self.contract = Contract.objects.create(
            company=self.company,
            project=self.project,
            number="REC-C-1",
            title="عقد البرج",
            amount=D("100000"),
            retention_rate=D("10"),
            status=Contract.Status.ACTIVE,
        )
        self.boq = BOQItem.objects.create(
            company=self.company,
            project=self.project,
            code="B1",
            description="أعمال خرسانية",
            unit="م3",
            quantity=D("100"),
            unit_price=D("1000"),
        )
        subcontractor = Subcontractor.objects.create(
            company=self.company,
            supplier=self.supplier,
            name="مقاول حدادة",
            specialty="حدادة",
        )
        self.subcontract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=subcontractor,
            project=self.project,
            number="REC-SC-1",
            title="أعمال حدادة",
            amount=D("60000"),
            retention_rate=D("10"),
            status=SubcontractorContract.Status.ACTIVE,
        )

    def _trial_rows(self, *, branch=None):
        tb = trial_balance(
            self.company,
            date_from=datetime.date(YEAR, 1, 1),
            date_to=datetime.date(YEAR, 12, 31),
            branch=branch,
        )
        self.assertEqual(tb["totals"]["debit"], tb["totals"]["credit"])
        return {row["code"]: row for row in tb["rows"]}

    def test_billing_retention_collection_and_subcontractor_reconcile_to_trial_balance(self):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number="REC-BILL-1",
            billing_date=datetime.date(YEAR, 2, 1),
            retention_rate=D("10"),
        )
        BillingLine.objects.create(
            billing=billing,
            boq_item=self.boq,
            executed_quantity=D("80"),
            unit_price=D("1000"),
        )
        billing = approve_billing(billing.pk, company=self.company)
        self.assertEqual(billing.amount, D("80000.00"))
        self.assertEqual(billing.retention_amount, D("8000.00"))
        self.assertEqual(billing.net_amount, D("72000.00"))

        collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=datetime.date(YEAR, 2, 5),
            amount=D("50000"),
        )
        release_retention(
            billing.pk,
            D("3000"),
            company=self.company,
            release_date=datetime.date(YEAR, 2, 10),
        )
        collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=datetime.date(YEAR, 2, 11),
            amount=D("3000"),
        )

        first_certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.subcontract,
            certificate_date=datetime.date(YEAR, 2, 12),
            amount=D("45000"),
        )
        first_certificate = approve_subcontractor_certificate(first_certificate.pk, company=self.company)
        payment = create_subcontractor_payment(
            company=self.company,
            branch=self.branch,
            contract=self.subcontract,
            treasury_account=self.cash,
            payment_date=datetime.date(YEAR, 2, 15),
            amount=D("30000"),
            retention_held=D("0"),
            certificate=first_certificate,
        )
        second_certificate = create_subcontractor_certificate(
            company=self.company,
            contract=self.subcontract,
            certificate_date=datetime.date(YEAR, 2, 20),
            amount=D("10000"),
        )
        second_certificate = approve_subcontractor_certificate(second_certificate.pk, company=self.company)

        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.APPROVED)
        self.assertEqual(billing_collectible(billing), D("75000.00"))
        self.assertEqual(billing_collected(billing), D("53000.00"))
        self.assertEqual(billing_outstanding(billing), D("22000.00"))
        self.assertEqual(retention_remaining(billing), D("5000.00"))

        self.assertEqual(payment.amount + payment.retention_held, D("30000.00"))
        # محجوز الشهادة الأولى 10% من 45,000 احتُجز عند الاعتماد.
        self.assertEqual(first_certificate.retention_amount, D("4500.00"))
        self.assertEqual(certificate_paid_total(first_certificate), D("34500.00"))
        self.assertEqual(certificate_paid_total(second_certificate), D("1000.00"))
        self.assertEqual(
            subcontractor_outstanding(self.company, self.subcontract),
            D("5000.00"),
        )

        report = project_cost_report(self.project)
        self.assertEqual(report["revenue"], D("80000.00"))
        self.assertEqual(report["retention_held"], D("8000.00"))
        self.assertEqual(report["retention_released"], D("3000.00"))
        self.assertEqual(report["retention_remaining"], D("5000.00"))
        self.assertEqual(report["collectible"], D("75000.00"))
        self.assertEqual(report["collected"], D("53000.00"))
        self.assertEqual(report["outstanding"], D("22000.00"))
        self.assertEqual(report["subcontractor_certified"], D("55000.00"))
        self.assertEqual(report["subcontractor_cost"], D("55000.00"))
        self.assertEqual(report["total_cost"], D("55000.00"))
        self.assertEqual(report["gross_profit"], D("25000.00"))

        # كل قيد متوازن، وكل القيود منسوبة لفرع المشروع.
        entries = JournalEntry.objects.filter(company=self.company).annotate(
            debit_total=Sum("lines__debit"),
            credit_total=Sum("lines__credit"),
        )
        self.assertEqual(entries.count(), 8)
        for entry in entries:
            self.assertEqual(entry.branch_id, self.branch.pk)
            self.assertEqual(entry.debit_total, entry.credit_total)

        expected_balances = {
            # افتتاحي 200,000 + تحصيل 53,000 - دفعة مقاول 30,000.
            "1000": D("223000.00"),
            # صافي المستخلص 72,000 + إفراج 3,000 - تحصيل 53,000.
            "1100": D("22000.00"),
            # محجوز عميل 8,000 - إفراج 3,000.
            "1310": D("5000.00"),
            # ذمة الشهادتين بعد محجوزيهما (40,500+9,000) - نقدي 30,000.
            "2000": D("-19500.00"),
            # محجوزا الشهادتين 4,500 + 1,000 عند الاعتماد.
            "2300": D("-5500.00"),
            "3000": D("-200000.00"),
            "4300": D("-80000.00"),
            # تكلفة الشهادتين مرة واحدة، لا تكلفة إضافية عند الدفع.
            "6300": D("55000.00"),
        }
        rows = self._trial_rows()
        self.assertEqual(set(rows), set(expected_balances))
        for code, expected in expected_balances.items():
            self.assertEqual(rows[code]["balance"], expected, code)

        # ميزان فرع المشروع هو ميزان الشركة نفسه في هذا السيناريو.
        branch_rows = self._trial_rows(branch=self.branch)
        self.assertEqual(
            {code: row["balance"] for code, row in branch_rows.items()},
            expected_balances,
        )

        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, rows["1000"]["balance"])
        self.assertEqual(billing_outstanding(billing), rows["1100"]["balance"])
        self.assertEqual(retention_remaining(billing), rows["1310"]["balance"])
        self.assertEqual(D("19500.00"), -rows["2000"]["balance"])
        self.assertEqual(D("5500.00"), -rows["2300"]["balance"])
        self.assertEqual(report["revenue"], -rows["4300"]["balance"])
        self.assertEqual(report["subcontractor_cost"], rows["6300"]["balance"])
