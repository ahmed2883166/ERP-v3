"""عزل الفروع في مستندات المقاولات — ملاحظات ١٠ و١١ و١٢ (١٠ ديسمبر ٢٠٢٦).

١٠. العقد والمقايسة والمستخلص وشهادة مقاول الباطن والمحجوز وإضافات
    الفاتورة كانت بنطاق الشركة وحده: مستخدم محدود بفرع يقرأ مستندات
    كل الفروع ويكتب عليها بمعرفة رقمها. الآن فرعها فرع مشروعها قراءةً
    وكتابةً، كما تُصفّى بقية الشاشات بفرع مرتبط.
١١. تحصيل المستخلصات ودفعات مقاولي الباطن والمصروف المباشر: الإنشاء
    لم يكن مقيدًا بفرع المستخدم — صار يُرفض على فرع آخر في الواجهة
    وفي الخدمة معًا.
١٢. صرفية المواد: الفرع كان يُقبل كما يُرسل — صار يُملأ من فرع
    المستخدم، ويُرفض فرع آخر، ويجب أن يطابق فرع المشروع.

السياسة الموروثة كما هي: المستند الذي مشروعه بلا فرع (صف قديم على
مستوى الشركة) يبقى ظاهرًا في كل الفروع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal
from core.models import Branch, User
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role
from retail.models import Product
from treasury.models import TreasuryAccount

from .models import (
    BOQItem,
    BillingCollection,
    BillingLine,
    Contract,
    ContractingInvoiceAdjustment,
    ContractingInvoiceAdjustmentItem,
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
from .tests import make_company

TODAY = datetime.date.today()


def make_branch_user(company, branch, roles, username):
    """مستخدم بدور محاسب داخل فرع واحد — بلا صلاحية «كل الفروع»."""
    user = User.objects.create_user(username=username, password="x", company=company, branch=branch)
    assign_role(user, roles["accountant"], company, branch)
    return user


class ContractingBranchDocumentTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب", is_main=False)
        self.user = make_branch_user(self.company, self.branch, self.roles, "branch_user")
        self.other_user = make_branch_user(self.company, self.branch, self.roles, "branch_user_2")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="أسمنت",
            sku="CEM",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        self.item = ContractingInvoiceAdjustmentItem.objects.create(
            company=self.company,
            customer=self.customer,
            name="نقل",
            kind=ContractingInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=ContractingInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("100"),
            account=get_account(self.company, "6300"),
        )
        self.docs = {}
        self.docs["own"] = self._documents(self.branch, "A")
        self.docs["other"] = self._documents(self.branch_b, "B")

    def _cash(self, branch, name):
        cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=branch,
            name=name,
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("1000000"),
        )
        # رصيد افتتاحي في الأستاذ حتى لا تُرفض حركات الخزينة برصيد سالب.
        post_journal(
            company=self.company,
            entry_date=TODAY,
            description=f"رصيد افتتاحي — {name}",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("1000000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal("1000000")},
            ],
            source_type="opening_balance",
        )
        return cash

    def _documents(self, branch, suffix):
        """مستند مقاولات كامل على فرع واحد — صالح في شركته وفرعه."""
        cash = self._cash(branch, f"صندوق {suffix}")
        project = Project.objects.create(
            company=self.company,
            branch=branch,
            name=f"مشروع {suffix}",
            client=self.customer,
            status=Project.Status.ACTIVE,
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            number=f"C-{suffix}",
            title="عقد",
            amount=Decimal("100000"),
            retention_rate=Decimal("10"),
            status=Contract.Status.ACTIVE,
        )
        boq = BOQItem.objects.create(
            company=self.company,
            project=project,
            code=f"B-{suffix}",
            description="خرسانة",
            unit="م3",
            quantity=Decimal("100"),
            unit_price=Decimal("1000"),
        )
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=project,
            contract=contract,
            number=f"PB-{suffix}",
            billing_date=TODAY,
            retention_rate=Decimal("10"),
        )
        BillingLine.objects.create(
            billing=billing, boq_item=boq, executed_quantity=Decimal("10"), unit_price=Decimal("1000")
        )
        subcontractor = Subcontractor.objects.create(
            company=self.company, name=f"مقاول {suffix}", supplier=self.supplier, is_active=True
        )
        subcontract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=subcontractor,
            project=project,
            number=f"SC-{suffix}",
            title="أعمال",
            amount=Decimal("50000"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        certificate = SubcontractorCertificate.objects.create(
            company=self.company,
            contract=subcontract,
            number=f"SCT-{suffix}",
            certificate_date=TODAY,
            amount=Decimal("10000"),
        )
        release = RetentionRelease.objects.create(
            company=self.company, billing=billing, release_date=TODAY, amount=Decimal("1000")
        )
        adjustment = ContractingInvoiceAdjustment.objects.create(
            billing=billing,
            item=self.item,
            name="نقل",
            kind=ContractingInvoiceAdjustmentItem.Kind.ADDITION,
            amount=Decimal("500"),
            account=get_account(self.company, "6300"),
        )
        collection = BillingCollection.objects.create(
            company=self.company,
            branch=branch,
            billing=billing,
            treasury_account=cash,
            number=f"BCOLL-{suffix}",
            collection_date=TODAY,
            amount=Decimal("5000"),
        )
        payment = SubcontractorPayment.objects.create(
            company=self.company,
            branch=branch,
            contract=subcontract,
            treasury_account=cash,
            number=f"SP-{suffix}",
            payment_date=TODAY,
            amount=Decimal("2000"),
        )
        expense = DirectExpense.objects.create(
            company=self.company,
            branch=branch,
            project=project,
            treasury_account=cash,
            number=f"DEXP-{suffix}",
            description="نقل",
            amount=Decimal("300"),
            expense_date=TODAY,
        )
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=branch,
            project=project,
            product=self.product,
            quantity=Decimal("2"),
            issue_date=TODAY,
            number=f"MI-{suffix}",
        )
        return {
            "cash": cash,
            "project": project,
            "contract": contract,
            "boq": boq,
            "billing": billing,
            "subcontract": subcontract,
            "certificate": certificate,
            "release": release,
            "adjustment": adjustment,
            "collection": collection,
            "payment": payment,
            "expense": expense,
            "issue": issue,
        }

    @staticmethod
    def _rows(resp):
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    def test_document_lists_and_details_are_branch_scoped(self):
        """القوائم بالفرع، والمستند في فرع آخر غير موجود بالمعرّف (404)."""
        own, other = self.docs["own"], self.docs["other"]
        cases = [
            ("contracts", own["contract"], other["contract"]),
            ("boq-items", own["boq"], other["boq"]),
            ("billings", own["billing"], other["billing"]),
            ("subcontractor-contracts", own["subcontract"], other["subcontract"]),
            ("subcontractor-certificates", own["certificate"], other["certificate"]),
            ("retention-releases", own["release"], other["release"]),
            ("invoice-adjustments", own["adjustment"], other["adjustment"]),
            ("billing-lines", own["billing"].lines.get(), other["billing"].lines.get()),
        ]
        for path, own_row, foreign_row in cases:
            resp = self.client.get(f"/api/contracting/{path}/", format="json")
            self.assertEqual(resp.status_code, 200, f"{path}: {resp.content[:200]}")
            ids = {row["id"] for row in self._rows(resp)}
            self.assertIn(own_row.pk, ids, f"{path}: مستند فرعي غير ظاهر")
            self.assertNotIn(foreign_row.pk, ids, f"{path}: مستند فرع آخر ظاهر")
            detail = self.client.get(f"/api/contracting/{path}/{foreign_row.pk}/", format="json")
            self.assertEqual(detail.status_code, 404, f"{path}: {detail.content[:200]}")

    def test_branchless_project_documents_stay_visible(self):
        """المستند الذي مشروعه بلا فرع (قديم) يبقى ظاهرًا في كل الفروع."""
        project = Project.objects.create(
            company=self.company, name="مشروع بلا فرع", client=self.customer, status=Project.Status.ACTIVE
        )
        contract = Contract.objects.create(
            company=self.company,
            project=project,
            number="C-NONE",
            title="عقد قديم",
            amount=Decimal("1000"),
            status=Contract.Status.ACTIVE,
        )
        resp = self.client.get("/api/contracting/contracts/", format="json")
        self.assertIn(contract.pk, {row["id"] for row in self._rows(resp)})

    def test_writes_on_foreign_branch_projects_are_refused(self):
        """الإنشاء والتعديل على مشروع فرع آخر مرفوض (400) ولا صف يُكتب."""
        own, other = self.docs["own"], self.docs["other"]
        writes = [
            ("contracts", {"project": other["project"].pk, "number": "C-X", "title": "عقد", "amount": "1000"}),
            ("boq-items", {"project": other["project"].pk, "code": "B-X", "description": "بند", "unit": "م"}),
            ("billings", {"project": other["project"].pk, "billing_date": str(TODAY), "retention_rate": "10"}),
            (
                "subcontractor-contracts",
                {
                    "subcontractor": other["subcontract"].subcontractor_id,
                    "project": other["project"].pk,
                    "number": "SC-X",
                    "title": "أعمال",
                    "amount": "1000",
                },
            ),
            (
                "subcontractor-certificates",
                {"contract": other["subcontract"].pk, "certificate_date": str(TODAY), "amount": "1000"},
            ),
            (
                "billing-lines",
                {
                    "billing": other["billing"].pk,
                    "boq_item": other["boq"].pk,
                    "executed_quantity": "1",
                    "unit_price": "1000",
                },
            ),
        ]
        before = (
            Contract.objects.count(),
            BOQItem.objects.count(),
            ProgressBilling.objects.count(),
            SubcontractorContract.objects.count(),
            SubcontractorCertificate.objects.count(),
            ContractingInvoiceAdjustment.objects.count(),
            BillingLine.objects.count(),
        )
        for path, payload in writes:
            resp = self.client.post(f"/api/contracting/{path}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, f"{path}: {resp.status_code} {resp.content[:200]}")
        after = (
            Contract.objects.count(),
            BOQItem.objects.count(),
            ProgressBilling.objects.count(),
            SubcontractorContract.objects.count(),
            SubcontractorCertificate.objects.count(),
            ContractingInvoiceAdjustment.objects.count(),
            BillingLine.objects.count(),
        )
        self.assertEqual(before, after)

        # نقل مستند قائم إلى مشروع فرع آخر مرفوض كذلك.
        resp = self.client.patch(
            f"/api/contracting/contracts/{own['contract'].pk}/", {"project": other["project"].pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content[:200])
        own["contract"].refresh_from_db()
        self.assertEqual(own["contract"].project_id, own["project"].pk)

        # إضافة/خصم مستخلص فرع آخر لا تُعدّل بالمعرّف (404).
        resp = self.client.patch(
            f"/api/contracting/invoice-adjustments/{other['adjustment'].pk}/", {"amount": "1"}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content[:200])
        other["adjustment"].refresh_from_db()
        self.assertEqual(other["adjustment"].amount, Decimal("500"))

    def test_same_branch_writes_still_work(self):
        """الكتابة داخل فرع المستخدم تمر كما كانت."""
        own = self.docs["own"]
        resp = self.client.post(
            "/api/contracting/contracts/",
            {"project": own["project"].pk, "number": "C-OK", "title": "عقد جديد", "amount": "5000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        resp = self.client.post(
            "/api/contracting/billings/",
            {"project": own["project"].pk, "billing_date": str(TODAY), "retention_rate": "10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        resp = self.client.post(
            "/api/contracting/subcontractor-certificates/",
            {"contract": own["subcontract"].pk, "certificate_date": str(TODAY), "amount": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])

    def test_collection_payment_expense_creation_is_limited_to_user_branch(self):
        """تحصيل/دفعة/مصروف على فرع آخر: 400 من الواجهة وValueError من الخدمة."""
        own, other = self.docs["own"], self.docs["other"]
        payloads = [
            (
                "billing-collections",
                {
                    "billing": other["billing"].pk,
                    "branch": self.branch_b.pk,
                    "treasury_account": other["cash"].pk,
                    "collection_date": str(TODAY),
                    "amount": "1000",
                },
            ),
            (
                "subcontractor-payments",
                {
                    "contract": other["subcontract"].pk,
                    "branch": self.branch_b.pk,
                    "treasury_account": other["cash"].pk,
                    "payment_date": str(TODAY),
                    "amount": "1000",
                },
            ),
            (
                "direct-expenses",
                {
                    "project": other["project"].pk,
                    "branch": self.branch_b.pk,
                    "treasury_account": other["cash"].pk,
                    "description": "نقل",
                    "amount": "100",
                    "expense_date": str(TODAY),
                },
            ),
        ]
        for path, payload in payloads:
            resp = self.client.post(f"/api/contracting/{path}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, f"{path}: {resp.status_code} {resp.content[:200]}")
            self.assertIn("خارج نطاقك", resp.content.decode())

        # فرع المستخدم نفسه لكن مشروع/عقد فرع آخر: مرفوض كذلك — وإلا
        # قرأ المستخدم اسم مشروع فرع آخر من المستند الذي أنشأه.
        resp = self.client.post(
            "/api/contracting/direct-expenses/",
            {
                "project": other["project"].pk,
                "branch": self.branch.pk,
                "treasury_account": own["cash"].pk,
                "description": "نقل",
                "amount": "100",
                "expense_date": str(TODAY),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("خارج نطاقك", resp.content.decode())
        resp = self.client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "contract": other["subcontract"].pk,
                "branch": self.branch.pk,
                "treasury_account": own["cash"].pk,
                "payment_date": str(TODAY),
                "amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("خارج نطاقك", resp.content.decode())

        with self.assertRaisesMessage(ValueError, "خارج نطاقك"):
            collect_billing(
                company=self.company,
                branch=self.branch_b,
                billing=other["billing"],
                treasury_account=other["cash"],
                collection_date=TODAY,
                amount=Decimal("1000"),
                user=self.user,
                branch_scope=self.branch,
            )
        with self.assertRaisesMessage(ValueError, "خارج نطاقك"):
            create_subcontractor_payment(
                company=self.company,
                branch=self.branch_b,
                contract=other["subcontract"],
                treasury_account=other["cash"],
                payment_date=TODAY,
                amount=Decimal("1000"),
                user=self.user,
                branch_scope=self.branch,
            )
        with self.assertRaisesMessage(ValueError, "خارج نطاقك"):
            create_direct_expense(
                company=self.company,
                branch=self.branch_b,
                project=other["project"],
                treasury_account=other["cash"],
                description="نقل",
                amount=Decimal("100"),
                expense_date=TODAY,
                user=self.user,
                branch_scope=self.branch,
            )
        self.assertEqual(BillingCollection.objects.count(), 2)
        self.assertEqual(SubcontractorPayment.objects.count(), 2)
        self.assertEqual(DirectExpense.objects.count(), 2)

        # وعلى فرع المستخدم نفسه تمر.
        resp = self.client.post(
            "/api/contracting/direct-expenses/",
            {
                "project": own["project"].pk,
                "branch": self.branch.pk,
                "treasury_account": own["cash"].pk,
                "description": "نقل داخلي",
                "amount": "100",
                "expense_date": str(TODAY),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        self.assertEqual(resp.data["branch"], self.branch.pk)

    def test_material_issue_takes_user_branch_and_matches_project(self):
        """صرفية المواد: الفرع يُملأ من المستخدم، ويُرفض فرع آخر أو مشروع فرع آخر."""
        own, other = self.docs["own"], self.docs["other"]
        resp = self.client.post(
            "/api/contracting/material-issues/",
            {"project": own["project"].pk, "product": self.product.pk, "quantity": "1", "issue_date": str(TODAY)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        self.assertEqual(resp.data["branch"], self.branch.pk)

        resp = self.client.post(
            "/api/contracting/material-issues/",
            {
                "project": own["project"].pk,
                "branch": self.branch_b.pk,
                "product": self.product.pk,
                "quantity": "1",
                "issue_date": str(TODAY),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content[:300])

        resp = self.client.post(
            "/api/contracting/material-issues/",
            {
                "project": other["project"].pk,
                "branch": self.branch.pk,
                "product": self.product.pk,
                "quantity": "1",
                "issue_date": str(TODAY),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("project", resp.data)
        self.assertEqual(MaterialIssue.objects.filter(branch=self.branch_b).count(), 1)

        # مسودة: نقل الفرع إلى فرع آخر أو المشروع إلى مشروع فرع آخر مرفوض.
        draft = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=own["project"],
            product=self.product,
            quantity=Decimal("1"),
            issue_date=TODAY,
            number="MI-DRAFT",
        )
        resp = self.client.patch(
            f"/api/contracting/material-issues/{draft.pk}/", {"branch": self.branch_b.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 403, resp.content[:300])
        resp = self.client.patch(
            f"/api/contracting/material-issues/{draft.pk}/", {"project": other["project"].pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        draft.refresh_from_db()
        self.assertEqual(draft.branch_id, self.branch.pk)
        self.assertEqual(draft.project_id, own["project"].pk)

    def test_company_wide_admin_keeps_full_access(self):
        """صاحب «كل الفروع» يقرأ كل الفروع ويكتب في أي فرع كما كان."""
        client = APIClient()
        client.force_authenticate(user=self.admin)
        own, other = self.docs["own"], self.docs["other"]
        resp = client.get("/api/contracting/contracts/?branch=all", format="json")
        self.assertEqual(resp.status_code, 200, resp.content[:200])
        ids = {row["id"] for row in self._rows(resp)}
        self.assertEqual({own["contract"].pk, other["contract"].pk} - ids, set())

        resp = client.post(
            "/api/contracting/contracts/",
            {"project": other["project"].pk, "number": "C-ADM", "title": "عقد", "amount": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])

    def test_foreign_branch_treasury_account_is_refused(self):
        """خزينة فرع آخر في المصروف/الدفعة: مرفوضة في الخدمة والواجهة.

        كان الفحص على شركة حساب الخزينة وحده: مستخدم محدود بفرع يمرّر
        فرعه مع خزينة فرع آخر فيصرف من رصيد فرع آخر بلا أن يلمسه.
        """
        own, other = self.docs["own"], self.docs["other"]
        payloads = [
            (
                "direct-expenses",
                {
                    "project": own["project"].pk,
                    "branch": self.branch.pk,
                    "treasury_account": other["cash"].pk,
                    "description": "نقل",
                    "amount": "100",
                    "expense_date": str(TODAY),
                },
            ),
            (
                "subcontractor-payments",
                {
                    "contract": own["subcontract"].pk,
                    "branch": self.branch.pk,
                    "treasury_account": other["cash"].pk,
                    "payment_date": str(TODAY),
                    "amount": "100",
                },
            ),
        ]
        for path, payload in payloads:
            resp = self.client.post(f"/api/contracting/{path}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, f"{path}: {resp.status_code} {resp.content[:200]}")
            self.assertIn("لا يطابق فرع الحركة", resp.content.decode())

        with self.assertRaisesMessage(ValueError, "لا يطابق فرع الحركة"):
            create_direct_expense(
                company=self.company,
                branch=self.branch,
                project=own["project"],
                treasury_account=other["cash"],
                description="نقل",
                amount=Decimal("100"),
                expense_date=TODAY,
                user=self.user,
            )
        with self.assertRaisesMessage(ValueError, "لا يطابق فرع الحركة"):
            create_subcontractor_payment(
                company=self.company,
                branch=self.branch,
                contract=own["subcontract"],
                treasury_account=other["cash"],
                payment_date=TODAY,
                amount=Decimal("100"),
                user=self.user,
            )
        self.assertEqual(DirectExpense.objects.count(), 2)
        self.assertEqual(SubcontractorPayment.objects.count(), 2)

    def test_document_branch_must_match_project_branch(self):
        """فرع المستند = فرع مشروعه — حتى لصاحب «كل الفروع».

        بلا هذا كان صاحب branch:all يصرف من فرع أ على مشروع فرع ب،
        فيظهر المصروف في كتاب فرع والتكلفة على مشروع فرع آخر.
        """
        own, other = self.docs["own"], self.docs["other"]
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)

        resp = admin_client.post(
            "/api/contracting/direct-expenses/",
            {
                "project": other["project"].pk,
                "branch": self.branch.pk,
                "treasury_account": own["cash"].pk,
                "description": "نقل",
                "amount": "100",
                "expense_date": str(TODAY),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("لا يطابق فرع المشروع", resp.content.decode())

        resp = admin_client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "contract": other["subcontract"].pk,
                "branch": self.branch.pk,
                "treasury_account": own["cash"].pk,
                "payment_date": str(TODAY),
                "amount": "100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("لا يطابق فرع المشروع", resp.content.decode())

        with self.assertRaisesMessage(ValueError, "لا يطابق فرع المشروع"):
            create_direct_expense(
                company=self.company,
                branch=self.branch,
                project=other["project"],
                treasury_account=own["cash"],
                description="نقل",
                amount=Decimal("100"),
                expense_date=TODAY,
                user=self.admin,
            )
        with self.assertRaisesMessage(ValueError, "لا يطابق فرع المشروع"):
            create_subcontractor_payment(
                company=self.company,
                branch=self.branch,
                contract=other["subcontract"],
                treasury_account=own["cash"],
                payment_date=TODAY,
                amount=Decimal("100"),
                user=self.admin,
            )

        # الزوج الصحيح (فرع المشروع وخزينته) يمر كما كان.
        resp = admin_client.post(
            "/api/contracting/direct-expenses/",
            {
                "project": other["project"].pk,
                "branch": self.branch_b.pk,
                "treasury_account": other["cash"].pk,
                "description": "نقل",
                "amount": "100",
                "expense_date": str(TODAY),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])

    def test_service_paths_refuse_foreign_branch_documents(self):
        """الاعتماد/الترحيل/العكس/الإفراج ترفض مستند فرع آخر في الخدمة نفسها.

        كانت الحماية في العرض وحده (get_object)؛ مسار خدمة يُنادى
        بمعرّف مباشر كان يعتمد أو يعكس مستند فرع آخر.
        """
        other = self.docs["other"]
        before = JournalEntry.objects.count()
        calls = [
            (submit_billing, {"billing_id": other["billing"].pk}),
            (approve_billing, {"billing_id": other["billing"].pk}),
            (reverse_billing, {"billing_id": other["billing"].pk}),
            (release_retention, {"billing_id": other["billing"].pk, "amount": Decimal("100")}),
            (approve_subcontractor_certificate, {"certificate_id": other["certificate"].pk}),
            (reverse_retention_release, {"release_id": other["release"].pk}),
            (reverse_collection, {"collection_id": other["collection"].pk}),
            (reverse_subcontractor_payment, {"payment_id": other["payment"].pk}),
            (post_material_issue, {"issue_id": other["issue"].pk}),
            (reverse_material_issue, {"issue_id": other["issue"].pk}),
            (reverse_direct_expense, {"expense_id": other["expense"].pk}),
        ]
        for func, kwargs in calls:
            with self.assertRaisesMessage(ValueError, "خارج نطاقك", msg=func.__name__):
                func(company=self.company, actor=self.user, branch_scope=self.branch, **kwargs)
        self.assertEqual(JournalEntry.objects.count(), before)

        # والواجهة ترفض المستند نفسه بالمعرّف (404 قبل الخدمة).
        actions = [
            ("billings", other["billing"].pk, "approve"),
            ("billings", other["billing"].pk, "reverse"),
            ("subcontractor-certificates", other["certificate"].pk, "approve"),
            ("retention-releases", other["release"].pk, "reverse"),
            ("billing-collections", other["collection"].pk, "reverse"),
            ("subcontractor-payments", other["payment"].pk, "reverse"),
            ("material-issues", other["issue"].pk, "post"),
            ("direct-expenses", other["expense"].pk, "reverse"),
        ]
        for path, pk, action in actions:
            resp = self.client.post(f"/api/contracting/{path}/{pk}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 404, f"{path}/{action}: {resp.status_code} {resp.content[:200]}")
        self.assertEqual(JournalEntry.objects.count(), before)

    def test_post_material_issue_rechecks_project_branch(self):
        """مسودة صرفية محفوظة بفرع لا يطابق مشروعها لا تُرحَّل.

        الثغرة القديمة كانت تسمح بحفظ الصرفية على فرع آخر؛ الترحيل
        كان يمضي على فرع الصرفية بلا إعادة فحص، فيستهلك مخزون فرع
        ويكتب التكلفة على مشروع فرع آخر.
        """
        own = self.docs["own"]
        draft = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch_b,
            project=own["project"],
            product=self.product,
            quantity=Decimal("1"),
            issue_date=TODAY,
            number="MI-LEGACY",
        )
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        resp = admin_client.post(f"/api/contracting/material-issues/{draft.pk}/post/?branch=all", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("لا يطابق فرع المشروع", resp.content.decode())

        with self.assertRaisesMessage(ValueError, "لا يطابق فرع المشروع"):
            post_material_issue(draft.pk, company=self.company, actor=self.admin)
        draft.refresh_from_db()
        self.assertEqual(draft.status, MaterialIssue.Status.DRAFT)

    def test_release_adjustments_and_subcontract_line_posts(self):
        """مسارات POST للإفراج عن المحجوز وبنود الإضافة وبنود مقاول الباطن."""
        own, other = self.docs["own"], self.docs["other"]

        # إفراج محجوز على مستخلص فرع آخر: 404 قبل الخدمة.
        resp = self.client.post(
            f"/api/contracting/billings/{other['billing'].pk}/release/",
            {"amount": "100", "release_date": str(TODAY)},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content[:300])

        # مستخلص جديد بمسودة: بند إضافة ثم اعتماد ثم إفراج عن محجوزه.
        resp = self.client.post(
            "/api/contracting/billings/",
            {
                "project": own["project"].pk,
                "contract": own["contract"].pk,
                "billing_date": str(TODAY),
                "retention_rate": "10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        billing_id = resp.data["id"]
        resp = self.client.post(
            "/api/contracting/billing-lines/",
            {"billing": billing_id, "boq_item": own["boq"].pk, "executed_quantity": "5", "unit_price": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])

        resp = self.client.patch(
            f"/api/contracting/billings/{billing_id}/",
            {"adjustments": [{"item": self.item.pk, "amount": "50"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        self.assertEqual(ContractingInvoiceAdjustment.objects.filter(billing_id=billing_id).count(), 1)

        # بنود مستخلص فرع آخر لا تُطبَّق بالمعرّف (404).
        resp = self.client.patch(
            f"/api/contracting/billings/{other['billing'].pk}/",
            {"adjustments": [{"item": self.item.pk, "amount": "50"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 404, resp.content[:300])

        resp = self.client.post(f"/api/contracting/billings/{billing_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        resp = self.client.post(
            f"/api/contracting/billings/{billing_id}/release/",
            {"amount": "100", "release_date": str(TODAY)},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        self.assertTrue(RetentionRelease.objects.filter(billing_id=billing_id, amount=Decimal("100")).exists())

        # بنود عقد مقاول باطن: عقد مسودة في فرع المستخدم يمر، وعقد فرع آخر يُرفض.
        resp = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": own["subcontract"].subcontractor_id,
                "project": own["project"].pk,
                "number": "SC-DRAFT",
                "title": "أعمال إضافية",
                "amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        draft_contract = resp.data["id"]
        line = {
            "contract": draft_contract,
            "boq_item": own["boq"].pk,
            "description": "بند",
            "unit": "م3",
            "quantity": "1",
            "unit_price": "1000",
        }
        resp = self.client.post("/api/contracting/subcontractor-contract-lines/", line, format="json")
        self.assertEqual(resp.status_code, 201, resp.content[:300])
        resp = self.client.post(
            "/api/contracting/subcontractor-contract-lines/",
            {**line, "contract": other["subcontract"].pk, "boq_item": other["boq"].pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("خارج نطاقك", resp.content.decode())

    def test_secondary_relations_must_match_parent_project(self):
        """العلاقات الثانوية تتبع مشروع المستند الأب لا أي مشروع.

        بند مقايسة أو عقد أو شهادة من مشروع/عقد آخر كان يمر بالمعرّف،
        فيُحسب بند مشروع ضمن مستخلص مشروع آخر أو تُسدَّد شهادة عقد من
        مستحق عقد لا يخصها.
        """
        own, other = self.docs["own"], self.docs["other"]

        resp = self.client.post(
            "/api/contracting/billing-lines/",
            {
                "billing": own["billing"].pk,
                "boq_item": other["boq"].pk,
                "executed_quantity": "1",
                "unit_price": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("boq_item", resp.data)

        resp = self.client.post(
            "/api/contracting/billings/",
            {
                "project": own["project"].pk,
                "contract": other["contract"].pk,
                "billing_date": str(TODAY),
                "retention_rate": "10",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("contract", resp.data)

        resp = self.client.post(
            "/api/contracting/subcontractor-contracts/",
            {
                "subcontractor": own["subcontract"].subcontractor_id,
                "project": own["project"].pk,
                "number": "SC-MIX",
                "title": "أعمال",
                "amount": "1000",
                "lines": [
                    {
                        "boq_item": other["boq"].pk,
                        "description": "بند",
                        "unit": "م3",
                        "quantity": "1",
                        "unit_price": "1000",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("lines", resp.data)

        resp = self.client.post(
            "/api/contracting/subcontractor-payments/",
            {
                "contract": own["subcontract"].pk,
                "certificate": other["certificate"].pk,
                "branch": self.branch.pk,
                "treasury_account": own["cash"].pk,
                "payment_date": str(TODAY),
                "amount": "100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content[:300])
        self.assertIn("certificate", resp.data)
        self.assertFalse(SubcontractorPayment.objects.filter(certificate=other["certificate"]).exists())
