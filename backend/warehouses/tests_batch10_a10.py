"""دفعة 10 — A10: تحويل مخازن بين فرعين يرحّل 1200 فقط بلا 1900.

الفرع المرسل يخرج منه مخزون بلا مقابل في ميزانيته، والمستلم يكتسب
أصلًا بلا مقابل — ميزان كل فرع غير متوازن (على مستوى الشركة يتصفّر
1200 وحده).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product
from warehouses.models import Warehouse, WarehouseTransfer
from warehouses.services import post_warehouse_transfer


def make_company():
    company = create_company_with_setup(name="شركة تحويل بين فرعين")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class CrossBranchWarehouseTransferJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ", is_main=False)
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="A", name="مخزن أ", is_default=True
        )
        self.wh_c = Warehouse.objects.create(
            company=self.company, branch=self.branch2, code="C", name="مخزن ج", is_default=True
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="A10-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=self.wh_a,
            created_by=self.user,
        )
        self.today = datetime.date.today()

    def _transfer(self, qty="5"):
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_c,
            number="WT-A10-1",
            transfer_date=self.today,
        )
        transfer.lines.create(product=self.product, quantity=Decimal(qty))
        return transfer

    def test_cross_branch_transfer_balances_each_branch(self):
        post_warehouse_transfer(self._transfer(), created_by=self.user)
        lines = list(effective_journal_lines(self.company).select_related("account", "branch"))
        by_branch = {}
        for line in lines:
            key = line.branch_id
            debit, credit = by_branch.get(key, (Decimal("0"), Decimal("0")))
            by_branch[key] = (debit + line.debit, credit + line.credit)
        # كل فرع متوازن: مدين = دائن.
        for branch_id, (debit, credit) in by_branch.items():
            self.assertEqual(debit, credit, f"فرع {branch_id} غير متوازن: {debit} / {credit}")
        # 1900 صفر على مستوى الشركة، و1200 خرج من المصدر ودخل الوجهة.
        clearing = sum(
            (line.debit - line.credit for line in lines if line.account == get_account(self.company, "1900")),
            Decimal("0"),
        )
        self.assertEqual(clearing, Decimal("0"))
        source_1200 = sum(
            (
                line.debit - line.credit
                for line in lines
                if line.account == get_account(self.company, "1200") and line.branch_id == self.branch.pk
            ),
            Decimal("0"),
        )
        self.assertEqual(source_1200, Decimal("-250"))
