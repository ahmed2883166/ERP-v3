"""إتلاف/فاقد مواد بلا مشروع: الحساب من ربط فروق الجرد لا الكود 5200 المحفور.

`post_material_loss` كان يستدعي `get_or_create_account(company, "5200")` حين
لا يكون الفاقد داخل مشروع، فتُقيَّد الخسارة على 5200 في شركة ربطت فروق
الجرد على كود آخر (أو لا تعرف 5200 أصلًا). القاعدة: الربط أولًا، والكود
القياسي سقوط أخير كما في `stock_count_variance_account`.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import accounting_settings, seed_default_chart
from contracting.models import MaterialLoss
from contracting.services import post_material_loss
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product


class MaterialLossVarianceAccountTests(TestCase):
    def setUp(self):
        company = create_company_with_setup(name="شركة ربط فروق جرد المقاولات")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "contracting")
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(user, roles["admin"], company, branch)
        self.company, self.branch, self.user = company, branch, user

    def _loss(self, sku):
        product = Product.objects.create(
            company=self.company,
            name="حديد تسليح",
            sku=sku,
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("5"),
            unit_cost=Decimal("100"),
            source_type="test",
            source_id=f"recv-{sku}",
        )
        return MaterialLoss.objects.create(
            company=self.company,
            branch=self.branch,
            project=None,
            product=product,
            quantity=Decimal("2"),
            reason=MaterialLoss.Reason.DAMAGE,
            loss_date=datetime.date.today(),
        )

    def _lines(self, loss):
        entry = JournalEntry.objects.get(company=self.company, source_type="material_loss", source_id=str(loss.pk))
        return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account")}

    def test_loss_without_project_uses_the_linked_variance_account(self):
        # دليل مخصص: 5200 بقي 9520، والربط يشير للحساب نفسه بعد إعادة الترميز.
        ChartOfAccount.objects.filter(company=self.company, code="5200").update(code="9520")
        row = accounting_settings(self.company)
        row.stock_count_variance_account = ChartOfAccount.objects.get(company=self.company, code="9520")
        row.save(update_fields=["stock_count_variance_account"])

        loss = self._loss("STEEL-LINK")
        post_material_loss(loss.pk, company=self.company)

        lines = self._lines(loss)
        self.assertEqual(lines.get("9520"), (Decimal("200.00"), Decimal("0.00")))
        self.assertNotIn("5200", lines)

    def test_loss_without_link_keeps_the_default_code(self):
        # شركة بلا ربط صريح: نفس السلوك القديم (5200) بلا إنشاء حساب جديد.
        row = accounting_settings(self.company)
        row.stock_count_variance_account = None
        row.save(update_fields=["stock_count_variance_account"])

        loss = self._loss("STEEL-DEFAULT")
        post_material_loss(loss.pk, company=self.company)

        lines = self._lines(loss)
        self.assertEqual(lines.get("5200"), (Decimal("200.00"), Decimal("0.00")))
