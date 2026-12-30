"""مستند شركة أخرى يرد 404 لا 403 (م١٠ — ٣٠ كانون الأول ٢٠٢٦).

الحارس القديم في ``tests_dec27_cross_company_404`` غطّى العملاء والأصناف.
المستندات بقيت تكشف وجودها: الحذف/التعديل يرد 403 («مش من شركتك») بينما
القراءة 404، فمن يعرف رقمًا يستدل على أنه موجود. القاعدة هنا: أي مستند
لمستخدم خارج شركته يرد 404 على كل فعل، كأنه غير موجود.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from hr.models import Employee
from hr.services import assign_default_components
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


def make_tenant(username):
    """شركة كاملة بمستخدمها — باسم مستخدم مختلف لكل شركة في نفس التست."""
    company = create_company_with_setup(name=unique_company_name())
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    # المقاولات والعهد والاستحقاقات والشيكات: بلا تفعيل النشاط يرد الـendpoint
    # 403 لأي مستخدم — وهي رسالة صلاحية لا علاقة لها بوجود المستند.
    for activity in ("contracting", "cheques", "hr"):
        try:
            activate_activity(company, activity)
        except Exception:  # نشاط غير معروف في هذه النسخة — لا يوقف التست
            pass
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username, password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class CrossCompanyDocumentTests(TestCase):
    def setUp(self):
        self.company_a, self.branch_a, self.user_a = make_tenant("admin_a")
        self.company_b, self.branch_b, self.user_b = make_tenant("admin_b")
        self.client_a = APIClient()
        self.client_a.force_authenticate(user=self.user_a)
        self.client_b = APIClient()
        self.client_b.force_authenticate(user=self.user_b)

        customer = create_customer_with_opening(
            company=self.company_b, name="عميل شركة ب", opening_balance=Decimal("0")
        )
        product = Product.objects.create(
            company=self.company_b,
            name="صنف شركة ب",
            sku="XB-INV-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            cost_method="AVG",
        )
        receive_stock(
            company=self.company_b,
            branch=self.branch_b,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            created_by=self.user_b,
        )
        created = self.client_b.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch_b.pk,
                "customer": customer.pk,
                "invoice_date": str(datetime.date.today()),
                "payment_method": "CREDIT",
                "lines": [{"product": product.pk, "quantity": "1", "unit_price": "150", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        self.invoice_id = created.data["id"]

        invoice_row = SalesInvoice.objects.get(pk=self.invoice_id)
        returned = self.client_b.post(
            "/api/retail/returns/",
            {
                "branch": self.branch_b.pk,
                "customer": customer.pk,
                "sales_invoice": invoice_row.pk,
                "return_date": str(datetime.date.today()),
                "lines": [
                    {
                        "product": product.pk,
                        "invoice_line": invoice_row.lines.first().pk,
                        "quantity": "1",
                        "unit_price": "150",
                        "tax_rate": "0",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(returned.status_code, 201, returned.content)
        self.return_id = returned.data["id"]

        supplier = create_supplier_with_opening(
            company=self.company_b, name="مورّد شركة ب", opening_balance=Decimal("0")
        )
        purchase = self.client_b.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch_b.pk,
                "supplier": supplier.pk,
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": product.pk, "quantity": "1", "unit_cost": "50", "tax_rate": "0"}],
            },
            format="json",
        )
        self.assertEqual(purchase.status_code, 201, purchase.content)
        self.purchase_id = purchase.data["id"]

        self.treasury = TreasuryAccount.objects.create(
            company=self.company_b,
            name="صندوق شركة ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company_b, "1000"),
        )
        employee = Employee.objects.create(
            company=self.company_b,
            code="EMP-B-1",
            full_name_ar="موظف شركة ب",
            branch=self.branch_b,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=self.company_b.currency,
            is_insured=True,
            insurance_wage=Decimal("30000"),
        )
        assign_default_components(employee)
        self.custody_id = self.client_b.post(
            "/api/custody/custodies/",
            {
                "employee": employee.pk,
                "amount": "100",
                "purpose": "مشتريات مكتبية",
                "treasury_account": self.treasury.pk,
                "issue_date": str(datetime.date.today()),
            },
            format="json",
        ).data.get("id")

        self.cheque_id = self.client_b.post(
            "/api/cheques/cheques/",
            {
                "kind": "RECEIVED",
                "cheque_number": "CH-B-1",
                "bank_name": "بنك شركة ب",
                "amount": "100",
                "issue_date": str(datetime.date.today()),
                "due_date": str(datetime.date.today() + datetime.timedelta(days=10)),
                "customer": customer.pk,
                "treasury_account": self.treasury.pk,
                "allocate_to_balance": True,
            },
            format="json",
        ).data.get("id")

        self.accrual_id = self.client_b.post(
            "/api/accruals/accruals/",
            {
                "expense_account": get_account(self.company_b, "6000").pk,
                "amount": "120",
                "description": "إيجار شركة ب",
                "due_date": str(datetime.date.today()),
                "record_date": str(datetime.date.today()),
            },
            format="json",
        ).data.get("id")

        self.project_id = self.client_b.post(
            "/api/contracting/projects/",
            {"name": "مشروع شركة ب", "client": customer.pk, "budget": "5000", "status": "ACTIVE"},
            format="json",
        ).data.get("id")

        self.treasury_tx = post_treasury_transaction(
            company=self.company_b,
            treasury_account=self.treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("500"),
            transaction_date=datetime.date.today(),
            description="تمويل",
            created_by=self.user_b,
        )

    def _url(self, path):
        return f"{path}?company={self.company_a.pk}"

    def _hidden(self, response, action):
        """المستند الأجنبي إما غير موجود (404) أو الفعل غير مسموح أصلًا في
        الـviewset (405) — المهم ألا يكون 403 يكشف وجوده."""
        self.assertIn(response.status_code, (404, 405), f"{action}: {response.status_code} {response.content[:200]}")

    def test_sales_invoice_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/retail/invoices/{self.invoice_id}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"notes": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_treasury_transaction_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/treasury/transactions/{self.treasury_tx.pk}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"description": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_journal_entry_of_another_company_is_not_found_on_any_action(self):
        accounts = list(ChartOfAccount.objects.filter(company=self.company_b)[:2])
        entry = JournalEntry.objects.create(
            company=self.company_b,
            entry_date=datetime.date.today(),
            number="JE-B-1",
            status=JournalEntry.Status.POSTED,
            description="قيد شركة ب",
        )
        JournalLine.objects.create(entry=entry, account=accounts[0], debit=Decimal("100"))
        JournalLine.objects.create(entry=entry, account=accounts[1], credit=Decimal("100"))
        url = self._url(f"/api/accounting/journals/{entry.pk}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"description": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_purchase_invoice_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/purchasing/invoices/{self.purchase_id}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"notes": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_sales_return_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/retail/returns/{self.return_id}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"notes": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_custody_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/custody/custodies/{self.custody_id}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"purpose": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_cheque_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/cheques/cheques/{self.cheque_id}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"notes": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_accrual_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/accruals/accruals/{self.accrual_id}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"description": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")

    def test_contracting_project_of_another_company_is_not_found_on_any_action(self):
        url = self._url(f"/api/contracting/projects/{self.project_id}/")
        self.assertEqual(self.client_a.get(url).status_code, 404, "القراءة")
        self._hidden(self.client_a.patch(url, {"name": "تعديل"}, format="json"), "التعديل")
        self._hidden(self.client_a.delete(url), "الحذف")
