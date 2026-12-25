"""CON-8 — إتلاف مواد على مشروع: يظهر في تكلفة المشروع ويخضع لحارس الميزانية.

المستند كان يقيّد 6300 (تكلفة المشروع) لكنه لا يدخل في تقرير تكلفة المشروع
ولا يمرّ على حارس الميزانية (M-020)، فمشروع بميزانية محدودة كان يستقبل
إتلافات بلا أي حد.

التست هنا يثبت أن الحارس يرى الإتلاف السابق ضمن المنفَق، وأن الرسالة التي
تخرج هي رسالة الميزانية لا رسالة المخزون: المخزون ٢٠ وحدة، فحارس المخزون
لا يقف في الطريق، والرفض سببه الميزانية وحدها.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from core.models import User
from retail.costing import receive_stock
from retail.models import Product, Stock

from .models import MaterialLoss, Project
from .services import post_material_loss
from .tests import make_approver, make_company

TODAY = datetime.date(2026, 12, 20)


@override_settings(TEST_TODAY=TODAY)
class MaterialLossInProjectCostTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.project = Project.objects.create(
            company=self.company, branch=self.branch, name="برج سكني", status="ACTIVE"
        )
        self.product = Product.objects.create(
            company=self.company, name="أسمنت", sku="ML-CON8", purchase_price=D("100"), sale_price=D("150")
        )
        # ٢٠ وحدة × ١٠٠ = ٢٠٠٠ متاحة، فأي إتلاف في التست جوّه المخزون.
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=D("20"),
            unit_cost=D("100"),
            source_type="test",
            source_id="con8-recv",
        )

    def _loss(self, quantity):
        return MaterialLoss.objects.create(
            company=self.company,
            branch=self.branch,
            project=self.project,
            product=self.product,
            quantity=D(quantity),
            reason=MaterialLoss.Reason.DAMAGE,
            loss_date=TODAY,
            created_by=self.user,
        )

    def test_budget_guard_sees_material_loss(self):
        """إتلاف ٣ (٣٠٠) ثم إتلاف ٨ (٨٠٠) على ميزانية ١٠٠٠ — الثاني يُرفض.

        لو الحارس نظر إلى مبلغ الحركة وحدها (٨٠٠ ≤ ١٠٠٠) لمرّ الإتلاف
        الثاني؛ رفضه برسالة الميزانية يعني أنه حسب المنفَق ٣٠٠ من الإتلاف
        الأول + ٨٠٠ = ١١٠٠ فوق الميزانية.
        """
        self.company.block_over_budget_expense = True
        self.company.save(update_fields=["block_over_budget_expense"])
        self.project.budget = D("1000")
        self.project.save(update_fields=["budget"])
        # مستخدم بلا أي دور: لا يحمل صلاحية تجاوز الميزانية.
        plain = User.objects.create_user(
            username="con8-no-override", password="x", company=self.company, branch=self.branch
        )

        first = post_material_loss(self._loss("3").pk, company=self.company, actor=self.approver)
        self.assertEqual(first.status, MaterialLoss.Status.POSTED)
        self.assertEqual(first.total_cost, D("300.00"))

        second = self._loss("8")
        with self.assertRaisesMessage(ValueError, "ميزانية المشروع"):
            post_material_loss(second.pk, company=self.company, actor=plain)

        # الرفض تراجعت معه الحركة كلها: المستند مسودة والمخزون كما كان.
        second.refresh_from_db()
        self.assertEqual(second.status, MaterialLoss.Status.DRAFT)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, D("17.000"))
