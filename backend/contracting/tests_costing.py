"""اختبارات تكاليف المشاريع: صرف مواد بتكلفة الجرد المستمر + قائمة دخل المشروع."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
)
from retail.costing import receive_stock
from retail.models import Product, Stock
from treasury.models import TreasuryAccount

from .tests import journal_lines, make_approver, make_company


class MaterialIssueTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.today = str(datetime.date.today())
        project = self.client.post(
            "/api/contracting/projects/",
            {
                "name": "برج",
                "client": self.customer.pk,
                "status": "ACTIVE",
            },
            format="json",
        )
        self.project_id = project.data["id"]

    def _product(self, name, method, **extra):
        product = Product.objects.create(
            company=self.company,
            name=name,
            sku=name,
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method=method,
            **extra,
        )
        return product

    def _issue(self, product_id, qty):
        resp = self.client.post(
            "/api/contracting/material-issues/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "product": product_id,
                "quantity": qty,
                "issue_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_fifo_issue_costs_oldest_layers_first(self):
        product = self._product("أسمنت", "FIFO")
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("50"))
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("70"))
        issue = self._issue(product.pk, "12")
        posted = self.client.post(f"/api/contracting/material-issues/{issue['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        # 10×50 + 2×70 = 640.
        self.assertEqual(posted.data["total_cost"], "640.00")
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("8"))
        entry = JournalEntry.objects.get(pk=posted.data["journal_entry"])
        lines = journal_lines(entry)
        self.assertEqual(lines["6300"], (Decimal("640"), Decimal("0")))
        self.assertEqual(lines["1200"], (Decimal("0"), Decimal("640")))

    def test_avg_issue_uses_moving_average(self):
        product = self._product("حديد", "AVG")
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("50"))
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("70"))
        issue = self._issue(product.pk, "5")
        posted = self.client.post(f"/api/contracting/material-issues/{issue['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(posted.data["total_cost"], "300.00")

    def test_std_issue_uses_standard_cost(self):
        product = self._product("رمل", "STD", standard_cost=Decimal("55"))
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("50"))
        issue = self._issue(product.pk, "5")
        posted = self.client.post(f"/api/contracting/material-issues/{issue['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(posted.data["total_cost"], "275.00")

    def test_insufficient_stock_refused(self):
        product = self._product("طوب", "FIFO")
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=3, unit_cost=Decimal("10"))
        issue = self._issue(product.pk, "5")
        resp = self.client.post(f"/api/contracting/material-issues/{issue['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_issue_restores_stock(self):
        product = self._product("أسمنت 2", "FIFO")
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("50"))
        issue = self._issue(product.pk, "4")
        self.client.post(f"/api/contracting/material-issues/{issue['id']}/post/", {}, format="json")
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("6"))
        rev = self.client.post(f"/api/contracting/material-issues/{issue['id']}/reverse/", {}, format="json")
        self.assertEqual(rev.status_code, 200, rev.content)
        self.assertEqual(rev.data["status"], "REVERSED")
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("10"))
        # القيد الأصلي يصبح REVERSED بعد العكس.
        posted = self.client.get(f"/api/contracting/material-issues/{issue['id']}/")
        original = JournalEntry.objects.get(pk=posted.data["journal_entry"])
        self.assertEqual(original.status, JournalEntry.Status.REVERSED)

    def test_reverse_issue_restores_exact_layers(self):
        # fixes9 بند 11: طبقتان 10×50 + 10×70، صرف 12 = 640، عكس،
        # ثم صرف 12 ثانية يجب أن يكلّف 640 بعينها — لا متوسط مخلوط
        # 53.33 يغيّر ترتيب FIFO.
        from retail.models import StockCostLayer

        product = self._product("أسمنت 3", "FIFO")
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("50"))
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("70"))
        layers_before = list(
            StockCostLayer.objects.filter(product=product).order_by("id").values_list("id", "quantity", "unit_cost")
        )
        issue = self._issue(product.pk, "12")
        posted = self.client.post(f"/api/contracting/material-issues/{issue['id']}/post/", {}, format="json")
        self.assertEqual(posted.data["total_cost"], "640.00")
        rev = self.client.post(f"/api/contracting/material-issues/{issue['id']}/reverse/", {}, format="json")
        self.assertEqual(rev.status_code, 200, rev.content)
        layers_after = list(
            StockCostLayer.objects.filter(product=product).order_by("id").values_list("id", "quantity", "unit_cost")
        )
        self.assertEqual(layers_after, layers_before)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=product)
        self.assertEqual(stock.quantity, Decimal("20"))
        issue2 = self._issue(product.pk, "12")
        posted2 = self.client.post(f"/api/contracting/material-issues/{issue2['id']}/post/", {}, format="json")
        self.assertEqual(posted2.data["total_cost"], "640.00")


class ProjectPnLTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مقاول", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("200000"),
        )
        self.today = str(datetime.date.today())
        project = self.client.post(
            "/api/contracting/projects/",
            {
                "name": "برج P&L",
                "client": self.customer.pk,
                "budget": "80000",
                "status": "ACTIVE",
            },
            format="json",
        )
        self.project_id = project.data["id"]
        self.client.post(
            "/api/contracting/contracts/",
            {
                "project": self.project_id,
                "number": "C-1",
                "title": "عقد",
                "amount": "100000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            format="json",
        )
        boq = self.client.post(
            "/api/contracting/boq-items/",
            {
                "project": self.project_id,
                "code": "B1",
                "description": "خرسانة",
                "unit": "م3",
                "quantity": "100",
                "unit_price": "1000",
            },
            format="json",
        )
        self.boq_id = boq.data["id"]
        self.product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku="CEM",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company, branch=self.branch, product=self.product, quantity=10, unit_cost=Decimal("50")
        )
        receive_stock(
            company=self.company, branch=self.branch, product=self.product, quantity=10, unit_cost=Decimal("70")
        )

    def test_full_project_pnl(self):
        # مستخلص: 50م × 1000 = 50000 إجمالي، محجوز 5000، صافي 45000.
        billing = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project_id,
                "billing_date": self.today,
                "retention_rate": "10",
                "lines": [{"boq_item": self.boq_id, "executed_quantity": "50", "unit_price": "1000"}],
            },
            format="json",
        )
        self.assertEqual(billing.status_code, 201, billing.content)
        self.client.force_authenticate(user=self.approver)
        approved = self.client.post(f"/api/contracting/billings/{billing.data['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(approved.status_code, 200, approved.content)
        # مواد: 12 وحدة = 640.
        issue = self.client.post(
            "/api/contracting/material-issues/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "product": self.product.pk,
                "quantity": "12",
                "issue_date": self.today,
            },
            format="json",
        )
        self.assertEqual(issue.status_code, 201, issue.content)
        posted = self.client.post(f"/api/contracting/material-issues/{issue.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        # مصروف مباشر 1000.
        expense = self.client.post(
            "/api/contracting/direct-expenses/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "treasury_account": self.cash.pk,
                "description": "نقل",
                "amount": "1000",
                "expense_date": self.today,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(expense.status_code, 201, expense.content)
        # مقاول باطن: عقد 50000 ثم دفعة معتمَدة 5000 (4750 نقدي + 250 محجوز).
        sub = self.client.post(
            "/api/contracting/subcontractors/",
            {
                "name": "مقاول حدادة",
                "supplier": self.supplier.pk,
            },
            format="json",
        )
        contract = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": sub.data["id"],
                "project": self.project_id,
                "number": "SC-1",
                "title": "حدادة",
                "amount": "50000",
                "retention_rate": "5",
                "status": "ACTIVE",
            },
            format="json",
        )
        self.assertEqual(contract.status_code, 201, contract.content)
        payment = self.client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "branch": self.branch.pk,
                "contract": contract.data["id"],
                "treasury_account": self.cash.pk,
                "payment_date": self.today,
                "amount": "4750",
                "retention_held": "250",
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(payment.status_code, 201, payment.content)

        report = self.client.get(f"/api/contracting/projects/{self.project_id}/cost_report/")
        self.assertEqual(report.status_code, 200, report.content)
        data = report.data
        self.assertEqual(data["revenue"], Decimal("50000.00"))
        self.assertEqual(data["materials_cost"], Decimal("640.00"))
        self.assertEqual(data["direct_expenses"], Decimal("1000.00"))
        self.assertEqual(data["subcontractor_cost"], Decimal("5000.00"))
        self.assertEqual(data["total_cost"], Decimal("6640.00"))
        self.assertEqual(data["gross_profit"], Decimal("43360.00"))
        self.assertEqual(data["margin_pct"], Decimal("86.72"))
        self.assertEqual(data["retention_held"], Decimal("5000.00"))
        self.assertEqual(data["retention_remaining"], Decimal("5000.00"))
        self.assertEqual(data["collected"], Decimal("0.00"))
        self.assertEqual(data["outstanding"], Decimal("45000.00"))
        self.assertEqual(data["contract_value"], Decimal("100000.00"))
        self.assertEqual(data["billed_pct"], Decimal("50.00"))
        self.assertEqual(data["budget_variance"], Decimal("73360.00"))


class AccrualSubcontractorTests(TestCase):
    """تكلفة مقاول الباطن على أساس الاستحقاق: الأعمال المعتمَدة
    (شهادات) لا المدفوع نقدًا فقط."""

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مقاول", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("200000"),
        )
        self.today = str(datetime.date.today())
        project = self.client.post(
            "/api/contracting/projects/",
            {"name": "برج استحقاق", "client": self.customer.pk, "budget": "800000", "status": "ACTIVE"},
            format="json",
        )
        self.project_id = project.data["id"]
        self.client.post(
            "/api/contracting/contracts/",
            {
                "project": self.project_id,
                "number": "C-1",
                "title": "عقد",
                "amount": "1000000",
                "retention_rate": "10",
                "status": "ACTIVE",
            },
            format="json",
        )
        boq = self.client.post(
            "/api/contracting/boq-items/",
            {
                "project": self.project_id,
                "code": "B1",
                "description": "خرسانة",
                "unit": "م3",
                "quantity": "500",
                "unit_price": "1000",
            },
            format="json",
        )
        self.boq_id = boq.data["id"]
        self.product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku="CEM",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company, branch=self.branch, product=self.product, quantity=3000, unit_cost=Decimal("50")
        )

    def _report(self):
        resp = self.client.get(f"/api/contracting/projects/{self.project_id}/cost_report/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_accrual_pnl_uses_approved_works_not_cash_paid(self):
        # مستخلص معتمَد 500×1000 = 500,000.
        billing = self.client.post(
            "/api/contracting/billings/",
            {
                "project": self.project_id,
                "billing_date": self.today,
                "retention_rate": "10",
                "lines": [{"boq_item": self.boq_id, "executed_quantity": "500", "unit_price": "1000"}],
            },
            format="json",
        )
        self.assertEqual(billing.status_code, 201, billing.content)
        self.client.force_authenticate(user=self.approver)
        approved = self.client.post(f"/api/contracting/billings/{billing.data['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        self.assertEqual(approved.status_code, 200, approved.content)
        # مواد 3000 وحدة × 50 = 150,000.
        issue = self.client.post(
            "/api/contracting/material-issues/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "product": self.product.pk,
                "quantity": "3000",
                "issue_date": self.today,
            },
            format="json",
        )
        self.assertEqual(issue.status_code, 201, issue.content)
        posted = self.client.post(f"/api/contracting/material-issues/{issue.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        # مصروف مباشر 50,000.
        expense = self.client.post(
            "/api/contracting/direct-expenses/",
            {
                "branch": self.branch.pk,
                "project": self.project_id,
                "treasury_account": self.cash.pk,
                "description": "نقل",
                "amount": "50000",
                "expense_date": self.today,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(expense.status_code, 201, expense.content)
        # مقاول باطن: عقد ثم شهادة أعمال معتمَدة 200,000.
        sub = self.client.post(
            "/api/contracting/subcontractors/",
            {"name": "مقاول حدادة", "supplier": self.supplier.pk},
            format="json",
        )
        contract = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": sub.data["id"],
                "project": self.project_id,
                "number": "SC-1",
                "title": "حدادة",
                "amount": "500000",
                "retention_rate": "5",
                "status": "ACTIVE",
            },
            format="json",
        )
        self.assertEqual(contract.status_code, 201, contract.content)
        cert = self.client.post(
            "/api/contracting/subcontractor-certificates/",
            {
                "contract": contract.data["id"],
                "certificate_date": self.today,
                "amount": "200000",
            },
            format="json",
        )
        self.assertEqual(cert.status_code, 201, cert.content)
        self.client.force_authenticate(user=self.approver)
        approved_cert = self.client.post(
            f"/api/contracting/subcontractor-certificates/{cert.data['id']}/approve/", {}, format="json"
        )
        self.client.force_authenticate(user=self.user)
        self.assertEqual(approved_cert.status_code, 200, approved_cert.content)
        # التكلفة قبل أي دفع: 150,000 + 50,000 + 200,000 = 400,000.
        data = self._report()
        self.assertEqual(data["revenue"], Decimal("500000.00"))
        self.assertEqual(data["subcontractor_cost"], Decimal("200000.00"))
        self.assertEqual(data["total_cost"], Decimal("400000.00"))
        self.assertEqual(data["gross_profit"], Decimal("100000.00"))
        # دفعة 100,000 مرتبطة بالشهادة: تسدّد الذمة فقط، لا تغيّر التكلفة.
        payment = self.client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "branch": self.branch.pk,
                "contract": contract.data["id"],
                "certificate": cert.data["id"],
                "treasury_account": self.cash.pk,
                "payment_date": self.today,
                "amount": "100000",
                "retention_held": "0",
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(payment.status_code, 201, payment.content)
        data = self._report()
        self.assertEqual(data["subcontractor_cost"], Decimal("200000.00"))
        self.assertEqual(data["total_cost"], Decimal("400000.00"))
        self.assertEqual(data["gross_profit"], Decimal("100000.00"))
        # الأستاذ: 6300 مدين 400,000؛ و2000 دائن بالمتبقي بعد محجوز 5% (10,000) ودفعة 100,000.
        from accounting.services import effective_journal_lines

        def gl(code):
            rows = effective_journal_lines(self.company).filter(account__code=code)
            return sum((r.debit - r.credit for r in rows), Decimal("0"))

        self.assertEqual(gl("6300"), Decimal("400000"))
        self.assertEqual(gl("2000"), Decimal("-90000"))
        self.assertEqual(gl("2300"), Decimal("-10000"))

    def test_payment_beyond_certificate_rejected(self):
        sub = self.client.post(
            "/api/contracting/subcontractors/",
            {"name": "مقاول حدادة", "supplier": self.supplier.pk},
            format="json",
        )
        contract = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": sub.data["id"],
                "project": self.project_id,
                "number": "SC-1",
                "title": "حدادة",
                "amount": "500000",
                "retention_rate": "5",
                "status": "ACTIVE",
            },
            format="json",
        )
        cert = self.client.post(
            "/api/contracting/subcontractor-certificates/",
            {"contract": contract.data["id"], "certificate_date": self.today, "amount": "50000"},
            format="json",
        )
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/contracting/subcontractor-certificates/{cert.data['id']}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        payment = self.client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "branch": self.branch.pk,
                "contract": contract.data["id"],
                "certificate": cert.data["id"],
                "treasury_account": self.cash.pk,
                "payment_date": self.today,
                "amount": "60000",
                "retention_held": "0",
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(payment.status_code, 400, payment.content)
