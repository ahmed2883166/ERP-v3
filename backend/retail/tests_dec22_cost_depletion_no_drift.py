"""تصفية فرق التقريب عند نفاد الرصيد في FIFO/STD — ٢٢ ديسمبر ٢٠٢٦.

بند مراجعة محاسبية عالي #٤: القيمة الدفترية تُبنى بجمع تقريبي لكل استلام
(`book_value = (book_value + qty*unit).quantize(CENT)`) بينما طبقات التكلفة
تحتفظ بأربع خانات. عند صرف الرصيد كله كان `_consume_detail` يصفّر
`book_value` ويعيد مجموع الطبقات كتكلفة مبيعات في FIFO/STD (الاستثناء كان
على AVG وحده)، فيبقى فرق التقريب المتراكم في حساب المخزون 1200 بعد أن
صارت الكمية صفرًا — انحراف دائم بين مساعد المخزون ودفتر الأستاذ.

الإصلاح: عند نفاد الرصيد تُصرف القيمة الدفترية بالضبط لكل الطرق.
"""

from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.costing import consume_stock, receive_stock
from retail.models import Product, StockMovement


class DepletionRoundingDriftTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)

    def _receive_three_thirds(self, method):
        product = Product.objects.create(
            company=self.company,
            name=f"صنف {method}",
            sku=f"DRIFT-{method}",
            purchase_price=Decimal("33.3333"),
            sale_price=Decimal("50"),
            cost_method=method,
        )
        for _ in range(3):
            receive_stock(
                company=self.company,
                branch=self.branch,
                product=product,
                quantity=Decimal("1"),
                unit_cost=Decimal("33.3333"),
                created_by=self.user,
            )
        return product

    def test_fifo_full_depletion_consumes_exact_book_value(self):
        product = self._receive_three_thirds("FIFO")
        stock = product.stock.get(branch=self.branch)
        # ٣ استلامات كل واحدة 33.3333: الطبقات 99.9999 والقيمة الدفترية 99.99
        # (تقريب تراكمي لكل استلام) — هذا هو الفرق الذي كان يبقى في 1200.
        self.assertEqual(stock.book_value, Decimal("99.99"))

        total = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("3"),
            kind=StockMovement.Kind.SALE,
            created_by=self.user,
        )

        self.assertEqual(total, Decimal("99.99"))
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("0.00"))

    def test_std_full_depletion_consumes_exact_book_value(self):
        product = self._receive_three_thirds("STD")
        stock = product.stock.get(branch=self.branch)
        self.assertEqual(stock.book_value, Decimal("99.99"))

        total = consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=Decimal("3"),
            kind=StockMovement.Kind.SALE,
            created_by=self.user,
        )

        self.assertEqual(total, Decimal("99.99"))
        stock.refresh_from_db()
        self.assertEqual(stock.quantity, Decimal("0"))
        self.assertEqual(stock.book_value, Decimal("0.00"))
