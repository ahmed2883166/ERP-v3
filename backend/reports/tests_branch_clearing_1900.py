"""ميزانية الفرع: 1900 جاري بين الفروع يُعاد تصنيفه حسب اتجاه الرصيد.

قرار أحمد (١٥/١٢/٢٠٢٦): 1900 يُصنَّف أصلًا في الفرعين، فالفرع المستلم
يظهر بأصل سالب بدل التزام. التصنيف في ميزانية الفرع وحدها حسب اتجاه
الرصيد (مدين = أصل، دائن = التزام)، و1900 يبقى موحدًا على مستوى
الشركة (طرفا التحويل يتقاصّان = صفر) فميزانية الشركة لا تتغير.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import post_journal
from reports.services import balance_sheet, financial_ratios
from retail.costing import receive_stock
from retail.models import Product
from retail.tests import make_company


class BranchClearingClassificationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.branch2 = self.company.branches.create(name="فرع 2")
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="CL-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        self.today = datetime.date.today()
        # رصيد افتتاحي حقيقي في الفرع المرسل: 10 × 50 = 500 (1200/3100).
        receive_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
            kind="OPENING",
            source_type="opening_stock",
            source_id="OPEN-1",
        )
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=self.today,
            description="رصيد افتتاحي",
            lines=[
                {"account": "1200", "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": "3100", "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            source_type="test_opening",
            source_id="OPEN-1",
        )

    def _transfer(self, quantity="4"):
        resp = self.client.post(
            "/api/retail/transfers/",
            {
                "from_branch": self.branch.pk,
                "to_branch": self.branch2.pk,
                "transfer_date": str(self.today),
                "lines": [{"product": self.product.pk, "quantity": quantity}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/retail/transfers/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)

    def _sell_transferred_stock(self, amount="200"):
        """بيع بضاعة التحويل في الفرع المستلم: 1200 يصفر ويبقى 1900 دائنًا."""
        post_journal(
            company=self.company,
            branch=self.branch2,
            entry_date=self.today,
            description="تكلفة مبيعات (اختبار)",
            lines=[
                {"account": "5000", "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": "1200", "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            source_type="test_cogs",
            source_id="COGS-1",
        )

    def test_receiving_branch_shows_clearing_as_liability_not_negative_asset(self):
        self._transfer("4")
        self._sell_transferred_stock("200")
        receiving = balance_sheet(self.company, self.today, branch=self.branch2)
        # قبل الإصلاح: 1200 = 0 و1900 = -200 ⇒ أصل سالب -200 والتزام صفر.
        self.assertEqual(receiving["assets"], "0.00")
        self.assertEqual(receiving["liabilities"], "200.00")
        self.assertTrue(receiving["balanced"])
        self.assertEqual(receiving["difference"], "0.00")

    def test_sending_branch_keeps_debit_clearing_in_assets(self):
        self._transfer("4")
        sending = balance_sheet(self.company, self.today, branch=self.branch)
        # 1200 = 300 و1900 مدين 200: يبقى أصلًا (مستحق على الفرع المستلم).
        self.assertEqual(sending["assets"], "500.00")
        self.assertEqual(sending["liabilities"], "0.00")
        self.assertTrue(sending["balanced"])

    def test_company_balance_sheet_is_unchanged(self):
        self._transfer("4")
        self._sell_transferred_stock("200")
        company_sheet = balance_sheet(self.company, self.today)
        # 1900 على مستوى الشركة = صفر: الأصل 1200 المتبقي 300 فقط.
        self.assertEqual(company_sheet["assets"], "300.00")
        self.assertEqual(company_sheet["liabilities"], "0.00")
        self.assertEqual(company_sheet["total_equity"], "300.00")
        self.assertTrue(company_sheet["balanced"])

    def test_clearing_account_untouched_when_no_transfer(self):
        empty = balance_sheet(self.company, self.today, branch=self.branch2)
        self.assertEqual(empty["assets"], "0.00")
        self.assertEqual(empty["liabilities"], "0.00")
        self.assertTrue(empty["balanced"])

    def test_branch_ratios_classify_clearing_like_the_balance_sheet(self):
        """مكوّنات النسب في الفرع المستلم تصنّف 1900 الدائن التزامًا، كما
        تفعل ميزانية الفرع — فلا تظهر بأصل سالب ولا تختفي الخصوم."""
        self._transfer("4")
        self._sell_transferred_stock("200")
        receiving = balance_sheet(self.company, self.today, branch=self.branch2)
        ratios = financial_ratios(
            self.company,
            self.today - datetime.timedelta(days=30),
            self.today,
            self.today.year - 1,
            branch=self.branch2,
        )
        components = ratios["components"]
        self.assertEqual(receiving["liabilities"], "200.00")
        self.assertEqual(components["current_liabilities"], "200.00")
        self.assertEqual(components["total_liabilities"], "200.00")
        self.assertEqual(components["current_assets"], "0.00")
        self.assertEqual(components["total_assets"], "0.00")
