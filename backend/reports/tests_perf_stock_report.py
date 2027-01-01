"""قيمة تقرير المخزون: تجميع بدل N+1 — نفس أرقام `stock_value` حرفيًا."""

from decimal import Decimal

from django.test import TestCase

from core.test_support import open_rollover_periods
from core.services import create_company_with_setup
from reports.services import stock_report
from retail.costing import receive_stock, stock_value, stock_values_for_rows
from retail.models import Product, Stock
from warehouses.models import Warehouse


class StockReportBatchTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة تقرير المخزون", currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.main_wh = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="MAIN", name="رئيسي", is_default=True
        )
        self.second_wh = Warehouse.objects.create(company=self.company, branch=self.branch, code="SEC", name="ثانٍ")
        # منتج FIFO بطبقات في مخزنين + رصيد قديم بلا مخزن.
        self.fifo = Product.objects.create(
            company=self.company, name="صنف FIFO", sku="B-FIFO", purchase_price=Decimal("50"), cost_method="FIFO"
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.fifo,
            quantity=Decimal("10"),
            unit_cost=Decimal("40"),
            warehouse=self.main_wh,
            source_type="opening",
            source_id="B1",
        )
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.fifo,
            quantity=Decimal("5"),
            unit_cost=Decimal("44"),
            warehouse=self.second_wh,
            source_type="opening",
            source_id="B2",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.fifo, quantity=Decimal("3"))
        # منتج AVG وثالث STD.
        self.avg = Product.objects.create(
            company=self.company,
            name="صنف AVG",
            sku="B-AVG",
            purchase_price=Decimal("20"),
            cost_method="AVG",
        )
        avg_stock = Stock.objects.create(
            company=self.company, branch=self.branch, product=self.avg, warehouse=self.main_wh, quantity=Decimal("7")
        )
        avg_stock.average_cost = Decimal("18.5")
        avg_stock.average_cost_initialized = True
        avg_stock.save(update_fields=["average_cost", "average_cost_initialized"])
        self.std = Product.objects.create(
            company=self.company,
            name="صنف STD",
            sku="B-STD",
            purchase_price=Decimal("30"),
            standard_cost=Decimal("33"),
            cost_method="STD",
        )
        Stock.objects.create(
            company=self.company, branch=self.branch, product=self.std, warehouse=self.second_wh, quantity=Decimal("4")
        )

    def test_batch_values_match_stock_value_row_by_row(self):
        stocks = list(Stock.objects.filter(company=self.company).select_related("product", "branch", "warehouse"))
        self.assertGreaterEqual(len(stocks), 4)
        batch = stock_values_for_rows(company=self.company, stocks=stocks)
        for stock in stocks:
            expected = stock_value(self.company, stock.branch, stock.product, warehouse=stock.warehouse)
            self.assertEqual(batch[stock.pk], expected, f"stock {stock.pk} ({stock.product.sku})")

    def test_stock_report_runs_in_a_handful_of_queries(self):
        # قبل الإصلاح: استعلامان لكل صف (٢٤٠١ استعلامًا على ١٢٠٠ صنف).
        # الاستعلام الثالث: فترات التكلفة المعيارية المؤرخة لكل الأصناف
        # باستعلام واحد مجمّع (بند ٢٠٦) — لا استعلام لكل صنف معياري.
        # الرابع: آخر حركة مخزنية لكل صنف/مخزن (MAX(movement_date) مجمّعة
        # في استعلام واحد) — عمود «آخر حركة» أُضيف بعد كتابة التست، وما
        # يحميه الحارس قائم: العدد ثابت لا يتبع عدد الأصناف.
        # الخامس (دفعة ٤): الوارد من بنود أوامر الشراء المعتمدة/الجزئية
        # لقائمة حد الطلب — استعلام واحد لكل البنود. القياس: ٦ أصناف + ٦ بنود
        # أوامر شراء زادت الصفوف من ٤ إلى ١١ وبقي العدد ٥.
        with self.assertNumQueries(5):
            report = stock_report(self.company)
        self.assertEqual(len(report["rows"]), Stock.objects.filter(company=self.company).count())


class TrialBalanceCompanyScopeTests(TestCase):
    """ميزان المراجعة: الشركة من الطلب فقط — لا احتياطي ?company=<id>."""

    def test_regular_user_cannot_switch_company_by_query_param(self):
        from core.models import User
        from permissions.services import assign_role, seed_default_roles
        from rest_framework.test import APIClient

        mine = create_company_with_setup(name="شركتي", currency_code="EGP", country="EG")
        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        branch = mine.branches.filter(is_main=True).first()
        user = User.objects.create_user(
            username="tb-user", password="x", role=User.Role.ADMIN, company=mine, branch=branch
        )
        assign_role(user, seed_default_roles(mine)["admin"], mine, branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get(f"/api/accounting/trial-balance/?company={other.pk}")
        # الشركة النشطة للمستخدم هي نطاق الميزان مهما جاء في البارامتر
        # (البارامتر يخص المشرف العام وحده، ويُحلّ في company_from_request).
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertNotIn(str(other.pk), str(resp.json().get("company", "")))
