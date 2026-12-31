"""دفعة 10 — A9: شحن تحويل مخزون بلا رقم مستند وقيود بمصدر فارغ.

شحن تحويل من مسودة بلا رقم كان يرحّل حركات مخزون وقيد 1200/1900
بمصدر فارغ (source_id="")، فلا تُتبع الحركة ولا القيد لمستندهما.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, StockMovement, StockTransfer
from retail.services import ship_stock_transfer
from warehouses.models import Warehouse


def make_company():
    company = create_company_with_setup(name="شركة شحن التحويل")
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


class StockTransferShipNumberingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ", is_main=False)
        cls.wh_a = Warehouse.objects.create(
            company=cls.company, branch=cls.branch, code="A", name="مخزن أ", is_default=True
        )
        cls.wh_b = Warehouse.objects.create(
            company=cls.company, branch=cls.branch2, code="B", name="مخزن ب", is_default=True
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف",
            sku="A9-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            warehouse=cls.wh_a,
            created_by=cls.user,
        )
        cls.today = datetime.date.today()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.branch2.refresh_from_db()
        self.product.refresh_from_db()
        self.wh_a.refresh_from_db()
        self.wh_b.refresh_from_db()

    def _draft(self):
        transfer = StockTransfer.objects.create(
            company=self.company,
            from_branch=self.branch,
            to_branch=self.branch2,
            from_warehouse=self.wh_a,
            to_warehouse=self.wh_b,
            transfer_date=self.today,
        )
        transfer.lines.create(product=self.product, quantity=Decimal("4"))
        return transfer

    def test_ship_assigns_number_and_movements_carry_it(self):
        transfer = self._draft()
        self.assertEqual(transfer.number, "")
        ship_stock_transfer(transfer, created_by=self.user)
        transfer.refresh_from_db()
        self.assertTrue(transfer.number)
        movements = StockMovement.objects.filter(source_type="stock_transfer")
        self.assertTrue(movements.exists())
        self.assertEqual({m.source_id for m in movements}, {transfer.number})
        # القيد كذلك مرتبط بالمستند.
        from accounting.models import JournalEntry

        entry = JournalEntry.objects.get(source_type="stock_transfer", source_id=transfer.number)
        self.assertEqual(entry.source_id, transfer.number)
