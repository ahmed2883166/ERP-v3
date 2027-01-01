"""تقييم NRV في دفتر المخزون: التقييم يخص مخزنه ولا يتسرّب لمخزن آخر.

البلاغ (١٨ ديسمبر ٢٠٢٦): التقرير كان يجمع تكلفة الرصيد لكل (صنف، مخزن)،
لكنه يجمع تعديلات NRV لكل صنف فقط ثم يطبّقها على كل مخازن الصنف، ويختار
«آخر تقييم للصنف» بلا مراعاة مخزن التقييم. الأثر: قيمة تاريخية تزيد أو
تنقص بلا سبب، وتقييم مخزن يظهر كأنه ينطبق على مخازن أخرى — حتى بفرع واحد.

هذه الاختبارات تبني الحالة التي يظهر فيها العيب: صنف واحد في أكثر من
مخزن، وتقييم في مخزن واحد فقط (أو تقييمان مختلفان، أو تقييم شامل للفرع).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import seed_default_chart
from core.test_support import open_rollover_periods
from core.models import Branch, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from reports.services import stock_ledger
from retail.costing import receive_stock
from retail.models import InventoryValuationAssessment, Product
from retail.services import post_nrv_assessment, reverse_nrv_assessment
from warehouses.models import Warehouse


class NrvWarehouseScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(company)
        seed_default_chart(company)
        activate_core_modules(company)
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        cls.company = company
        cls.branch = branch
        cls.branch2 = Branch.objects.create(company=company, name="فرع ثانٍ")
        cls.user = User.objects.create_user(
            username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
        )
        assign_role(cls.user, roles["admin"], company, branch)
        cls.w1 = Warehouse.objects.create(company=company, branch=branch, name="مخزن ١", code="NRV-W1")
        cls.w2 = Warehouse.objects.create(company=company, branch=branch, name="مخزن ٢", code="NRV-W2")
        cls.w3 = Warehouse.objects.create(company=company, branch=cls.branch2, name="مخزن ٣", code="NRV-W3")

    def _product(self, sku):
        return Product.objects.create(
            company=self.company,
            name=f"صنف {sku}",
            sku=sku,
            purchase_price=Decimal("50"),
            sale_price=Decimal("80"),
            cost_method="FIFO",
        )

    def _receive(self, product, warehouse, branch=None, quantity="10", unit_cost="50", movement_date=None):
        receive_stock(
            company=self.company,
            branch=branch or self.branch,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            source_type="test",
            source_id=f"recv-{product.sku}-{warehouse.code}",
            warehouse=warehouse,
            movement_date=movement_date or (timezone.localdate() - datetime.timedelta(days=20)),
        )

    def _assess(self, product, warehouse, nrv, assessment_date, number, branch=None):
        return post_nrv_assessment(
            InventoryValuationAssessment.objects.create(
                company=self.company,
                branch=branch or self.branch,
                warehouse=warehouse,
                product=product,
                number=number,
                assessment_date=assessment_date,
                nrv_per_unit=Decimal(nrv),
            ),
            created_by=self.user,
        )

    def _rows(self, **kwargs):
        return {
            (row["product_id"], row["warehouse_id"]): row for row in stock_ledger(self.company, **kwargs)["valuation"]
        }

    def test_valuation_rows_are_per_warehouse(self):
        """تقييم مخزن واحد: صف لكل مخزن، والمخزن غير المقيَّم بلا NRV."""
        product = self._product("NRV-SCOPE-1")
        self._receive(product, self.w1)
        self._receive(product, self.w2)
        self._assess(product, self.w1, "40", timezone.localdate(), "NRV-S1")

        rows = self._rows(product=product)
        row_w1 = rows[(product.pk, self.w1.pk)]
        row_w2 = rows[(product.pk, self.w2.pk)]
        # المخزن المقيَّم: ١٠ × ٤٠ = ٤٠٠، وتكلفته تساوي NRV فلا خطر.
        self.assertEqual(row_w1["cost_value"], "400.00")
        self.assertEqual(row_w1["nrv_per_unit"], "40.0000")
        self.assertEqual(row_w1["nrv_value"], "400.00")
        self.assertFalse(row_w1["at_risk"])
        # المخزن الآخر: تكلفته كما هي، وبلا تقييم يخصه.
        self.assertEqual(row_w2["cost_value"], "500.00")
        self.assertIsNone(row_w2["nrv_per_unit"])
        self.assertIsNone(row_w2["nrv_value"])
        self.assertFalse(row_w2["at_risk"])
        self.assertEqual(stock_ledger(self.company, product=product)["at_risk_count"], 0)

    def test_two_warehouses_with_different_nrv_are_summed(self):
        """تعديلان مختلفان في مخزنين: يتجمعان، ولا «آخر تقييم يكسب»."""
        product = self._product("NRV-SCOPE-2")
        self._receive(product, self.w1)
        self._receive(product, self.w2)
        today = timezone.localdate()
        self._assess(product, self.w1, "40", today, "NRV-S2a")
        self._assess(product, self.w2, "45", today, "NRV-S2b")

        rows = self._rows(product=product)
        self.assertEqual(rows[(product.pk, self.w1.pk)]["nrv_value"], "400.00")
        self.assertEqual(rows[(product.pk, self.w2.pk)]["nrv_value"], "450.00")
        self.assertEqual(
            sum(Decimal(row["nrv_value"]) for row in rows.values()),
            Decimal("850.00"),
        )

    def test_branch_wide_assessment_applies_to_its_branch_only(self):
        """تقييم بمخزن فارغ يخص مخازن فرعه، ولا يمس مخزن فرع آخر."""
        product = self._product("NRV-SCOPE-3")
        self._receive(product, self.w1)
        self._receive(product, self.w2)
        self._receive(product, self.w3, branch=self.branch2)
        self._assess(product, None, "40", timezone.localdate(), "NRV-S3")

        rows = self._rows(product=product)
        self.assertEqual(rows[(product.pk, self.w1.pk)]["nrv_value"], "400.00")
        self.assertEqual(rows[(product.pk, self.w2.pk)]["nrv_value"], "400.00")
        self.assertIsNone(rows[(product.pk, self.w3.pk)]["nrv_value"])
        self.assertEqual(rows[(product.pk, self.w3.pk)]["cost_value"], "500.00")
        self.assertFalse(rows[(product.pk, self.w3.pk)]["at_risk"])

    def test_write_down_after_report_date_is_restored_in_its_warehouse_only(self):
        """تخفيض لاحق لتاريخ التقرير يُردّ في مخزنه، لا في كل مخازن الصنف.

        البلاغ بالأرقام: مخزنان ١٠ × ٥٠ لكل منهما، تخفيض ١٠٠ في مخزن واحد
        بتاريخ لاحق. تقرير بتاريخ سابق كان يعرض ١١٠٠ بدل ١٠٠٠، لأن مبلغ
        الاستعادة (١٠٠) كان يُضاف لكل مخزن.
        """
        product = self._product("NRV-SCOPE-4")
        self._receive(product, self.w1)
        self._receive(product, self.w2)
        self._assess(product, self.w1, "40", timezone.localdate(), "NRV-S4")

        report_date = timezone.localdate() - datetime.timedelta(days=1)
        rows = self._rows(product=product, date_to=report_date)
        self.assertEqual(rows[(product.pk, self.w1.pk)]["cost_value"], "500.00")
        self.assertEqual(rows[(product.pk, self.w2.pk)]["cost_value"], "500.00")
        self.assertEqual(
            sum(Decimal(row["cost_value"]) for row in rows.values()),
            Decimal("1000.00"),
        )

    def test_write_down_in_force_then_reversed_is_deducted_once(self):
        """تقييم كان ساريًا في تاريخ التقرير ثم عُكس بعده: يُخصم مرة واحدة.

        المخزن المقيَّم فقط كان مخفَّضًا وقت التقرير؛ خصم مبلغ العكس من كل
        مخزن كان ينقص قيمة التقرير ٨٠٠ بدل ٩٠٠.
        """
        product = self._product("NRV-SCOPE-5")
        self._receive(product, self.w1)
        self._receive(product, self.w2)
        assessment_date = timezone.localdate() - datetime.timedelta(days=10)
        assessment = self._assess(product, self.w1, "40", assessment_date, "NRV-S5")
        reverse_nrv_assessment(assessment, created_by=self.user)

        report_date = assessment_date + datetime.timedelta(days=5)
        rows = self._rows(product=product, date_to=report_date)
        self.assertEqual(rows[(product.pk, self.w1.pk)]["cost_value"], "400.00")
        self.assertEqual(rows[(product.pk, self.w2.pk)]["cost_value"], "500.00")
        self.assertEqual(
            sum(Decimal(row["cost_value"]) for row in rows.values()),
            Decimal("900.00"),
        )

    def test_warehouse_filter_includes_branch_wide_assessment(self):
        """فلترة المخزن تشمل التقييم الشامل لفرعه — لا تسقطه."""
        product = self._product("NRV-SCOPE-6")
        self._receive(product, self.w1)
        self._assess(product, None, "40", timezone.localdate(), "NRV-S6")

        rows = self._rows(product=product, warehouse=self.w1)
        self.assertEqual(rows[(product.pk, self.w1.pk)]["nrv_per_unit"], "40.0000")
        self.assertEqual(rows[(product.pk, self.w1.pk)]["cost_value"], "400.00")
