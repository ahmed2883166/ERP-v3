"""بنود إضافة/خصم المقاولات لكل عميل على المستخلص."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch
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
from treasury.models import TreasuryAccount

from .services import (
    apply_billing_adjustments,
    approve_billing,
    billing_collected,
    billing_outstanding,
    collect_billing,
    release_retention,
    retention_remaining,
    reverse_billing,
    reverse_collection,
    reverse_retention_release,
)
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

    def test_legacy_billing_deduction_cannot_consume_a_customer_advance(self):
        from accounting.services import effective_journal_lines
        from retail.services import create_customer_advance

        d = Decimal
        treasury = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="Cash",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        billing = self._billing()
        advance = create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=treasury,
            amount=d("500"),
            advance_date=billing.billing_date,
            created_by=self.user,
        )
        self.ded_item.account = get_account(self.company, "2140")
        self.ded_item.save(update_fields=("account",))
        ContractingInvoiceAdjustment.objects.create(
            billing=billing,
            item=self.ded_item,
            name=self.ded_item.name,
            kind="DEDUCTION",
            account=self.ded_item.account,
            amount=d("600"),
            tax_rate=d("0"),
        )

        with self.assertRaisesMessage(ValueError, "2140"):
            approve_billing(billing.pk, actor=self.approver, company=self.company)

        billing.refresh_from_db()
        advance.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.DRAFT)
        self.assertIsNone(billing.journal_entry_id)
        self.assertEqual(advance.remaining_amount, d("500"))
        balance = sum(
            (row.credit - row.debit for row in effective_journal_lines(self.company).filter(account__code="2140")),
            d("0"),
        )
        self.assertEqual(balance, advance.remaining_amount)

    def test_new_adjustments_reject_subaccounts_of_customer_advances(self):
        from accounting.models import ChartOfAccount
        from .serializers import ContractingInvoiceAdjustmentItemSerializer

        subaccount = ChartOfAccount.objects.create(
            company=self.company,
            code="2140-AUDIT",
            name_ar="حساب مقدم فرعي",
            kind=ChartOfAccount.Kind.LIABILITY,
            parent=get_account(self.company, "2140"),
        )
        serializer = ContractingInvoiceAdjustmentItemSerializer(
            self.ded_item,
            data={"account": subaccount.pk},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("2140", str(serializer.errors["account"]))

        self.ded_item.account = subaccount
        self.ded_item.save(update_fields=("account",))
        billing = self._billing()
        with self.assertRaisesMessage(ValueError, "2140"):
            apply_billing_adjustments(billing, [{"item": self.ded_item.pk}])
        self.assertFalse(billing.adjustments.exists())

    def test_default_items_totals_and_journal(self):
        billing = self._billing()
        apply_billing_adjustments(billing)
        approve_billing(billing.pk, actor=self.approver, company=self.company)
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

    def test_negative_net_tax_is_debit_and_journal_balances(self):
        # منفذ 100,000، محجوز 5% = 5,000، إضافة 2,000 وخصم 3,000
        # وكلاهما بضريبة 14%: صافي الضريبة (2,000-3,000)*14% = -140
        # فيُرحَّل مدينًا لا دائنًا، والصافي 93,860 والقيد متوازن 102,000.
        # نسبة العقد ٥٪ مطابقة لنسبة المستخلص (حارس بند ٦٩ يرفض نسبة أقل
        # من نسبة العقد) — التست يختبر صافي الضريبة السالب لا المحجوز.
        self.contract.retention_rate = Decimal("5")
        self.contract.save(update_fields=("retention_rate",))
        billing = self._billing(qty="100")
        billing.retention_rate = Decimal("5")
        billing.save(update_fields=("retention_rate",))
        apply_billing_adjustments(
            billing,
            [
                {"item": self.add_item.pk, "amount": "2000"},
                {"item": self.ded_item.pk, "amount": "3000"},
            ],
        )
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        self.assertEqual(billing.adjustments_total, Decimal("-1000.00"))
        self.assertEqual(billing.tax_total, Decimal("-140.00"))
        self.assertEqual(billing.retention_amount, Decimal("5000.00"))
        self.assertEqual(billing.net_amount, Decimal("93860.00"))
        lines = journal_lines(billing.journal_entry)
        self.assertEqual(lines["1100"], (Decimal("93860.00"), Decimal("0.00")))
        self.assertEqual(lines["1310"], (Decimal("5000.00"), Decimal("0.00")))
        self.assertEqual(lines["6100"], (Decimal("3000.00"), Decimal("0.00")))
        self.assertEqual(lines["2100"], (Decimal("140.00"), Decimal("0.00")))
        self.assertEqual(lines["4300"], (Decimal("0.00"), Decimal("100000.00")))
        self.assertEqual(lines["4200"], (Decimal("0.00"), Decimal("2000.00")))
        self.assertEqual(sum(debit for debit, _ in lines.values()), Decimal("102000.00"))
        self.assertEqual(sum(credit for _, credit in lines.values()), Decimal("102000.00"))

    def test_snapshot_unchanged_after_item_edit_and_amount_override(self):
        billing = self._billing()
        apply_billing_adjustments(billing, [{"item": self.add_item.pk, "amount": "700"}])
        self.add_item.value = Decimal("9999")
        self.add_item.name = "معدل"
        self.add_item.save()
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        snap = ContractingInvoiceAdjustment.objects.get(billing=billing)
        self.assertEqual((snap.name, snap.amount), ("إضافة", Decimal("700.00")))

    def test_reverse_reissue_no_duplicate(self):
        billing = self._billing()
        apply_billing_adjustments(billing)
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        reverse_billing(billing.pk, actor=self.approver, company=self.company)
        billing2 = self._billing(number="BILL-2")
        apply_billing_adjustments(billing2)
        approve_billing(billing2.pk, actor=self.approver, company=self.company)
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

    def test_integrated_collection_retention_reversals_and_recollect(self):
        # مستخلص بالبنود الافتراضية: صافي 9,342 ومحجوز 1,000.
        billing = self._billing()
        apply_billing_adjustments(billing)
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        self.assertEqual(billing.net_amount, Decimal("9342.00"))
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )

        def collect(amount):
            return collect_billing(
                company=self.company,
                branch=self.branch,
                billing=billing,
                treasury_account=cash,
                collection_date=datetime.date.today(),
                amount=Decimal(amount),
                user=self.user,
            )

        # تحصيل جزئي 4,000: قيد مدين 1000 / دائن 1100.
        collection = collect("4000")
        cash.refresh_from_db()
        self.assertEqual(billing_collected(billing), Decimal("4000.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("5342.00"))
        self.assertEqual(cash.current_balance, Decimal("4000.00"))
        lines = journal_lines(collection.treasury_transaction.journal_entry)
        self.assertEqual(lines["1000"], (Decimal("4000.00"), Decimal("0.00")))
        self.assertEqual(lines["1100"], (Decimal("0.00"), Decimal("4000.00")))

        # عكس التحصيل يرجع المستحق والخزينة كما كانا.
        reverse_collection(collection.pk, actor=self.approver, company=self.company)
        cash.refresh_from_db()
        self.assertEqual(billing_collected(billing), Decimal("0.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("9342.00"))
        self.assertEqual(cash.current_balance, Decimal("0.00"))

        # إفراج 600 من المحجوز: مدين 1100 / دائن 1310، والمستحق يزيد.
        release = release_retention(billing.pk, Decimal("600"), actor=self.approver, company=self.company)
        self.assertEqual(retention_remaining(billing), Decimal("400.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("9942.00"))
        lines = journal_lines(release.journal_entry)
        self.assertEqual(lines["1100"], (Decimal("600.00"), Decimal("0.00")))
        self.assertEqual(lines["1310"], (Decimal("0.00"), Decimal("600.00")))

        # عكس الإفراج يرجع المحجوز والمستحق.
        reverse_retention_release(release.pk, actor=self.approver, company=self.company)
        self.assertEqual(retention_remaining(billing), Decimal("1000.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("9342.00"))

        # إعادة تحصيل الصافي كاملًا: لا مستحق، الخزينة 9,342، مدفوع.
        collect("9342")
        billing.refresh_from_db()
        cash.refresh_from_db()
        self.assertEqual(billing_collected(billing), Decimal("9342.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("0.00"))
        self.assertEqual(cash.current_balance, Decimal("9342.00"))
        self.assertEqual(billing.status, ProgressBilling.Status.PAID)

    def test_non_numeric_and_negative_amount_rejected_clearly(self):
        billing = self._billing()
        apply_billing_adjustments(billing)
        self.assertEqual(billing.adjustments.count(), 2)
        for bad in ("abc", "-5"):
            with self.assertRaises(ValueError):
                apply_billing_adjustments(billing, [{"item": self.add_item.pk, "amount": bad}])
            # الرفض لا يمسح اللقطات الحالية.
            self.assertEqual(billing.adjustments.count(), 2)
            resp = self.client.post(
                "/api/contracting/billings/",
                {
                    "project": self.project.pk,
                    "contract": self.contract.pk,
                    "billing_date": str(datetime.date.today()),
                    "retention_rate": "10",
                    "lines": [{"boq_item": self.boq.pk, "executed_quantity": "10", "unit_price": "1000"}],
                    "adjustments": [{"item": self.add_item.pk, "amount": bad}],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn("مبلغ البند", str(resp.data))

    def _other_project(self):
        project = Project.objects.create(
            company=self.company, branch=self.branch, name="آخر", client=self.customer, status=Project.Status.ACTIVE
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            number="C-2",
            title="عقد آخر",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )
        boq = BOQItem.objects.create(
            company=self.company,
            project=project,
            code="B2",
            description="حديد",
            unit="طن",
            quantity=Decimal("100"),
            unit_price=Decimal("1000"),
        )
        return project, contract, boq

    def test_boq_and_contract_from_other_project_rejected(self):
        _, other_contract, other_boq = self._other_project()
        for payload in (
            {
                "contract": other_contract.pk,
                "lines": [{"boq_item": self.boq.pk, "executed_quantity": "10", "unit_price": "1000"}],
            },
            {
                "contract": self.contract.pk,
                "lines": [{"boq_item": other_boq.pk, "executed_quantity": "10", "unit_price": "1000"}],
            },
        ):
            resp = self.client.post(
                "/api/contracting/billings/",
                {
                    "project": self.project.pk,
                    "billing_date": str(datetime.date.today()),
                    "retention_rate": "10",
                    **payload,
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 400, resp.content)
        # والخدمة ترفض ما وصل لقاعدة البيانات خارج الواجهة.
        billing = self._billing()
        billing.contract = other_contract
        billing.save(update_fields=("contract",))
        with self.assertRaises(ValueError):
            approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.contract = self.contract
        billing.save(update_fields=("contract",))
        billing.lines.all().delete()
        billing.lines.create(boq_item=other_boq, executed_quantity=Decimal("10"), unit_price=Decimal("1000"))
        with self.assertRaises(ValueError):
            approve_billing(billing.pk, actor=self.approver, company=self.company)

    def test_delete_used_adjustment_definition_rejected(self):
        billing = self._billing()
        apply_billing_adjustments(billing, [{"item": self.add_item.pk}])
        resp = self.client.delete(f"/api/contracting/invoice-adjustment-items/{self.add_item.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(ContractingInvoiceAdjustmentItem.objects.filter(pk=self.add_item.pk).exists())
        resp = self.client.delete(f"/api/contracting/invoice-adjustment-items/{self.ded_item.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)

    def test_inactive_account_rejected_at_definition_and_application(self):
        account = get_account(self.company, "4200")
        account.is_active = False
        account.save(update_fields=("is_active",))
        resp = self.client.post(
            "/api/contracting/invoice-adjustment-items/",
            {
                "customer": self.customer.pk,
                "name": "x",
                "kind": "ADDITION",
                "calc_type": "FIXED",
                "value": "10",
                "account": account.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        billing = self._billing()
        with self.assertRaises(ValueError):
            apply_billing_adjustments(billing, [{"item": self.add_item.pk}])
        # حساب عُطِّل بعد التطبيق يوقف الاعتماد.
        account.is_active = True
        account.save(update_fields=("is_active",))
        apply_billing_adjustments(billing, [{"item": self.add_item.pk}])
        account.is_active = False
        account.save(update_fields=("is_active",))
        with self.assertRaises(ValueError):
            approve_billing(billing.pk, actor=self.approver, company=self.company)

    def test_project_client_change_clears_draft_adjustments(self):
        billing = self._billing()
        apply_billing_adjustments(billing)
        self.assertEqual(billing.adjustments.count(), 2)
        new_client = create_customer_with_opening(company=self.company, name="عميل جديد", opening_balance=0)
        resp = self.client.patch(
            f"/api/contracting/projects/{self.project.pk}/", {"client": new_client.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(billing.adjustments.count(), 0)
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        self.assertEqual(billing.net_amount, Decimal("9000.00"))
        # تغيير العميل خارج الواجهة مع لقطات قديمة يوقف الاعتماد.
        billing2 = self._billing(number="BILL-2")
        self.project.client = self.customer
        self.project.save(update_fields=("client",))
        apply_billing_adjustments(billing2)
        self.project.client = new_client
        self.project.save(update_fields=("client",))
        with self.assertRaises(ValueError):
            approve_billing(billing2.pk, actor=self.approver, company=self.company)

    def _approved_with_cash(self):
        billing = self._billing()
        apply_billing_adjustments(billing)
        approve_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        return billing, cash

    def _collect(self, billing, cash, amount, branch=None):
        return collect_billing(
            company=self.company,
            branch=branch or self.branch,
            billing=billing,
            treasury_account=cash,
            collection_date=datetime.date.today(),
            amount=Decimal(amount),
            user=self.user,
        )

    def test_partial_retention_release_remainder_then_reverse(self):
        billing, _ = self._approved_with_cash()  # محجوز 1,000
        first = release_retention(billing.pk, Decimal("400"), actor=self.approver, company=self.company)
        self.assertEqual(retention_remaining(billing), Decimal("600.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("9742.00"))
        second = release_retention(billing.pk, Decimal("600"), actor=self.approver, company=self.company)
        self.assertEqual(retention_remaining(billing), Decimal("0.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("10342.00"))
        with self.assertRaises(ValueError):
            release_retention(billing.pk, Decimal("1"), actor=self.approver, company=self.company)
        reverse_retention_release(second.pk, actor=self.approver, company=self.company)
        self.assertEqual(retention_remaining(billing), Decimal("600.00"))
        reverse_retention_release(first.pk, actor=self.approver, company=self.company)
        self.assertEqual(retention_remaining(billing), Decimal("1000.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("9342.00"))

    def test_reverse_release_blocked_after_collecting_released_amount(self):
        billing, cash = self._approved_with_cash()
        release = release_retention(billing.pk, Decimal("600"), actor=self.approver, company=self.company)
        # تحصيل 9,600 يتجاوز الصافي الأصلي 9,342 أي يشمل المُفرَج عنه.
        collection = self._collect(billing, cash, "9600")
        with self.assertRaises(ValueError):
            reverse_retention_release(release.pk, actor=self.approver, company=self.company)
        reverse_collection(collection.pk, actor=self.approver, company=self.company)
        reverse_retention_release(release.pk, actor=self.approver, company=self.company)
        self.assertEqual(retention_remaining(billing), Decimal("1000.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("9342.00"))

    def test_reverse_billing_blocked_until_collections_and_releases_reversed(self):
        billing, cash = self._approved_with_cash()
        collection = self._collect(billing, cash, "1000")
        with self.assertRaises(ValueError):
            reverse_billing(billing.pk, actor=self.approver, company=self.company)
        reverse_collection(collection.pk, actor=self.approver, company=self.company)
        release = release_retention(billing.pk, Decimal("500"), actor=self.approver, company=self.company)
        with self.assertRaises(ValueError):
            reverse_billing(billing.pk, actor=self.approver, company=self.company)
        reverse_retention_release(release.pk, actor=self.approver, company=self.company)
        reverse_billing(billing.pk, actor=self.approver, company=self.company)
        billing.refresh_from_db()
        self.assertEqual(billing.status, ProgressBilling.Status.REVERSED)

    def test_collection_branch_and_treasury_mismatch_rejected(self):
        billing, cash = self._approved_with_cash()
        branch_b = Branch.objects.create(company=self.company, name="فرع ب", is_main=False)
        cash_b = TreasuryAccount.objects.create(
            company=self.company,
            branch=branch_b,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )
        # فرع تحصيل غير فرع المشروع، ولو الخزينة من نفس الفرع الغلط.
        with self.assertRaises(ValueError):
            self._collect(billing, cash_b, "100", branch=branch_b)
        # خزينة فرع آخر مع فرع المشروع الصحيح.
        with self.assertRaises(ValueError):
            self._collect(billing, cash_b, "100")
        # خزينة شركة أخرى.
        other = create_company_with_setup(name="أخرى")
        seed_default_chart(other)
        foreign_cash = TreasuryAccount.objects.create(
            company=other,
            name="صندوق أجنبي",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(other, "1000"),
            current_balance=Decimal("0"),
        )
        with self.assertRaises(ValueError):
            self._collect(billing, foreign_cash, "100")
        self.assertEqual(billing_collected(billing), Decimal("0.00"))
        self.assertEqual(billing_outstanding(billing), Decimal("9342.00"))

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
