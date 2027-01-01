"""تقرير ١٦ ديسمبر — القسم ٢، البند ١١: قائمة الأسعار المجدولة.

بند 100 سارٍ من 1 يناير وبند 120 سارٍ من 1 فبراير لنفس المنتج والحد الأدنى:
كان حلّ السعر في 15 فبراير يعيد 100 لا 120. وتحديث القائمة ببنودها
المتداخلة كان ينفجر MultipleObjectsReturned (خطأ 500).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from price_lists.models import PriceList, PriceListLine
from price_lists.serializers import PriceListSerializer
from price_lists.services import price_from_list
from retail.models import Product


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class ScheduledPriceListTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="PL-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.price_list = PriceList.objects.create(company=self.company, name="قائمة البيع", kind="SALE")

    def test_latest_scheduled_price_wins(self):
        PriceListLine.objects.create(
            price_list=self.price_list,
            product=self.product,
            price=Decimal("100"),
            min_quantity=Decimal("1"),
            valid_from=datetime.date(2026, 1, 1),
        )
        PriceListLine.objects.create(
            price_list=self.price_list,
            product=self.product,
            price=Decimal("120"),
            min_quantity=Decimal("1"),
            valid_from=datetime.date(2026, 2, 1),
        )
        self.assertEqual(
            price_from_list(self.price_list, self.product, on_date=datetime.date(2026, 2, 15)),
            Decimal("120"),
        )
        # قبل سريان الثاني يبقى الأول.
        self.assertEqual(
            price_from_list(self.price_list, self.product, on_date=datetime.date(2026, 1, 20)),
            Decimal("100"),
        )

    def test_scheduled_line_wins_over_undated_line(self):
        PriceListLine.objects.create(
            price_list=self.price_list, product=self.product, price=Decimal("100"), min_quantity=Decimal("1")
        )
        PriceListLine.objects.create(
            price_list=self.price_list,
            product=self.product,
            price=Decimal("120"),
            min_quantity=Decimal("1"),
            valid_from=datetime.date(2026, 2, 1),
        )
        self.assertEqual(
            price_from_list(self.price_list, self.product, on_date=datetime.date(2026, 2, 15)),
            Decimal("120"),
        )

    def test_update_with_overlapping_scheduled_lines_saves(self):
        PriceListLine.objects.create(
            price_list=self.price_list,
            product=self.product,
            price=Decimal("100"),
            min_quantity=Decimal("1"),
            valid_from=datetime.date(2026, 1, 1),
        )
        PriceListLine.objects.create(
            price_list=self.price_list,
            product=self.product,
            price=Decimal("120"),
            min_quantity=Decimal("1"),
            valid_from=datetime.date(2026, 2, 1),
        )
        serializer = PriceListSerializer(
            self.price_list,
            data={
                "lines": [
                    {"product": self.product.pk, "price": "110", "min_quantity": "1", "valid_from": "2026-01-01"},
                    {"product": self.product.pk, "price": "130", "min_quantity": "1", "valid_from": "2026-02-01"},
                ]
            },
            partial=True,
            context={"request": None},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        prices = sorted(
            PriceListLine.objects.filter(price_list=self.price_list).values_list("valid_from", "price"),
        )
        self.assertEqual(
            [(d.isoformat(), p) for d, p in prices],
            [("2026-01-01", Decimal("110.00")), ("2026-02-01", Decimal("130.00"))],
        )
