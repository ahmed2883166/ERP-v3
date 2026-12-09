"""تقرير تكلفة المشروع: الإضافات والخصومات سطر مستقل يطابق قيد المستخلص."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from partners.services import create_customer_with_opening

from .models import (
    BOQItem,
    Contract,
    ContractingInvoiceAdjustmentItem,
    ProgressBilling,
    Project,
)
from .services import apply_billing_adjustments, approve_billing, project_cost_report
from .tests import journal_lines, make_approver, make_company


class ProjectCostReportAdjustmentsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=self.company,
            branch=self.branch,
            name="مشروع",
            client=self.customer,
            status=Project.Status.ACTIVE,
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
        # حسابان مقابلات من اختيار المستخدم خارج الحسابات الافتراضية
        # (4200/6100) — التقرير يجمع المبالغ ولا يفترض حسابًا بعينه.
        self.addition_account = ChartOfAccount.objects.create(
            company=self.company,
            code="4910",
            name_ar="إيراد أعمال إضافية",
            kind=ChartOfAccount.Kind.REVENUE,
        )
        self.deduction_account = ChartOfAccount.objects.create(
            company=self.company,
            code="6190",
            name_ar="خصومات تعاقدية",
            kind=ChartOfAccount.Kind.EXPENSE,
        )
        self.add_item = ContractingInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="أعمال إضافية",
            kind=ContractingInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=ContractingInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("500"),
            account=self.addition_account,
            tax_rate=Decimal("0"),
        )
        self.ded_item = ContractingInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="خصم تعاقدي",
            kind=ContractingInvoiceAdjustmentItem.Kind.DEDUCTION,
            calc_type=ContractingInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("200"),
            account=self.deduction_account,
            tax_rate=Decimal("0"),
        )

    def _billing(self, number="BILL-1", qty="10"):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=datetime.date.today(),
            retention_rate=Decimal("0"),
            tax_rate=Decimal("0"),
            created_by=self.user,
        )
        billing.lines.create(boq_item=self.boq, executed_quantity=Decimal(qty), unit_price=Decimal("1000"))
        return billing

    def _approved_with_adjustments(self, number="BILL-1", qty="10"):
        billing = self._billing(number=number, qty=qty)
        apply_billing_adjustments(
            billing,
            [
                {"item": self.add_item.pk, "amount": "500"},
                {"item": self.ded_item.pk, "amount": "200"},
            ],
        )
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        return billing

    def test_adjustments_are_a_separate_line_matching_the_journal(self):
        # قيمة أعمال 10,000 + إضافة 500 - خصم 200 = صافي 10,300
        billing = self._approved_with_adjustments()
        self.assertEqual(billing.amount, Decimal("10000.00"))
        self.assertEqual(billing.adjustments_total, Decimal("300.00"))
        self.assertEqual(billing.net_amount, Decimal("10300.00"))

        report = project_cost_report(self.project)
        # الإيراد يبقى قيمة الأعمال كما هي، بلا دمج للإضافات والخصومات.
        self.assertEqual(report["revenue"], Decimal("10000.00"))
        self.assertEqual(report["adjustments_additions"], Decimal("500.00"))
        self.assertEqual(report["adjustments_deductions"], Decimal("200.00"))
        self.assertEqual(report["adjustments_net"], Decimal("300.00"))
        self.assertEqual(report["adjusted_revenue"], Decimal("10300.00"))
        self.assertEqual(report["gross_profit"], Decimal("10000.00"))
        self.assertEqual(report["profit_after_adjustments"], Decimal("10300.00"))
        self.assertEqual(report["adjusted_margin_pct"], Decimal("100.00"))

        # القيد: 1100 مدين 10,300 / 4300 دائن 10,000 / 4910 دائن 500 / 6190 مدين 200
        lines = journal_lines(billing.journal_entry)
        self.assertEqual(lines["1100"], (Decimal("10300.00"), Decimal("0.00")))
        self.assertEqual(lines["4300"], (Decimal("0.00"), Decimal("10000.00")))
        self.assertEqual(lines["4910"], (Decimal("0.00"), Decimal("500.00")))
        self.assertEqual(lines["6190"], (Decimal("200.00"), Decimal("0.00")))
        pnl_credit = lines["4300"][1] + lines["4910"][1]
        pnl_debit = lines["6190"][0]
        self.assertEqual(report["profit_after_adjustments"], pnl_credit - pnl_debit)

    def test_billing_without_adjustments_keeps_the_old_numbers(self):
        billing = self._billing()
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()

        report = project_cost_report(self.project)
        self.assertEqual(report["revenue"], Decimal("10000.00"))
        self.assertEqual(report["adjustments_additions"], Decimal("0.00"))
        self.assertEqual(report["adjustments_deductions"], Decimal("0.00"))
        self.assertEqual(report["adjustments_net"], Decimal("0.00"))
        self.assertEqual(report["adjusted_revenue"], report["revenue"])
        self.assertEqual(report["profit_after_adjustments"], report["gross_profit"])
        self.assertEqual(report["adjusted_margin_pct"], report["margin_pct"])
        lines = journal_lines(billing.journal_entry)
        self.assertEqual(lines["4300"], (Decimal("0.00"), Decimal("10000.00")))
        self.assertNotIn("4910", lines)
        self.assertNotIn("6190", lines)

    def test_only_approved_billings_count_and_each_item_uses_its_own_account(self):
        # مستخلص معتمد ببنود، ومستخلص مسودة ببنود: المسودة لا تدخل التقرير
        # لأن إيرادها لم يُعتمد أصلًا.
        self._approved_with_adjustments(number="BILL-1")
        second = self._billing(number="BILL-2", qty="5")
        apply_billing_adjustments(
            second,
            [
                {"item": self.add_item.pk, "amount": "500"},
                {"item": self.ded_item.pk, "amount": "200"},
            ],
        )
        report = project_cost_report(self.project)
        self.assertEqual(report["revenue"], Decimal("10000.00"))
        self.assertEqual(report["adjustments_additions"], Decimal("500.00"))
        self.assertEqual(report["adjustments_deductions"], Decimal("200.00"))
        self.assertEqual(report["adjustments_net"], Decimal("300.00"))

    def test_deduction_only_billing_reports_negative_net(self):
        billing = self._billing()
        apply_billing_adjustments(billing, [{"item": self.ded_item.pk, "amount": "200"}])
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        report = project_cost_report(self.project)
        self.assertEqual(report["revenue"], Decimal("10000.00"))
        self.assertEqual(report["adjustments_additions"], Decimal("0.00"))
        self.assertEqual(report["adjustments_deductions"], Decimal("200.00"))
        self.assertEqual(report["adjustments_net"], Decimal("-200.00"))
        self.assertEqual(report["adjusted_revenue"], Decimal("9800.00"))
        self.assertEqual(report["profit_after_adjustments"], Decimal("9800.00"))
        lines = journal_lines(billing.journal_entry)
        self.assertEqual(lines["1100"], (Decimal("9800.00"), Decimal("0.00")))
        self.assertEqual(lines["6190"], (Decimal("200.00"), Decimal("0.00")))
