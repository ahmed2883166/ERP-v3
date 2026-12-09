"""fixes43: بوابة الشركة في خدمات المقاولات (ملاحظة ٤٣).

كانت إجراءات المقاولات (تقديم/اعتماد/عكس المستخلص، اعتماد شهادة مقاول
باطن، عكس التحصيل والإفراج والدفعة والصرفية والمصروف) تُمرّر المعرّف من
الطلب إلى الخدمة، والخدمة تجلب بـ get(pk=...) بلا شرط الشركة — فمستخدم
شركة «أ» صاحب صلاحية الإجراء يعمل على مستند شركة «ب» بمعرّفه.

الآن: العرض يجلب المستند بـ get_object المقيد بالشركة (404)، والخدمة
تجلب بـ pk + company إلزاميًا، وتفحص كل مستند مرتبط (المشروع، العقد،
بند المقايسة، حساب الخزينة، الفرع، الصنف) أنه من الشركة نفسها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal, seed_default_chart
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening, create_supplier_with_opening
from retail.costing import receive_stock
from retail.models import Product
from treasury.models import TreasuryAccount

from .models import (
    BOQItem,
    BillingCollection,
    BillingLine,
    Contract,
    DirectExpense,
    MaterialIssue,
    ProgressBilling,
    Project,
    RetentionRelease,
    Subcontractor,
    SubcontractorCertificate,
    SubcontractorContract,
    SubcontractorPayment,
)
from .services import (
    approve_billing,
    approve_subcontractor_certificate,
    collect_billing,
    create_direct_expense,
    create_subcontractor_certificate,
    create_subcontractor_payment,
    post_material_issue,
    release_retention,
    reverse_billing,
    reverse_collection,
    reverse_direct_expense,
    reverse_material_issue,
    reverse_retention_release,
    reverse_subcontractor_payment,
    submit_billing,
)
from .tests import make_approver, make_company

TODAY = datetime.date.today()


def make_full_company(name):
    """شركة كاملة التهيئة (دليل حسابات + وحدات + نشاطا المقاولات والتجزئة)."""
    company = create_company_with_setup(name=name)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "contracting")
    activate_activity(company, "retail")
    return company, company.branches.filter(is_main=True).first()


def build_documents(company, branch, suffix=""):
    """مستندات مقاولات صحيحة تمامًا لشركة واحدة.

    كل مستند هنا صالح في شركته: فشل الإجراء عليه من مستخدم شركة أخرى
    يجب أن يكون بسبب الشركة وحدها لا بسبب حالة المستند أو نقص بياناته.
    """
    customer = create_customer_with_opening(company=company, name=f"عميل{suffix}", opening_balance=0)
    supplier = create_supplier_with_opening(company=company, name=f"مورّد{suffix}", opening_balance=0)
    cash = TreasuryAccount.objects.create(
        company=company,
        branch=branch,
        name=f"الصندوق{suffix}",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        current_balance=Decimal("1000000"),
    )
    # رصيد افتتاحي حقيقي في الأستاذ حتى تمر حركات الخزينة بلا تأكيد رصيد سالب.
    post_journal(
        company=company,
        entry_date=TODAY,
        description=f"رصيد افتتاحي للصندوق{suffix}",
        lines=[
            {"account": get_account(company, "1000"), "debit": Decimal("1000000"), "credit": Decimal("0")},
            {"account": get_account(company, "3100"), "debit": Decimal("0"), "credit": Decimal("1000000")},
        ],
        source_type="opening_balance",
    )
    project = Project.objects.create(
        company=company,
        branch=branch,
        name=f"مشروع{suffix}",
        client=customer,
        status=Project.Status.ACTIVE,
    )
    contract = Contract.objects.create(
        company=company,
        project=project,
        number=f"C{suffix}-1",
        title="عقد",
        amount=Decimal("1000000"),
        retention_rate=Decimal("10"),
        status=Contract.Status.ACTIVE,
    )
    boq = BOQItem.objects.create(
        company=company,
        project=project,
        code="B1",
        description="خرسانة",
        unit="م3",
        quantity=Decimal("1000"),
        unit_price=Decimal("1000"),
    )

    def billing(number, approve=False):
        row = ProgressBilling.objects.create(
            company=company,
            project=project,
            contract=contract,
            number=f"{suffix}{number}",
            billing_date=TODAY,
            retention_rate=Decimal("10"),
        )
        BillingLine.objects.create(
            billing=row,
            boq_item=boq,
            executed_quantity=Decimal("40"),
            unit_price=Decimal("1000"),
        )
        return approve_billing(row.pk, company=company) if approve else row

    billing_draft = billing("PB-DRAFT")
    billing_to_approve = billing("PB-APPROVE")
    billing_reversible = billing("PB-REVERSE", approve=True)
    billing_approved = billing("PB-APPROVED", approve=True)
    collection = collect_billing(
        company=company,
        branch=branch,
        billing=billing_approved,
        treasury_account=cash,
        collection_date=TODAY,
        amount=Decimal("1000"),
    )
    release = release_retention(billing_approved.pk, Decimal("1000"), company=company, release_date=TODAY)
    subcontractor = Subcontractor.objects.create(company=company, supplier=supplier, name=f"مقاول{suffix}")
    subcontract = SubcontractorContract.objects.create(
        company=company,
        subcontractor=subcontractor,
        project=project,
        number=f"SC{suffix}-1",
        title="أعمال",
        amount=Decimal("50000"),
        retention_rate=Decimal("0"),
        status=SubcontractorContract.Status.ACTIVE,
    )
    certificate_draft = create_subcontractor_certificate(
        company=company,
        contract=subcontract,
        certificate_date=TODAY,
        amount=Decimal("10000"),
    )
    payment = create_subcontractor_payment(
        company=company,
        branch=branch,
        contract=subcontract,
        treasury_account=cash,
        payment_date=TODAY,
        amount=Decimal("5000"),
    )
    product = Product.objects.create(
        company=company,
        name=f"أسمنت{suffix}",
        sku=f"CEM{suffix}",
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        cost_method="FIFO",
    )
    receive_stock(company=company, branch=branch, product=product, quantity=Decimal("10"), unit_cost=Decimal("50"))
    issue_draft = MaterialIssue.objects.create(
        company=company,
        branch=branch,
        project=project,
        product=product,
        number=f"MI{suffix}-1",
        quantity=Decimal("2"),
        issue_date=TODAY,
    )
    issue_posted = MaterialIssue.objects.create(
        company=company,
        branch=branch,
        project=project,
        product=product,
        number=f"MI{suffix}-2",
        quantity=Decimal("1"),
        issue_date=TODAY,
    )
    post_material_issue(issue_posted.pk, company=company)
    expense = create_direct_expense(
        company=company,
        branch=branch,
        project=project,
        treasury_account=cash,
        description="نقل",
        amount=Decimal("1000"),
        expense_date=TODAY,
    )
    return {
        "customer": customer,
        "supplier": supplier,
        "cash": cash,
        "project": project,
        "contract": contract,
        "boq": boq,
        "billing_draft": billing_draft,
        "billing_to_approve": billing_to_approve,
        "billing_reversible": billing_reversible,
        "billing_approved": billing_approved,
        "collection": collection,
        "release": release,
        "subcontract": subcontract,
        "certificate_draft": certificate_draft,
        "payment": payment,
        "product": product,
        "issue_draft": issue_draft,
        "issue_posted": issue_posted,
        "expense": expense,
    }


class ContractingCompanyGateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.client = APIClient()
        self.client.force_authenticate(user=self.approver)
        self.other, self.other_branch = make_full_company("شركة أخرى للمقاولات")
        self.foreign = build_documents(self.other, self.other_branch, "-B")

    def _urls(self, docs):
        return [
            f"/api/contracting/billings/{docs['billing_draft'].pk}/submit/",
            f"/api/contracting/billings/{docs['billing_to_approve'].pk}/approve/",
            f"/api/contracting/billings/{docs['billing_reversible'].pk}/reverse/",
            f"/api/contracting/subcontractor-certificates/{docs['certificate_draft'].pk}/approve/",
            f"/api/contracting/retention-releases/{docs['release'].pk}/reverse/",
            f"/api/contracting/billing-collections/{docs['collection'].pk}/reverse/",
            f"/api/contracting/subcontractor-payments/{docs['payment'].pk}/reverse/",
            f"/api/contracting/material-issues/{docs['issue_draft'].pk}/post/",
            f"/api/contracting/material-issues/{docs['issue_posted'].pk}/reverse/",
            f"/api/contracting/direct-expenses/{docs['expense'].pk}/reverse/",
        ]

    def test_all_contracting_actions_404_for_other_company(self):
        """كل إجراءات المقاولات على مستند شركة أخرى = 404 ولا شيء يتغيّر."""
        for url in self._urls(self.foreign):
            resp = self.client.post(url, {}, format="json")
            self.assertEqual(resp.status_code, 404, f"{url} -> {resp.status_code}: {resp.content[:300]}")
            self.assertNotIn("journal_entry", resp.content.decode())

        expected = [
            ("billing_draft", ProgressBilling, ProgressBilling.Status.DRAFT),
            ("billing_to_approve", ProgressBilling, ProgressBilling.Status.DRAFT),
            ("billing_reversible", ProgressBilling, ProgressBilling.Status.APPROVED),
            ("billing_approved", ProgressBilling, ProgressBilling.Status.APPROVED),
            ("certificate_draft", SubcontractorCertificate, SubcontractorCertificate.Status.DRAFT),
            ("release", RetentionRelease, RetentionRelease.Status.POSTED),
            ("collection", BillingCollection, BillingCollection.Status.POSTED),
            ("payment", SubcontractorPayment, SubcontractorPayment.Status.POSTED),
            ("issue_draft", MaterialIssue, MaterialIssue.Status.DRAFT),
            ("issue_posted", MaterialIssue, MaterialIssue.Status.POSTED),
            ("expense", DirectExpense, DirectExpense.Status.POSTED),
        ]
        for key, model, status in expected:
            row = model.objects.get(pk=self.foreign[key].pk)
            self.assertEqual(row.status, status, f"{key} تغيّر إلى {row.status}")

    def test_service_loaders_require_matching_company(self):
        """الخدمة نفسها مقيدة بالشركة — ولو وصلها المعرّف بلا عرض."""
        f = self.foreign
        company = self.company
        with self.assertRaises(ProgressBilling.DoesNotExist):
            submit_billing(f["billing_draft"].pk, company=company)
        with self.assertRaises(ProgressBilling.DoesNotExist):
            approve_billing(f["billing_to_approve"].pk, company=company)
        with self.assertRaises(ProgressBilling.DoesNotExist):
            reverse_billing(f["billing_reversible"].pk, company=company)
        with self.assertRaises(SubcontractorCertificate.DoesNotExist):
            approve_subcontractor_certificate(f["certificate_draft"].pk, company=company)
        with self.assertRaises(RetentionRelease.DoesNotExist):
            reverse_retention_release(f["release"].pk, company=company)
        with self.assertRaises(BillingCollection.DoesNotExist):
            reverse_collection(f["collection"].pk, company=company)
        with self.assertRaises(SubcontractorPayment.DoesNotExist):
            reverse_subcontractor_payment(f["payment"].pk, company=company)
        with self.assertRaises(MaterialIssue.DoesNotExist):
            post_material_issue(f["issue_draft"].pk, company=company)
        with self.assertRaises(MaterialIssue.DoesNotExist):
            reverse_material_issue(f["issue_posted"].pk, company=company)
        with self.assertRaises(DirectExpense.DoesNotExist):
            reverse_direct_expense(f["expense"].pk, company=company)
        with self.assertRaises(ProgressBilling.DoesNotExist):
            release_retention(f["billing_approved"].pk, Decimal("100"), company=company)
        # الشركة الصحيحة تمر.
        submitted = submit_billing(f["billing_draft"].pk, company=self.other)
        self.assertEqual(submitted.status, ProgressBilling.Status.SUBMITTED)

    def test_same_company_actions_still_work(self):
        """الإجراءات نفسها تعمل طبيعيًا داخل شركة المستخدم."""
        own = build_documents(self.company, self.branch, "-A")
        cases = [
            (f"/api/contracting/billings/{own['billing_draft'].pk}/submit/", 200),
            (f"/api/contracting/billings/{own['billing_to_approve'].pk}/approve/", 200),
            (f"/api/contracting/billings/{own['billing_reversible'].pk}/reverse/", 200),
            (f"/api/contracting/subcontractor-certificates/{own['certificate_draft'].pk}/approve/", 200),
            (f"/api/contracting/retention-releases/{own['release'].pk}/reverse/", 200),
            (f"/api/contracting/billing-collections/{own['collection'].pk}/reverse/", 200),
            (f"/api/contracting/subcontractor-payments/{own['payment'].pk}/reverse/", 200),
            (f"/api/contracting/material-issues/{own['issue_draft'].pk}/post/", 200),
            (f"/api/contracting/material-issues/{own['issue_posted'].pk}/reverse/", 200),
            (f"/api/contracting/direct-expenses/{own['expense'].pk}/reverse/", 200),
        ]
        for url, expected in cases:
            resp = self.client.post(url, {}, format="json")
            self.assertEqual(resp.status_code, expected, f"{url} -> {resp.status_code}: {resp.content[:300]}")

    def test_related_documents_must_belong_to_same_company(self):
        """مستند شركتنا يشير إلى مشروع/عقد/خزينة شركة أخرى — يُرفض صراحة."""
        own = build_documents(self.company, self.branch, "-A")
        f = self.foreign
        today = TODAY

        foreign_project_billing = ProgressBilling.objects.create(
            company=self.company,
            project=f["project"],
            number="PB-FPROJ",
            billing_date=today,
            retention_rate=Decimal("0"),
        )
        BillingLine.objects.create(
            billing=foreign_project_billing,
            boq_item=f["boq"],
            executed_quantity=Decimal("1"),
            unit_price=Decimal("1000"),
        )
        with self.assertRaisesMessage(ValueError, "مشروع المستخلص لا يتبع هذه الشركة"):
            submit_billing(foreign_project_billing.pk, company=self.company)

        foreign_contract_billing = ProgressBilling.objects.create(
            company=self.company,
            project=own["project"],
            contract=f["contract"],
            number="PB-FCON",
            billing_date=today,
            retention_rate=Decimal("0"),
        )
        with self.assertRaisesMessage(ValueError, "عقد المستخلص لا يتبع هذه الشركة"):
            approve_billing(foreign_contract_billing.pk, company=self.company)

        foreign_project_issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=f["project"],
            product=own["product"],
            number="MI-FPROJ",
            quantity=Decimal("1"),
            issue_date=today,
        )
        with self.assertRaisesMessage(ValueError, "مشروع الصرفية لا يتبع هذه الشركة"):
            post_material_issue(foreign_project_issue.pk, company=self.company)

        with self.assertRaisesMessage(ValueError, "مشروع المصروف لا يتبع هذه الشركة"):
            create_direct_expense(
                company=self.company,
                branch=self.branch,
                project=f["project"],
                treasury_account=own["cash"],
                description="نقل",
                amount=Decimal("100"),
                expense_date=today,
            )

        with self.assertRaisesMessage(ValueError, "حساب خزينة الدفعة لا يتبع هذه الشركة"):
            create_subcontractor_payment(
                company=self.company,
                branch=self.branch,
                contract=own["subcontract"],
                treasury_account=f["cash"],
                payment_date=today,
                amount=Decimal("100"),
            )
