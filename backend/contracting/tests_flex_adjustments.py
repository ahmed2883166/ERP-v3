"""بنود إضافة/خصم المقاولات لكل عميل على المستخلص."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup
from partners.services import create_customer_with_opening

from .models import (
    BOQItem,
    Contract,
    ContractingInvoiceAdjustment,
    ContractingInvoiceAdjustmentItem,
    ProgressBilling,
    Project,
)
from .services import apply_billing_adjustments, approve_billing, reverse_billing
from .tests import journal_lines, make_approver, make_company


class ContractingFlexAdjustmentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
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
            retention_rate=Decimal("10"),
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
        self.add_item = ContractingInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="إضافة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        self.ded_item = ContractingInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="خصم",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(self.company, "6100"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )

    def _billing(self, number="BILL-1", qty="10"):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            number=number,
            billing_date=datetime.date.today(),
            retention_rate=Decimal("10"),
            created_by=self.user,
        )
        billing.lines.create(boq_item=self.boq, executed_quantity=Decimal(qty), unit_price=Decimal("1000"))
        return billing

    def test_default_items_totals_and_journal(self):
        billing = self._billing()
        apply_billing_adjustments(billing)
        approve_billing(billing.pk, actor=self.approver)
        billing.refresh_from_db()
        # منفذ 10000 + إضافة 500 - خصم 200 + ضريبة 42 - محجوز 1000
        self.assertEqual(billing.adjustments_total, Decimal("300.00"))
        self.assertEqual(billing.tax_total, Decimal("42.00"))
        self.assertEqual(billing.net_amount, Decimal("9342.00"))
        lines = journal_lines(billing.journal_entry)
        self.assertEqual(lines["1100"], (Decimal("9342.00"), Decimal("0.00")))
        self.assertEqual(lines["1310"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(lines["4300"], (Decimal("0.00"), Decimal("10000.00")))
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("500.00")))
        self.assertEqual(lines["6100"], (Decimal("200.00"), Decimal("0.00")))
        self.assertEqual(lines["2100"], (Decimal("0.00"), Decimal("42.00")))

    def test_snapshot_unchanged_after_item_edit_and_amount_override(self):
        billing = self._billing()
        apply_billing_adjustments(billing, [{"item": self.add_item.pk, "amount": "700"}])
        self.add_item.value = Decimal("9999")
        self.add_item.name = "معدل"
        self.add_item.save()
        approve_billing(billing.pk, actor=self.approver)
        snap = ContractingInvoiceAdjustment.objects.get(billing=billing)
        self.assertEqual((snap.name, snap.amount), ("إضافة", Decimal("700.00")))

    def test_reverse_reissue_no_duplicate(self):
        billing = self._billing()
        apply_billing_adjustments(billing)
        approve_billing(billing.pk, actor=self.approver)
        reverse_billing(billing.pk, actor=self.approver)
        billing2 = self._billing(number="BILL-2")
        apply_billing_adjustments(billing2)
        approve_billing(billing2.pk, actor=self.approver)
        billing2.refresh_from_db()
        self.assertEqual(billing2.adjustments.count(), 2)
        self.assertEqual(billing2.net_amount, Decimal("9342.00"))

    def test_other_company_account_prevented(self):
        other = create_company_with_setup(name="أخرى")
        seed_default_chart(other)
        resp = self.client.post(
            "/api/contracting/invoice-adjustment-items/",
            {
                "customer": self.customer.pk,
                "name": "x",
                "kind": "ADDITION",
                "calc_type": "FIXED",
                "value": "10",
                "account": get_account(other, "4200").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # بند بحساب أجنبي وصل لقاعدة البيانات خارج الواجهة يُرفض عند التطبيق
        foreign = ContractingInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="أجنبي",
            kind="ADDITION",
            value=Decimal("10"),
            account=get_account(other, "4200"),
        )
        billing = self._billing()
        with self.assertRaises(ValueError):
            apply_billing_adjustments(billing, [{"item": foreign.pk}])

    def test_api_crud_and_billing_selection(self):
        resp = self.client.get(f"/api/contracting/invoice-adjustment-items/?customer={self.customer.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(rows), 2)
        resp = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project.pk,
                "contract": self.contract.pk,
                "billing_date": str(datetime.date.today()),
                "retention_rate": "10",
                "lines": [{"boq_item": self.boq.pk, "executed_quantity": "10", "unit_price": "1000"}],
                "adjustments": [{"item": self.add_item.pk, "amount": "600"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(len(resp.data["applied_adjustments"]), 1)
        self.assertEqual(resp.data["applied_adjustments"][0]["amount"], "600.00")
