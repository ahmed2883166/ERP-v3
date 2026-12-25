"""M-024/أ — إتلاف وفاقد مواد: خروج مخزون بسبب مصنَّف وقيد خسارة.

قبل المستند ده كان المخزون يخرج للمشروع أو يُباع بس؛ أي تلف أو فاقد حقيقي
كان يظهر كتسوية جرد بلا سبب ولا تصنيف.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from accounting.services import get_account
from retail.costing import receive_stock
from retail.models import Product, Stock

from .models import MaterialLoss
from .services import post_material_loss, reverse_material_loss
from .tests import make_approver, make_company

TODAY = datetime.date(2026, 12, 19)


def _balance(company, code):
    from accounting.models import JournalLine

    rows = JournalLine.objects.filter(entry__company=company, account=get_account(company, code)).aggregate(
        debit=__import__("django.db.models", fromlist=["Sum"]).Sum("debit"),
        credit=__import__("django.db.models", fromlist=["Sum"]).Sum("credit"),
    )
    return (rows["debit"] or D("0")) - (rows["credit"] or D("0"))


@override_settings(TEST_TODAY=TODAY)
class MaterialLossTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.approver = make_approver(self.company, self.branch, self.roles)
        self.product = Product.objects.create(
            company=self.company, name="أسمنت", sku="ML-1", purchase_price=D("100"), sale_price=D("150")
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=D("10"),
            unit_cost=D("100"),
            source_type="test",
            source_id="ml-recv",
        )

    def _loss(self, quantity="3", project=None, reason=MaterialLoss.Reason.DAMAGE):
        return MaterialLoss.objects.create(
            company=self.company,
            branch=self.branch,
            project=project,
            product=self.product,
            quantity=D(quantity),
            reason=reason,
            loss_date=TODAY,
            created_by=self.user,
        )

    def test_damage_outside_a_project_hits_the_stock_difference_account(self):
        loss = post_material_loss(self._loss().pk, company=self.company, actor=self.approver)
        self.assertEqual(loss.status, MaterialLoss.Status.POSTED)
        self.assertEqual(loss.total_cost, D("300.00"))
        self.assertTrue(loss.number.startswith("ML"))
        # ٣ وحدات خرجت من المخزون بتكلفتها.
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, D("7.000"))
        self.assertEqual(_balance(self.company, "5200"), D("300.00"))
        self.assertEqual(_balance(self.company, "1200"), D("-300.00"))

    def test_loss_inside_a_project_is_charged_to_project_cost(self):
        from .models import Project

        project = Project.objects.create(company=self.company, branch=self.branch, name="برج", status="ACTIVE")
        loss = post_material_loss(self._loss(project=project).pk, company=self.company, actor=self.approver)
        self.assertEqual(loss.status, MaterialLoss.Status.POSTED)
        self.assertEqual(_balance(self.company, "6300"), D("300.00"))
        self.assertEqual(_balance(self.company, "5200"), D("0"))

    def test_reversing_returns_the_stock_and_the_entry(self):
        loss = post_material_loss(self._loss().pk, company=self.company, actor=self.approver)
        reversed_loss = reverse_material_loss(loss.pk, company=self.company, actor=self.approver)
        self.assertEqual(reversed_loss.status, MaterialLoss.Status.REVERSED)
        stock = Stock.objects.get(company=self.company, branch=self.branch, product=self.product)
        self.assertEqual(stock.quantity, D("10.000"))
        self.assertEqual(_balance(self.company, "5200"), D("0"))

    def test_quantity_beyond_the_stock_is_refused(self):
        loss = self._loss(quantity="50")
        with self.assertRaises(ValueError):
            post_material_loss(loss.pk, company=self.company, actor=self.approver)
        loss.refresh_from_db()
        self.assertEqual(loss.status, MaterialLoss.Status.DRAFT)

    def test_future_loss_date_is_refused(self):
        loss = self._loss()
        loss.loss_date = TODAY + datetime.timedelta(days=3)
        loss.save(update_fields=["loss_date"])
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            post_material_loss(loss.pk, company=self.company, actor=self.approver)

    def test_posting_twice_is_refused(self):
        loss = post_material_loss(self._loss().pk, company=self.company, actor=self.approver)
        with self.assertRaisesMessage(ValueError, "ليس مسودة"):
            post_material_loss(loss.pk, company=self.company, actor=self.approver)

    def test_api_create_and_post(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            "/api/contracting/material-losses/",
            {
                "branch": self.branch.pk,
                "product": self.product.pk,
                "quantity": "2",
                "reason": "THEFT",
                "loss_date": str(TODAY),
                "notes": "سرقة من المخزن",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = client.post(f"/api/contracting/material-losses/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(posted.data["status"], MaterialLoss.Status.POSTED)
        self.assertEqual(posted.data["reason_display"], "سرقة")
