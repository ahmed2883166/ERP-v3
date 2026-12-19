"""fixes18 C: تاريخ تسوية الضريبة، طبقة وجهة التحويل."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, get_or_create_account, post_journal
from core.clock import today as clock_today
from core.models import Branch
from retail.costing import receive_stock, transfer_stock
from retail.models import Product, StockCostLayer
from tax.models import VatReturn
from tax.services import settle_vat_return
from treasury.models import TreasuryAccount

from .tests import make_company


class Fixes18cTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
            current_balance=Decimal("10000"),
        )

    def test_vat_settlement_dated_actual_settlement_date(self):
        # تاريخ نسبي ماضٍ بدل تاريخ مثبت صار «مستقبلًا» مع مرور الوقت.
        settle_day = clock_today() - datetime.timedelta(days=1)
        vat = VatReturn.objects.create(
            company=self.company,
            period_key="2026-12",
            period_start=datetime.date(2026, 12, 1),
            period_end=datetime.date(2026, 12, 31),
            status=VatReturn.Status.SUBMITTED,
            net_payable=Decimal("-100"),
        )
        # رصيد 2100 المدين الذي يقابل الاسترداد: حارس التسوية يرفض استردادًا
        # بلا رصيد مستحق (المستند هنا مصنوع بلا فواتير).
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 12, 20),
            description="رصيد ضريبة مدخلات قابل للاسترداد — تجهيز اختبار",
            lines=[
                {
                    "account": get_or_create_account(self.company, "2100"),
                    "debit": Decimal("100"),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_or_create_account(self.company, "5990"),
                    "debit": Decimal("0"),
                    "credit": Decimal("100"),
                },
            ],
            check_filed_vat_period=False,
        )
        settle_vat_return(
            vat,
            treasury_account=self.cash,
            settlement_date=settle_day,
            user=self.user,
            allow_credit_refund=True,
        )
        vat.refresh_from_db()
        self.assertEqual(vat.settlement_entry.entry_date, settle_day)

    def test_avg_transfer_creates_destination_layer(self):
        branch2 = Branch.objects.create(company=self.company, name="فرع 2")
        product = Product.objects.create(
            company=self.company, name="منتج", sku="P18", purchase_price=Decimal("10"), cost_method="AVG"
        )
        receive_stock(company=self.company, branch=self.branch, product=product, quantity=10, unit_cost=Decimal("10"))
        transfer_stock(
            company=self.company,
            from_branch=self.branch,
            to_branch=branch2,
            product=product,
            quantity=4,
            source_type="stock_transfer",
            source_id="T18",
        )
        layer = StockCostLayer.objects.get(company=self.company, branch=branch2, product=product)
        self.assertEqual(layer.quantity, Decimal("4"))
        self.assertEqual(layer.unit_cost, Decimal("10"))
