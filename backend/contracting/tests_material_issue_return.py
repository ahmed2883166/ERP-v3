"""بند ١٠ — مرتجع جزئي من صرفية مواد: توزيع الطبقات، الترحيل، والحراس."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from django.test import TestCase
from rest_framework.test import APIClient
from django.utils import timezone

from accounting.services import seed_default_chart
from core.models import Branch, Period, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, Stock, StockCostLayer
from warehouses.models import Warehouse

from .models import Contract, MaterialIssue, MaterialIssueReturn, Project
from .services import (
    create_material_issue_return,
    material_return_breakdown,
    post_material_issue,
    post_material_issue_return,
    reverse_material_issue,
    reverse_material_issue_return,
)


class LargestRemainderTests(TestCase):
    """توزيع أكبر البواقي دالة نقية — تُختبر بلا قاعدة بيانات."""

    def _issue(self, chunks, quantity):
        return SimpleNamespace(
            layer_breakdown=chunks,
            quantity=Decimal(quantity),
            unit_cost=Decimal("10"),
        )

    def test_sum_equals_returned_quantity_exactly(self):
        issue = self._issue(
            [
                {"layer_id": 1, "quantity": "1.000", "unit_cost": "10"},
                {"layer_id": 2, "quantity": "1.000", "unit_cost": "20"},
                {"layer_id": 3, "quantity": "1.000", "unit_cost": "30"},
            ],
            "3.000",
        )
        chunks = material_return_breakdown(issue, Decimal("1.000"))
        self.assertEqual(sum(Decimal(c["quantity"]) for c in chunks), Decimal("1.000"))

    def test_tie_goes_to_the_earlier_chunk(self):
        issue = self._issue(
            [
                {"layer_id": 1, "quantity": "1.000", "unit_cost": "10"},
                {"layer_id": 2, "quantity": "1.000", "unit_cost": "20"},
                {"layer_id": 3, "quantity": "1.000", "unit_cost": "30"},
            ],
            "3.000",
        )
        chunks = material_return_breakdown(issue, Decimal("1.000"))
        # الكسور الثلاثة متساوية (0.3333…) والباقي 0.001 واحد، فيأخذه الأسبق.
        self.assertEqual([c["quantity"] for c in chunks], ["0.334", "0.333", "0.333"])

    def test_proportional_split_of_two_of_three(self):
        issue = self._issue(
            [
                {"layer_id": 1, "quantity": "1.000", "unit_cost": "10"},
                {"layer_id": 2, "quantity": "1.000", "unit_cost": "20"},
                {"layer_id": 3, "quantity": "1.000", "unit_cost": "30"},
            ],
            "3.000",
        )
        chunks = material_return_breakdown(issue, Decimal("2.000"))
        self.assertEqual(sum(Decimal(c["quantity"]) for c in chunks), Decimal("2.000"))
        # 0.6666 × 3 = 1.9998: الباقي 0.002 يذهب للأول ثم الثاني (تساوي الكسور).
        self.assertEqual(
            [c["quantity"] for c in chunks],
            ["0.667", "0.667", "0.666"],
        )


class MaterialIssueReturnTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة مرتجع المواد")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        self.company, self.branch, self.user = company, branch, user
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=company,
            branch=branch,
            name="مشروع",
            client=customer,
            status=Project.Status.ACTIVE,
        )
        Contract.objects.create(
            company=company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )
        self.warehouse = Warehouse.objects.create(company=company, branch=branch, code="W1", name="المخزن المستلم")
        other_branch = Branch.objects.create(company=company, name="فرع تاني")
        self.other_branch = other_branch
        self.other_warehouse = Warehouse.objects.create(
            company=company, branch=other_branch, code="W2", name="مخزن فرع تاني"
        )
        self.product = Product.objects.create(
            company=company,
            name="حديد",
            sku="RET-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        # طبقتان بتكلفتين مختلفتين: 6 × 100 ثم 4 × 120.
        receive_stock(
            company=company,
            branch=branch,
            product=self.product,
            quantity=Decimal("6"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="recv-1",
        )
        receive_stock(
            company=company,
            branch=branch,
            product=self.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("120"),
            source_type="test",
            source_id="recv-2",
        )

    def _posted_issue(self, quantity="10"):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=Decimal(quantity),
            issue_date=timezone.localdate(),
        )
        return post_material_issue(issue.pk, company=self.company, actor=self.user)

    def _return(self, issue, quantity, warehouse=None):
        document = create_material_issue_return(
            company=self.company,
            material_issue=issue,
            quantity=Decimal(quantity),
            warehouse=warehouse or self.warehouse,
            return_date=timezone.localdate(),
            user=self.user,
        )
        return post_material_issue_return(document.pk, company=self.company, actor=self.user)

    def test_return_three_of_ten(self):
        issue = self._posted_issue()
        document = self._return(issue, "3")
        issue.refresh_from_db()
        self.assertEqual(issue.returned_quantity, Decimal("3.000"))
        self.assertEqual(issue.remaining_quantity, Decimal("7.000"))
        self.assertEqual(document.status, MaterialIssueReturn.Status.POSTED)
        self.assertTrue(document.number.startswith("MIR-"))
        chunks = document.layer_breakdown
        self.assertEqual(sum(Decimal(c["quantity"]) for c in chunks), Decimal("3.000"))
        expected = sum(Decimal(c["quantity"]) * Decimal(c["unit_cost"]) for c in chunks)
        self.assertEqual(document.total_cost, expected.quantize(Decimal("0.01")))
        debit = document.journal_entry.lines.get(account__code="1200")
        credit = document.journal_entry.lines.get(account__code="6300")
        self.assertEqual(debit.debit, document.total_cost)
        self.assertEqual(credit.credit, document.total_cost)

    def test_over_return_is_rejected_and_changes_nothing(self):
        issue = self._posted_issue()
        with self.assertRaises(ValueError):
            self._return(issue, "11")
        issue.refresh_from_db()
        self.assertEqual(issue.returned_quantity, Decimal("0"))
        self.assertFalse(MaterialIssueReturn.objects.filter(status="POSTED").exists())

    def test_two_returns_accumulate(self):
        issue = self._posted_issue()
        first = self._return(issue, "3")
        second = self._return(issue, "4")
        issue.refresh_from_db()
        self.assertEqual(issue.remaining_quantity, Decimal("3.000"))
        total = sum(Decimal(c["quantity"]) for document in (first, second) for c in document.layer_breakdown)
        self.assertEqual(total, Decimal("7.000"))

    def test_returning_the_exact_remaining_then_any_more_is_rejected(self):
        """الحد الأقصى: 6 ثم 4 تساوي المصروف كله، وأي زيادة بعدها مرفوضة."""
        issue = self._posted_issue()
        self._return(issue, "6")
        self._return(issue, "4")
        issue.refresh_from_db()
        self.assertEqual(issue.returned_quantity, Decimal("10.000"))
        self.assertEqual(issue.remaining_quantity, Decimal("0.000"))
        with self.assertRaises(ValueError):
            self._return(issue, "1")
        issue.refresh_from_db()
        self.assertEqual(issue.returned_quantity, Decimal("10.000"))
        self.assertEqual(MaterialIssueReturn.objects.filter(status="POSTED").count(), 2)

    def test_reversed_issue_cannot_be_returned(self):
        """صرفية معكوسة: العكس رد المواد كلها للمخزن، فلا مرتجع جزئي عليها."""
        issue = self._posted_issue()
        reverse_material_issue(issue.pk, company=self.company, actor=self.user)
        issue.refresh_from_db()
        self.assertEqual(issue.status, MaterialIssue.Status.REVERSED)
        with self.assertRaises(ValueError) as ctx:
            self._return(issue, "1")
        self.assertIn("معكوسة", str(ctx.exception))
        self.assertFalse(MaterialIssueReturn.objects.exists())

    def test_return_date_before_issue_date_is_rejected(self):
        """مرتجع بتاريخ قبل الصرفية مرفوض — مفيش إرجاع قبل الصرف."""
        issue = self._posted_issue()
        with self.assertRaises(ValueError) as ctx:
            create_material_issue_return(
                company=self.company,
                material_issue=issue,
                quantity=Decimal("1"),
                warehouse=self.warehouse,
                return_date=issue.issue_date - timedelta(days=1),
                user=self.user,
            )
        self.assertIn("قبل تاريخ الصرفية", str(ctx.exception))
        self.assertFalse(MaterialIssueReturn.objects.exists())

    def test_warehouse_from_another_branch_is_rejected(self):
        issue = self._posted_issue()
        with self.assertRaises(ValueError):
            create_material_issue_return(
                company=self.company,
                material_issue=issue,
                quantity=Decimal("1"),
                warehouse=self.other_warehouse,
                return_date=timezone.localdate(),
                user=self.user,
            )

    def test_draft_issue_is_rejected(self):
        issue = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=Decimal("2"),
            issue_date=timezone.localdate(),
        )
        with self.assertRaises(ValueError):
            create_material_issue_return(
                company=self.company,
                material_issue=issue,
                quantity=Decimal("1"),
                warehouse=self.warehouse,
                return_date=timezone.localdate(),
                user=self.user,
            )

    def test_return_lands_in_the_receiving_warehouse(self):
        issue = self._posted_issue()
        before = Stock.objects.filter(
            company=self.company,
            branch=self.branch,
            product=self.product,
            warehouse=self.warehouse,
        ).first()
        self.assertIn(before.quantity if before else Decimal("0"), (Decimal("0"), Decimal("0.000")))
        self._return(issue, "3")
        stock = Stock.objects.get(
            company=self.company,
            branch=self.branch,
            product=self.product,
            warehouse=self.warehouse,
        )
        self.assertEqual(stock.quantity, Decimal("3.000"))

    def test_reversing_a_return_restores_the_issue(self):
        issue = self._posted_issue()
        document = self._return(issue, "3")
        reverse_material_issue_return(document.pk, company=self.company, actor=self.user)
        issue.refresh_from_db()
        document.refresh_from_db()
        self.assertEqual(issue.returned_quantity, Decimal("0"))
        self.assertEqual(document.status, MaterialIssueReturn.Status.REVERSED)

    def test_reversing_a_return_consumes_the_document_layers_not_fifo(self):
        """عكس المرتجع يخصم الطبقات التي أعادها المستند، لا أرخص طبقة في المخزن.

        مسبار المراجعة: صرفية 10 (6×100 + 4×120)، المخزن المستلم فيه رصيد قديم
        5×10. مرتجع 3 قيمته 324 — العكس لازم ينقص المخزون بـ324 لا بـ30.
        """
        from retail.costing import receive_stock as _receive

        # رصيد قديم رخيص في المخزن المستلم قبل الإرجاع.
        _receive(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="old-cheap",
            warehouse=self.warehouse,
        )
        issue = self._posted_issue()
        document = self._return(issue, "3")
        self.assertEqual(document.total_cost, Decimal("324.00"))

        def _quantity():
            return Stock.objects.get(
                company=self.company, branch=self.branch, product=self.product, warehouse=self.warehouse
            ).quantity

        def _layers_value():
            return sum(
                (
                    layer.quantity * layer.unit_cost
                    for layer in StockCostLayer.objects.filter(product=self.product, warehouse=self.warehouse)
                ),
                Decimal("0"),
            )

        before, value_before = _quantity(), _layers_value()
        reverse_material_issue_return(document.pk, company=self.company, actor=self.user)
        self.assertEqual(before - _quantity(), Decimal("3.000"))
        # المخزون نقص بقيمة القيد نفسه (324) لا بقيمة الطبقة الرخيصة (30).
        self.assertEqual(value_before - _layers_value(), Decimal("324.00"))
        # والطبقة الرخيصة القديمة لم تُمس: العكس خصم طبقات المستند لا FIFO.
        cheap = StockCostLayer.objects.get(product=self.product, source_id="old-cheap")
        self.assertEqual(cheap.quantity, Decimal("5.000"))

    def test_reversing_a_return_to_another_warehouse_consumes_each_chunk_from_its_own_warehouse(self):
        """مرتجع لمخزن مختلف عن مخزن الصرف: العكس يخصم كل شريحة من مخزنها المحفوظ.

        مسبار #136: المرتجع بيرجّع المخزون لمخزن مستلم مختلف، والشرائح محفوظة
        بمخزنها الصح في layer_breakdown. العكس لازم يخصم من مخزن كل شريحة لا
        من مخزن المستند، والطبقة القديمة في المخزن المستلم ما تتلمسش.
        """
        self.warehouse.is_default = True
        self.warehouse.save(update_fields=["is_default"])
        other = Warehouse.objects.create(company=self.company, branch=self.branch, code="W9", name="مخزن مستلم تاني")
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("5"),
            unit_cost=Decimal("10"),
            source_type="test",
            source_id="w9-old",
            warehouse=other,
        )
        issue = self._posted_issue()
        document = self._return(issue, "3", warehouse=other)
        old_layer = StockCostLayer.objects.get(product=self.product, warehouse=other, source_id="w9-old")
        self.assertEqual(old_layer.quantity, Decimal("5.000"))
        before = Stock.objects.get(company=self.company, branch=self.branch, product=self.product, warehouse=other)
        reverse_material_issue_return(document.pk, company=self.company, actor=self.user)
        after = Stock.objects.get(company=self.company, branch=self.branch, product=self.product, warehouse=other)
        self.assertEqual(before.quantity - after.quantity, Decimal("3.000"))
        old_layer.refresh_from_db()
        self.assertEqual(old_layer.quantity, Decimal("5.000"))
        self.assertFalse(StockCostLayer.objects.filter(product=self.product, quantity__lt=0).exists())

    def test_repeated_returns_do_not_overdraw_a_layer(self):
        """التوزيع على المتبقي: 3 شرائح 1.000 وثلاث مرتجعات لا تتجاوز أي شريحة."""
        issue = self._posted_issue("3")
        documents = [self._return(issue, "1") for _ in range(3)]
        per_layer = {}
        for document in documents:
            for chunk in document.layer_breakdown:
                key = chunk.get("layer_id")
                per_layer[key] = per_layer.get(key, Decimal("0")) + Decimal(chunk["quantity"])
        issue.refresh_from_db()
        self.assertEqual(issue.remaining_quantity, Decimal("0"))
        for chunk in issue.layer_breakdown:
            key = chunk.get("layer_id")
            self.assertLessEqual(
                per_layer.get(key, Decimal("0")),
                Decimal(chunk["quantity"]),
                f"الشريحة {key} أُرجع منها أكثر من كميتها",
            )


class MaterialIssueReturnApiTests(TestCase):
    """عقد الـAPI: POST partial-return وGET قائمة المرتجعات."""

    def setUp(self):
        company = create_company_with_setup(name="شركة API مرتجع")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        branch = company.branches.filter(is_main=True).first()
        roles = seed_default_roles(company)
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        self.company, self.branch, self.user, self.roles = company, branch, user, roles
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        customer = create_customer_with_opening(company=company, name="عميل", opening_balance=0)
        self.project = Project.objects.create(
            company=company,
            branch=branch,
            name="مشروع",
            client=customer,
            status=Project.Status.ACTIVE,
        )
        Contract.objects.create(
            company=company,
            project=self.project,
            number="C-1",
            title="عقد",
            amount=Decimal("100000"),
            status=Contract.Status.ACTIVE,
        )
        self.warehouse = Warehouse.objects.create(company=company, branch=branch, code="W1", name="المخزن المستلم")
        self.product = Product.objects.create(
            company=company, name="حديد", sku="API-1", purchase_price=Decimal("100"), sale_price=Decimal("150")
        )
        receive_stock(
            company=company,
            branch=branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="api-recv",
        )
        issue = MaterialIssue.objects.create(
            company=company,
            branch=branch,
            project=self.project,
            product=self.product,
            quantity=Decimal("10"),
            issue_date=timezone.localdate(),
        )
        self.issue = post_material_issue(issue.pk, company=company, actor=user)

    def test_partial_return_endpoint_posts_and_reports_remaining(self):
        response = self.client.post(
            f"/api/contracting/material-issues/{self.issue.pk}/partial-return/",
            {"quantity": "3.000", "warehouse": self.warehouse.pk, "notes": "مرتجع موقع"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(str(response.data["number"]).startswith("MIR-"))
        self.assertEqual(Decimal(response.data["remaining_quantity"]), Decimal("7.000"))
        self.assertEqual(response.data["warehouse"], self.warehouse.pk)

    def test_create_return_document_directly_is_405_not_500(self):
        """لا إنشاء مستقل لمرتجع الصرفية: 405 برسالة مفهومة لا 500 من قاعدة البيانات."""
        response = self.client.post(
            "/api/contracting/material-issue-returns/",
            {
                "material_issue": self.issue.pk,
                "product": self.product.pk,
                "quantity": "1.000",
                "warehouse": self.warehouse.pk,
                "return_date": str(timezone.localdate()),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 405, getattr(response, "data", None))
        self.assertIn("partial-return", str(response.data))
        self.assertFalse(MaterialIssueReturn.objects.exists())

    def test_over_return_is_400(self):
        response = self.client.post(
            f"/api/contracting/material-issues/{self.issue.pk}/partial-return/",
            {"quantity": "11.000", "warehouse": self.warehouse.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_issue_serializer_exposes_remaining(self):
        response = self.client.get(f"/api/contracting/material-issues/{self.issue.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Decimal(response.data["returned_quantity"]), Decimal("0"))
        self.assertEqual(Decimal(response.data["remaining_quantity"]), Decimal("10.000"))

    def _partial_return(self, quantity, warehouse=None, client=None):
        return (client or self.client).post(
            f"/api/contracting/material-issues/{self.issue.pk}/partial-return/",
            {"quantity": quantity, "warehouse": (warehouse or self.warehouse).pk},
            format="json",
        )

    def test_returning_to_the_limit_then_one_more_is_400(self):
        """مرتجعان حتى الحد (6 ثم 4 من 10) يمران، والثالث يُرفض 400."""
        first = self._partial_return("6.000")
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(Decimal(first.data["remaining_quantity"]), Decimal("4.000"))
        second = self._partial_return("4.000")
        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(Decimal(second.data["remaining_quantity"]), Decimal("0.000"))
        third = self._partial_return("1.000")
        self.assertEqual(third.status_code, 400, getattr(third, "data", None))
        self.assertEqual(MaterialIssueReturn.objects.filter(status="POSTED").count(), 2)

    def test_reversed_issue_partial_return_is_400(self):
        reverse_material_issue(self.issue.pk, company=self.company, actor=self.user)
        response = self._partial_return("1.000")
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertIn("معكوسة", str(response.data))
        self.assertFalse(MaterialIssueReturn.objects.exists())

    def test_warehouse_of_another_branch_is_400_via_api(self):
        branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        other_warehouse = Warehouse.objects.create(company=self.company, branch=branch_b, code="WB", name="مخزن ب")
        response = self._partial_return("1.000", warehouse=other_warehouse)
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertIn("فرع آخر", str(response.data))
        self.assertFalse(MaterialIssueReturn.objects.exists())

    def test_other_branch_user_cannot_partial_return_or_see_returns(self):
        """مستخدم محدود بفرع آخر: لا يرى الصرفية ولا يرجع منها ولا يرى مرتجعاتها."""
        branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        other_user = User.objects.create_user(
            username="branch_b_user", password="x", company=self.company, branch=branch_b
        )
        assign_role(other_user, self.roles["accountant"], self.company, branch_b)
        client_b = APIClient()
        client_b.force_authenticate(user=other_user)
        detail = client_b.get(f"/api/contracting/material-issues/{self.issue.pk}/")
        self.assertEqual(detail.status_code, 404, detail.content[:300])
        response = self._partial_return("1.000", client=client_b)
        self.assertEqual(response.status_code, 404, response.content[:300])
        self.assertFalse(MaterialIssueReturn.objects.exists())
        listed = client_b.get("/api/contracting/material-issue-returns/")
        self.assertEqual(listed.status_code, 200)
        rows = listed.data["results"] if isinstance(listed.data, dict) else listed.data
        self.assertEqual(list(rows), [])

    def test_user_without_reverse_permission_cannot_partial_return(self):
        """الإرجاع صلاحية عكس: مستخدم «مشاهد» لا يرجع مواد."""
        viewer = User.objects.create_user(username="viewer", password="x", company=self.company, branch=self.branch)
        assign_role(viewer, self.roles["viewer"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=viewer)
        response = self._partial_return("1.000", client=client)
        self.assertEqual(response.status_code, 403, response.content[:300])
        self.assertFalse(MaterialIssueReturn.objects.exists())

    def test_failed_posting_leaves_no_draft_return(self):
        """فشل الترحيل (فترة مقفلة) لا يترك مسودة مرتجع معلّقة."""
        today = timezone.localdate()
        Period.objects.filter(fiscal_year__company=self.company, start_date__lte=today, end_date__gte=today).update(
            is_closed=True
        )
        response = self._partial_return("1.000")
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertFalse(MaterialIssueReturn.objects.exists())
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.returned_quantity, Decimal("0"))

    def test_return_date_before_issue_date_is_400(self):
        """الـAPI يرفض 400 بتاريخ قبل الصرفية برسالة عربية واضحة."""
        yesterday = self.issue.issue_date - timedelta(days=1)
        response = self.client.post(
            f"/api/contracting/material-issues/{self.issue.pk}/partial-return/",
            {"quantity": "1.000", "warehouse": self.warehouse.pk, "return_date": str(yesterday)},
            format="json",
        )
        self.assertEqual(response.status_code, 400, getattr(response, "data", None))
        self.assertIn("قبل تاريخ الصرفية", str(response.data))
        self.assertFalse(MaterialIssueReturn.objects.exists())

    def test_return_on_the_issue_date_is_allowed(self):
        """حد اليوم نفسه مسموح: المرتجع بنفس تاريخ الصرفية يمر."""
        response = self.client.post(
            f"/api/contracting/material-issues/{self.issue.pk}/partial-return/",
            {
                "quantity": "1.000",
                "warehouse": self.warehouse.pk,
                "return_date": str(self.issue.issue_date),
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, getattr(response, "data", None))

    def test_return_detail_matches_posted_document(self):
        response = self._partial_return("3.000")
        self.assertEqual(response.status_code, 201, response.data)
        detail = self.client.get(f"/api/contracting/material-issue-returns/{response.data['id']}/")
        self.assertEqual(detail.status_code, 200, detail.data)
        for field in ("number", "material_issue", "quantity", "status", "warehouse", "journal_entry"):
            self.assertEqual(detail.data[field], response.data[field], field)

    def test_returns_list_filters_by_issue(self):
        first = self._partial_return("2.000")
        self.assertEqual(first.status_code, 201, first.data)
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id="api-recv-second-issue",
        )
        other = MaterialIssue.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=Decimal("10"),
            issue_date=self.issue.issue_date,
        )
        post_material_issue(other.pk, company=self.company, actor=self.user)
        second = self.client.post(
            f"/api/contracting/material-issues/{other.pk}/partial-return/",
            {"quantity": "3.000", "warehouse": self.warehouse.pk},
            format="json",
        )
        self.assertEqual(second.status_code, 201, second.data)
        response = self.client.get(
            f"/api/contracting/material-issue-returns/?company={self.company.pk}&material_issue={self.issue.pk}"
        )
        self.assertEqual(response.status_code, 200, response.data)
        rows = response.data["results"] if isinstance(response.data, dict) else response.data
        self.assertEqual([row["id"] for row in rows], [first.data["id"]])
        self.assertEqual(Decimal(rows[0]["quantity"]), Decimal("2.000"))
